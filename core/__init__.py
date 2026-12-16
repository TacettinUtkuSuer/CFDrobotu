"""CFD_ENGINE çekirdek paketi: ortak hata tipi, yollar ve izole alt süreç yardımcıları."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = ROOT / "master_template"
RUNS_DIR = Path(os.environ.get("CFD_RUNS_DIR", ROOT / "runs"))
WORK_ROOT = Path(os.environ.get("CFD_WORK_DIR", "/tmp/cfd_work"))
LOCK_FILE = Path(os.environ.get("CFD_LOCK_FILE", "/tmp/cfd_active.lock"))
RESULTS_CSV = Path(os.environ.get("CFD_RESULTS_CSV", ROOT / "results.csv"))

JSON_TAG = "CFDJSON:"
ACTIVE_PROCS: set = set()  # çalışan alt süreçler (sinyalde gruplarıyla birlikte öldürülür)
STOP_EVENT = threading.Event()  # durdurma isteği: paralel is parçacıkları yeni aşama başlatmaz
ERR_TAG = "CFDERR:"


@dataclass
class CFDError(Exception):
    """Her aşamada fırlatılan tek hata tipi. ERROR_DIGEST bu alanlardan üretilir."""

    stage: str
    reason: str
    hint: str = ""
    last_lines: list[str] = field(default_factory=list)
    code: str = ""

    def __str__(self) -> str:  # pragma: no cover - gosterim
        return f"[{self.stage}] {self.code + ': ' if self.code else ''}{self.reason}"


def kill_process_group(proc: subprocess.Popen, grace: float = 3.0) -> None:
    """Alt süreç grubunu (mpirun + simpleFoam çocukları dahil) sahipsiz bırakmadan sonlandırır."""
    if proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except ProcessLookupError:
        return
    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, 2.0)):
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return
        deadline = time.time() + wait
        while time.time() < deadline:
            if proc.poll() is not None:
                return
            time.sleep(0.1)


@dataclass
class ProcResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


def check_stop() -> None:
    """Durdurma istendiyse (Ctrl+C / arayüz 'Durdur') yeni alt süreç başlatılmaz."""
    if STOP_EVENT.is_set():
        raise CFDError("ABORT", "Kullanıcı tarafindan durduruldu.", code="INTERRUPTED",
                       hint="Yeniden başlatabilirsiniz.")


def run_isolated(cmd: list[str], timeout: float, cwd: str | os.PathLike | None = None,
                 env: dict | None = None) -> ProcResult:
    """Komutu ayrı süreç grubunda, sert zaman aşımıyla çalıştırır; aşımda tüm grubu öldürür."""
    check_stop()
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    ACTIVE_PROCS.add(proc)
    if STOP_EVENT.is_set():
        kill_process_group(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
        return ProcResult(proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        kill_process_group(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:  # noqa: BLE001 - zaman asiminda cikti kaybolabilir
            out, err = "", ""
        return ProcResult(-9, out or "", err or "", timed_out=True)
    finally:
        ACTIVE_PROCS.discard(proc)


def kill_all_active() -> None:
    for p in list(ACTIVE_PROCS):
        kill_process_group(p, grace=2.0)
        ACTIVE_PROCS.discard(p)


def install_signal_handlers() -> None:
    """SIGTERM/SIGINT (arayüz 'Durdur' veya Ctrl+C): sahipsiz mpirun/simpleFoam bırakmadan cik."""
    def handler(signum, _frame):
        STOP_EVENT.set()  # paralel vakaların is parçacıkları yeni aşama başlatmasın
        kill_all_active()
        raise KeyboardInterrupt(f"sinyal {signum}")
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            pass


def call_python_module(module: str, args: dict, timeout: float, stage: str) -> dict:
    """`python -m <module> <json>` çalıştırır; son CFDJSON satırını sözlük olarak döndürür.

    C++ tabanli kutuphaneler (OpenCASCADE, VTK) bu sayede kısa ömürlü süreçte kalır ve
    süreç kapanınca RAM işletim sistemine tamamen iade edilir.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    res = run_isolated([sys.executable, "-m", module, json.dumps(args)], timeout=timeout,
                       cwd=str(ROOT), env=env)
    lines = (res.stdout + "\n" + res.stderr).strip().splitlines()
    if res.timed_out:
        raise CFDError(stage, f"{module} {timeout:.0f} sn sert zaman aşımını aştı", code="TIMEOUT",
                       hint="Geometri çok karmaşık olabilir; --timeout ile süreyi artırın veya CAD'i sadeleştirin.",
                       last_lines=lines[-3:])
    for line in reversed(res.stdout.splitlines()):
        if line.startswith(ERR_TAG):
            info = json.loads(line[len(ERR_TAG):])
            raise CFDError(stage, info.get("reason", "bilinmeyen hata"), hint=info.get("hint", ""),
                           code=info.get("code", ""), last_lines=info.get("last_lines", []))
        if line.startswith(JSON_TAG):
            return json.loads(line[len(JSON_TAG):])
    raise CFDError(stage, f"{module} beklenmedik şekilde sonlandı (kod {res.returncode})", code="CRASH",
                   hint="Bağımlılıkların kurulu olduğunu kontrol edin (Docker imajı).",
                   last_lines=[ln for ln in lines if ln.strip()][-3:])


def emit_json(obj: dict) -> None:
    print(JSON_TAG + json.dumps(obj), flush=True)


def emit_error(code: str, reason: str, hint: str = "", last_lines: list[str] | None = None) -> None:
    print(ERR_TAG + json.dumps({"code": code, "reason": reason, "hint": hint,
                                "last_lines": last_lines or []}), flush=True)
