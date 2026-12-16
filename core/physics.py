"""Fizik katmanı: akışkan/gaz özellikleri, model (çözücü) seçimi, sınır koşulu şablon değerleri.

Modeller
  incompressible : simpleFoam (kararlı) | pimpleFoam (zamana bağlı)           - kinematik p
  compressible   : rhoSimpleFoam (kararlı) | rhoPimpleFoam (zamana bağlı)     - ideal gaz / sabit yoğunluklu sıvı,
                   enerji denklemi, duvar ısı akısı / sıcaklığı                - mutlak p [Pa]
  highmach       : rhoCentralFoam (yoğunluk tabanlı, Kurganov; transonik/süpersonik, şoklar)
  auto           : Ma < 0.3 ve ısıl koşul yoksa incompressible, Ma < 0.7 compressible, üstü highmach

Sınır koşulu modları (iç akış)
  velocity  : girişte sabit hız (--vel)
  flow_rate : girişte hacimsel [m3/s] veya kütlesel [kg/s] debi (--flow-rate 12lpm | 0.02kg/s ...);
              çoklu girişte alan oranında paylaştırılır (flowRateInletVelocity, ağ alanıyla tam debi)
  pressure  : girişte toplam (veya statik) basınç farkı (--dp, çıkış ortamına göre), debi sonuçtur
  --outlet-p: çıkış(lar)da ayrı statik basınç (ör. outlet_1=200,outlet_2=0) [Pa, gösterge]
"""
from __future__ import annotations

import math
import re

from core import CFDError

R_UNIVERSAL = 8314.462618  # J/(kmol K)

# Gaz/sıvı ön ayarları: M [kg/kmol], cp [J/kgK], mu [Pa s], Pr. Sıvılar sabit yoğunluklu (rhoConst).
GASES = {
    "air":   {"M": 28.96, "cp": 1005.0, "mu": 1.81e-5, "Pr": 0.71, "label": "hava"},
    "n2":    {"M": 28.01, "cp": 1040.0, "mu": 1.76e-5, "Pr": 0.72, "label": "azot"},
    "o2":    {"M": 32.00, "cp": 918.0, "mu": 2.04e-5, "Pr": 0.72, "label": "oksijen"},
    "co2":   {"M": 44.01, "cp": 844.0, "mu": 1.47e-5, "Pr": 0.77, "label": "karbondioksit"},
    "he":    {"M": 4.003, "cp": 5193.0, "mu": 1.96e-5, "Pr": 0.67, "label": "helyum"},
    "h2":    {"M": 2.016, "cp": 14300.0, "mu": 8.8e-6, "Pr": 0.69, "label": "hidrojen"},
    "ch4":   {"M": 16.04, "cp": 2220.0, "mu": 1.10e-5, "Pr": 0.74, "label": "metan"},
    "ar":    {"M": 39.95, "cp": 520.0, "mu": 2.23e-5, "Pr": 0.66, "label": "argon"},
    "water": {"M": 18.02, "cp": 4182.0, "mu": 1.0e-3, "Pr": 7.0, "rho": 998.0, "c": 1480.0, "label": "su (sıvı)"},
}
MODELS = ("incompressible", "compressible", "highmach", "auto")
BC_MODES = ("velocity", "flow_rate", "pressure", "fan")
MACH_COMPRESSIBLE, MACH_HIGH = 0.3, 0.7

# debi birimleri -> (SI çarpanı, tür)
FLOW_UNITS = {
    "m3/s": (1.0, "vol"), "m3s": (1.0, "vol"), "m3/h": (1 / 3600, "vol"), "m3h": (1 / 3600, "vol"),
    "lpm": (1e-3 / 60, "vol"), "l/min": (1e-3 / 60, "vol"), "l/dk": (1e-3 / 60, "vol"), "lps": (1e-3, "vol"),
    "l/s": (1e-3, "vol"), "gpm": (3.785411784e-3 / 60, "vol"), "cfm": (0.028316846592 / 60, "vol"),
    "kg/s": (1.0, "mass"), "kgs": (1.0, "mass"), "kg/h": (1 / 3600, "mass"), "kgh": (1 / 3600, "mass"),
    "g/s": (1e-3, "mass"),
}


def _bad(reason: str, hint: str) -> CFDError:
    return CFDError("PREFLIGHT", reason, code="BAD_OPTION", hint=hint)


def parse_flow_rate(text) -> tuple[float, str]:
    """'12lpm', '0.5 m3/h', '0.02kg/s', '3e-4' (m3/s) -> (SI değer, 'vol'|'mass')."""
    if text is None or str(text).strip() == "":
        raise _bad("Debi boş.", "Örnek: --flow-rate 12lpm, 0.5m3/h, 0.02kg/s")
    s = str(text).strip().lower().replace(" ", "").replace(",", ".")
    m = re.fullmatch(r"([0-9.eE+-]+)([a-z/0-9]*)", s)
    if not m:
        raise _bad(f"Debi okunamadı: '{text}'.", "Örnek: --flow-rate 12lpm, 0.5m3/h, 0.02kg/s")
    try:
        val = float(m.group(1))
    except ValueError:
        raise _bad(f"Debi sayısı okunamadı: '{text}'.", "Örnek: --flow-rate 12lpm") from None
    unit = m.group(2) or "m3/s"
    if unit not in FLOW_UNITS:
        raise _bad(f"Bilinmeyen debi birimi: '{unit}'.", "Birimler: " + ", ".join(sorted(FLOW_UNITS)))
    if val <= 0:
        raise _bad("Debi pozitif olmalı.", "Örnek: --flow-rate 12lpm")
    k, kind = FLOW_UNITS[unit]
    return val * k, kind


def parse_outlet_p(text) -> dict[str, float]:
    """'150' -> {'*': 150};  'outlet_1=200,outlet_2=0' -> {...}  [Pa, gösterge basıncı]."""
    if text is None or str(text).strip() == "":
        return {}
    out: dict[str, float] = {}
    for part in str(text).replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = float(v)
            else:
                out["*"] = float(part)
        except ValueError:
            raise _bad(f"Çıkış basıncı okunamadı: '{part}'.",
                       "Örnek: --outlet-p 150 veya --outlet-p outlet_1=200,outlet_2=0 (Pa)") from None
    return out


def parse_vec(text, scale: float = 1.0) -> list[float] | None:
    """'x' '+y' '-z' '1,0,0' -> birim vektör (scale yalnızca konumlar için)."""
    if text is None or str(text).strip() == "":
        return None
    s = str(text).strip().lower()
    axes = {"x": [1.0, 0, 0], "y": [0, 1.0, 0], "z": [0, 0, 1.0]}
    if s.lstrip("+-") in axes:
        v = axes[s.lstrip("+-")]
        return [-c for c in v] if s.startswith("-") else list(v)
    try:
        v = [float(c) * scale for c in s.replace(";", ",").split(",")]
    except ValueError:
        raise _bad(f"Vektör okunamadı: '{text}'.", "Örnek: z, +x veya 0,0,1") from None
    if len(v) != 3:
        raise _bad(f"Vektör 3 bileşenli olmalı: '{text}'.", "Örnek: 0,0,1")
    return v


def _unit(v):
    n = math.sqrt(sum(c * c for c in v)) or 1.0
    return [c / n for c in v]


def vec(v) -> str:
    return "(" + " ".join(f"{x:.9g}" for x in v) + ")"


# ----------------------------------------------------------------------------- özellikler
def gas_props(cfg) -> dict:
    """Seçili akışkanın (fluid) termofiziksel özellikleri; --gas-* bayraklarıyla ezilir."""
    base = dict(GASES.get(cfg.fluid, GASES["air"]))
    for key, attr in (("M", "gas_mw"), ("cp", "gas_cp"), ("mu", "gas_mu"), ("Pr", "gas_pr")):
        v = getattr(cfg, attr, None)
        if v is not None:
            base[key] = float(v)
    liquid = "rho" in base
    R = R_UNIVERSAL / base["M"]
    T, p = float(cfg.t_in), float(cfg.p_op)
    if liquid:
        rho = float(cfg.rho) if cfg.rho is not None else base["rho"]
        gamma, c = 1.0, base.get("c", 1480.0)
    else:
        rho = p / (R * T)
        gamma = base["cp"] / (base["cp"] - R)
        c = math.sqrt(gamma * R * T)
    return {**base, "R": R, "rho": rho, "gamma": gamma, "c": c, "liquid": liquid,
            "nu": base["mu"] / rho, "T": T, "p": p}


def inlet_area(meta: dict) -> float:
    return sum(v["area_m2"] for k, v in meta.get("ports", {}).items() if k.startswith("inlet")) or 0.0


def ref_velocity(meta: dict, cfg, rho: float | None = None) -> float:
    """Etkin hız [m/s]: Re, türbülans başlangıcı, Mach ve bekçi için. Debi -> Q/A_giriş, dP -> sqrt(2dP/rho)."""
    rho = rho if rho is not None else cfg.resolved_rho()
    if cfg.bc == "flow_rate" and cfg.flow_rate:
        a = inlet_area(meta)
        if a > 0:
            q = cfg.flow_rate / rho if cfg.flow_rate_kind == "mass" else cfg.flow_rate
            return q / a
    if cfg.bc == "pressure" and cfg.dp:
        return math.sqrt(2.0 * abs(cfg.dp) / rho)
    if cfg.bc == "fan" and getattr(cfg, "fan_curve", None):
        a = inlet_area(meta)
        pts = parse_fan_curve(cfg.fan_curve)
        if a > 0:
            return 0.5 * pts[-1][0] / a   # çalışma noktası tahmini: serbest debinin yarısı
    return float(cfg.vel or 0.0)


def thermal_requested(cfg) -> bool:
    return cfg.wall_t is not None or cfg.wall_q is not None


def resolve_model(cfg, meta: dict | None = None) -> tuple[str, list[str]]:
    """'auto' modelini Mach / ısıl koşula göre çözer. (model, notlar)."""
    notes: list[str] = []
    model = cfg.model or "incompressible"
    g = gas_props(cfg)
    u = ref_velocity(meta or {}, cfg, g["rho"]) if meta else float(cfg.vel or 0.0)
    mach = u / g["c"] if g["c"] else 0.0
    if model == "auto":
        if g["liquid"]:
            model = "compressible" if thermal_requested(cfg) else "incompressible"
        elif mach >= MACH_HIGH:
            model = "highmach"
        elif mach >= MACH_COMPRESSIBLE or thermal_requested(cfg):
            model = "compressible"
        else:
            model = "incompressible"
        notes.append(f"MODEL_AUTO: Ma ~ {mach:.2f}"
                     f"{', ısıl duvar koşulu' if thermal_requested(cfg) else ''} -> {model}")
    elif model == "incompressible" and thermal_requested(cfg):
        model = "compressible"
        notes.append("MODEL_AUTO: duvar ısıl koşulu enerji denklemi gerektirir -> compressible (ideal gaz/sıvı)")
    return model, notes


def solver_profile(cfg, meta: dict | None = None) -> dict:
    """Çözücü uygulaması, şablon katmanları ve yan özellikler."""
    model, notes = resolve_model(cfg, meta)
    g = gas_props(cfg)
    transient = bool(cfg.transient) or model == "highmach"
    rotating = bool(cfg.rot_rpm)
    if model == "highmach":
        app, overlays = "rhoCentralFoam", ["compressible", "rhoCentralFoam"]
    elif model == "compressible":
        app = "rhoPimpleFoam" if transient else "rhoSimpleFoam"
        overlays = ["compressible", app]
    else:
        app = "pimpleFoam" if transient else "simpleFoam"
        overlays = ["pimpleFoam"] if transient else []
    u = ref_velocity(meta or {}, cfg, g["rho"]) if meta else float(cfg.vel or 0.0)
    return {"model": model, "app": app, "overlays": overlays, "compressible": model != "incompressible",
            "transient": transient, "highmach": model == "highmach", "rotating": rotating, "gas": g,
            "u_ref": u, "mach": u / g["c"] if g["c"] else 0.0, "notes": notes,
            "potential": model == "incompressible" and not transient and cfg.bc not in ("pressure", "fan")}


def validate_options(cfg, meta: dict, prof: dict) -> None:
    """Birbiriyle çelişen seçenekleri erken (ağdan önce) reddeder."""
    if cfg.flow == "external" and cfg.bc != "velocity":
        raise _bad("Dış akışta yalnızca serbest akış hızı (--vel / --mach) verilebilir.",
                   "--flow-rate / --dp iç akış (kanal, boru, manifold) içindir.")
    if cfg.bc == "velocity" and not (cfg.vel and cfg.vel > 0):
        raise _bad("Hız (--vel) veya --mach, --flow-rate, --dp verilmeli.", "Örnek: --vel 2 veya --flow-rate 12lpm")
    if cfg.bc == "pressure" and not cfg.dp:
        raise _bad("--dp sıfır olamaz.", "Örnek: --dp 250 (Pa, giriş toplam basıncı - çıkış basıncı)")
    if prof["highmach"] and prof["gas"]["liquid"]:
        raise _bad("Yüksek Mach çözücüsü (rhoCentralFoam) yalnızca ideal gaz içindir.", "--model compressible kullanın.")
    if prof["highmach"] and prof["rotating"]:
        raise _bad("rhoCentralFoam dönen bölge (MRF) desteklemez.",
                   "--model compressible (rhoSimpleFoam/rhoPimpleFoam) ile MRF kullanın.")
    if cfg.turb == "inviscid" and not prof["compressible"]:
        raise _bad("--turb inviscid yalnızca sıkıştırılabilir modellerde geçerlidir.",
                   "--model compressible veya highmach seçin; sıkıştırılamazda laminar kullanın.")
    if cfg.wall_t is not None and cfg.wall_q is not None:
        raise _bad("Duvarda aynı anda sıcaklık ve ısı akısı verilemez.", "--wall-t veya --wall-q'dan birini seçin.")
    if cfg.wall_t is not None and cfg.wall_t <= 0:
        raise _bad("Duvar sıcaklığı Kelvin cinsinden pozitif olmalı.", "Örnek: --wall-t 350")
    if cfg.t_in <= 0 or cfg.p_op <= 0:
        raise _bad("--t-in [K] ve --p-op [Pa, mutlak] pozitif olmalı.", "Örnek: --t-in 293.15 --p-op 101325")
    outs = parse_outlet_p(cfg.outlet_p)
    if outs and cfg.flow == "external":
        raise _bad("--outlet-p yalnızca iç akışta geçerlidir.", "Dış akışta çıkış ortam basıncındadır (--p-op).")
    names = [p for p in meta.get("patches", []) if p.startswith("outlet")]
    bad = [k for k in outs if k != "*" and k not in names]
    if bad:
        raise _bad(f"Bilinmeyen çıkış adı: {', '.join(bad)}.", f"Mevcut çıkışlar: {', '.join(names) or '-'}")
    if cfg.bc == "fan":
        if cfg.flow == "external" or prof["highmach"]:
            raise _bad("Fan eğrisi yalnızca iç akışta ve sıkıştırılamaz/compressible modelde kullanılabilir.",
                       "--flow internal ve --model incompressible|compressible seçin.")
        parse_fan_curve(cfg.fan_curve)
    tab = parse_inlet_table(getattr(cfg, "inlet_table", None))
    if tab:
        if not prof["transient"] or prof["highmach"]:
            raise _bad("--inlet-table zamana bağlı çözüm ister (yüksek Mach hariç).",
                       "--transient ekleyin; kararlı çözümde giriş sabittir.")
        if cfg.bc == "fan":
            raise _bad("Fan eğrisi ile --inlet-table birlikte kullanılamaz.", "Birini seçin.")
    rough = getattr(cfg, "roughness", None)
    if rough is not None and rough < 0:
        raise _bad("--roughness negatif olamaz [mm].", "Örnek: --roughness 0.05 (ticari çelik boru ~0.045 mm)")
    if getattr(cfg, "porous", None):
        if prof["highmach"]:
            raise _bad("Gözenekli bölge rhoCentralFoam ile kullanılamaz.", "--model compressible seçin.")
        parse_porous(cfg.porous, cfg.scale)
    if cfg.transient and cfg.end_time is not None and cfg.end_time <= 0:
        raise _bad("--end-time pozitif olmalı [s].", "Örnek: --end-time 2.5 (veya auto)")


# ----------------------------------------------------------------------------- faz 9: gelişmiş sınır koşulları
def parse_inlet_table(text) -> dict | None:
    """--inlet-table: zamana bağlı giriş çarpanı f(t) (sınır koşulu değeri x f).
    't:f,t:f,...' (doğrusal ara değer, uçlarda sabit) | 'puls:genlik,frekans[,ortalama]' (f = ort + A sin 2 pi f t,
    tek periyot tablo + periyodik tekrar) | 'rampa:sure' (0 -> 1 doğrusal, sonra sabit)."""
    if text in (None, ""):
        return None
    t = str(text).strip().lower().replace(" ", "")
    try:
        if t.startswith(("puls:", "pulse:", "sin:")):
            v = [float(x) for x in t.split(":", 1)[1].split(",")]
            amp, freq = v[0], v[1]
            mean = v[2] if len(v) > 2 else 1.0
            if freq <= 0:
                raise ValueError
            n = 32
            pts = [(i / (n * freq), mean + amp * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]
            return {"points": pts, "repeat": True, "label": f"puls: {mean:g} + {amp:g} sin(2 pi {freq:g} t)"}
        if t.startswith(("rampa:", "ramp:")):
            tr = float(t.split(":", 1)[1])
            if tr <= 0:
                raise ValueError
            return {"points": [(0.0, 0.0), (tr, 1.0)], "repeat": False, "label": f"rampa {tr:g} s"}
        pts = []
        for item in t.split(","):
            a, b = item.split(":")
            pts.append((float(a), float(b)))
        pts.sort()
        if len(pts) < 2 or pts[0][0] < 0:
            raise ValueError
        return {"points": pts, "repeat": False, "label": "tablo " + ", ".join(f"{a:g}s:{b:g}" for a, b in pts)}
    except (ValueError, IndexError):
        raise _bad(f"Geçersiz --inlet-table: {text}",
                   "Örnek: '0:0,0.5:1,2:1' (zaman:çarpan) | 'puls:0.3,2' (genlik, Hz) | 'rampa:0.5' (s)") from None


def _f1(key: str, tab: dict, fmt) -> list[str]:
    """OpenFOAM Function1 tablo girdisi (sözlük biçimi; periyodikse outOfBounds repeat)."""
    vals = " ".join(f"({t:.9g} {fmt(f)})" for t, f in tab["points"])
    return [key, "{", "    type            table;", f"    values          ({vals});",
            f"    outOfBounds     {'repeat' if tab['repeat'] else 'clamp'};", "}"]


def parse_porous(text, scale: float) -> dict | None:
    """--porous 'box=x0,y0,z0,x1,y1,z1;d=1e7;f=100[;dir=x]'  veya  'box=...;dp=50@1,180@2[;len=20][;dir=x]'.
    box ve len model biriminde (mm). dp=Pa@m/s çiftleri (yüzey hızı) -> Darcy-Forchheimer katsayıları uydurulur."""
    if text in (None, ""):
        return None
    d = {}
    for part in str(text).replace(" ", "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            d[k.lower()] = v
    try:
        box = [float(x) * scale for x in d["box"].split(",")]
        if len(box) != 6 or any(box[i] >= box[i + 3] for i in range(3)):
            raise ValueError
        out = {"box": box, "dir": None, "d": None, "f": None, "curve": None, "len": None}
        if "dir" in d:
            out["dir"] = _unit(parse_vec(d["dir"]))
        if "dp" in d:
            out["curve"] = [(float(b), float(a)) for a, b in (x.split("@") for x in d["dp"].split(","))]
            if "len" in d:
                out["len"] = float(d["len"]) * scale
        else:
            out["d"], out["f"] = float(d.get("d", 0)), float(d.get("f", 0))
            if out["d"] < 0 or out["f"] < 0 or out["d"] + out["f"] == 0:
                raise ValueError
        return out
    except (KeyError, ValueError, TypeError):
        raise _bad(f"Geçersiz --porous: {text}",
                   "Örnek: 'box=90,-6,-6,110,6,6;d=5e8;f=0' veya 'box=...;dp=50@1,180@2;len=20;dir=x' "
                   "(box/len mm, dp Pa @ m/s)") from None


def porous_coeffs(por: dict, rho: float, mu: float, flow_dir) -> tuple[float, float, float]:
    """(d [1/m2], f [1/m], kalınlık L [m]). dp/L = mu d U + rho f U^2 / 2 en küçük kareler (a, b >= 0)."""
    box = por["box"]
    ax = _unit(por["dir"] or flow_dir or [1.0, 0, 0])
    ext = [box[i + 3] - box[i] for i in range(3)]
    length = por["len"] or sum(abs(ax[i]) * ext[i] for i in range(3))
    if por["curve"] is None:
        return por["d"], por["f"], length
    pts = por["curve"]
    # [U, U^2] [a, b]^T = dp/L
    s11 = sum(u * u for u, _ in pts)
    s12 = sum(u ** 3 for u, _ in pts)
    s22 = sum(u ** 4 for u, _ in pts)
    r1 = sum(u * dp / length for u, dp in pts)
    r2 = sum(u * u * dp / length for u, dp in pts)
    det = s11 * s22 - s12 * s12
    if len(pts) >= 2 and abs(det) > 1e-30:
        a = (r1 * s22 - r2 * s12) / det
        b = (s11 * r2 - s12 * r1) / det
    else:
        a, b = r1 / s11, 0.0
    if a < 0:   # yalnızca karesel
        a, b = 0.0, r2 / s22
    if b < 0:   # yalnızca doğrusal
        a, b = r1 / s11, 0.0
    return a / mu, 2 * b / rho, length


def porous_values(por: dict, d: float, f: float, flow_dir) -> dict:
    vecs = [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]]
    if por["dir"]:
        e1 = _unit(por["dir"])
        e2 = min(vecs, key=lambda v: abs(sum(v[i] * e1[i] for i in range(3))))
        e2 = _unit([e2[i] - sum(e2[j] * e1[j] for j in range(3)) * e1[i] for i in range(3)])
        dv, fv = (d, d * 1e3, d * 1e3), (f, f * 1e3, f * 1e3)   # yanal akış ~engellenir (petek / filtre)
    else:
        e1, e2 = [1.0, 0, 0], [0, 1.0, 0]
        dv, fv = (d, d, d), (f, f, f)
    b = por["box"]
    return {"POR_MIN": vec(b[:3]), "POR_MAX": vec(b[3:]), "POR_D": vec(dv), "POR_F": vec(fv),
            "POR_E1": vec(e1), "POR_E2": vec(e2)}


def parse_fan_curve(text) -> list[tuple[float, float]]:
    """--fan-curve 'Q:dp,Q:dp,...'  Q birimli (12lpm, 0.5m3/h; birimsiz = L/dk), dp Pa (fanın toplam basınç artışı)."""
    pts = []
    try:
        for item in str(text).replace(" ", "").split(","):
            q, dp = item.split(":")
            m = re.fullmatch(r"([0-9.eE+-]+)([a-z/0-9]*)", q.lower())
            unit = m.group(2) or "lpm"
            if unit not in FLOW_UNITS or FLOW_UNITS[unit][1] != "vol":
                raise ValueError
            pts.append((float(m.group(1)) * FLOW_UNITS[unit][0], float(dp)))
    except (ValueError, AttributeError, CFDError):
        raise _bad(f"Geçersiz --fan-curve: {text}",
                   "Örnek: '0:300,20:200,40:0' (L/dk : Pa) veya '0m3/h:250,100m3/h:0'") from None
    pts.sort()
    if len(pts) < 2 or any(b[1] > a[1] for a, b in zip(pts, pts[1:])):
        raise _bad("Fan eğrisi en az 2 nokta içermeli ve debi arttıkça basınç azalmalı.",
                   "Örnek: '0:300,20:200,40:0' (L/dk : Pa)")
    return pts


# ----------------------------------------------------------------------------- şablon değerleri
def _ent(*lines) -> str:
    return "\n".join(f"        {ln}" for ln in lines if ln is not None)


def _patch(name: str, *lines) -> str:
    return f"    {name}\n    {{\n" + _ent(*lines) + "\n    }"


def boundary_values(meta: dict, cfg, prof: dict, u_vec: list[float], plan: dict | None = None) -> dict:
    """U, p, T, alphat ve termofizik şablon alanları."""
    g = prof["gas"]
    comp = prof["compressible"]
    rho = g["rho"] if comp else cfg.resolved_rho()
    p_op = float(cfg.p_op)
    pk = (lambda v: p_op + v) if comp else (lambda v: v / rho)  # gösterge Pa -> şablon birimi
    ext = cfg.flow == "external"
    outs = parse_outlet_p(cfg.outlet_p)
    p_out = outs.get("*", 0.0)
    inviscid = cfg.turb == "inviscid"
    hm = prof["highmach"]
    supersonic = hm and prof["mach"] >= 1.0
    # zamana bağlı gaz akışında çıkış yansımasız olmalı: sabit p çıkışı + sabit U girişi sönümsüz akustik
    # rezonatör oluşturur (rhoPimpleFoam ani başlatmada p -> pMin, T -> 4 K, FPE). Sıvıda (psi = 0) gerekmez.
    wave = hm or (comp and prof["transient"] and not g["liquid"])
    lchar = (plan or {}).get("lref_m") or meta.get("lref_m") or meta.get("longest_edge_m") or 1.0

    u_in = _ent("type            fixedValue;", f"value           uniform {vec(u_vec)};")
    tab = parse_inlet_table(getattr(cfg, "inlet_table", None))
    if tab and cfg.bc == "velocity":
        u_in = _ent("type            uniformFixedValue;",
                    *_f1("uniformValue", tab, lambda f: vec([c * f for c in u_vec])),
                    f"value           uniform {vec(u_vec)};")
    u_out = _ent("type            inletOutlet;", "inletValue      uniform (0 0 0);",
                 f"value           uniform {vec(u_vec) if ext else '(0 0 0)'};")
    p_in = _ent("type            zeroGradient;")
    t_in_bc = _ent("type            fixedValue;", f"value           uniform {cfg.t_in:.9g};")
    u_patch, p_patch, t_patch = [], [], []

    if hm:
        if ext or supersonic:  # dış akış / süpersonik giriş: tüm karakteristikler içeri -> p sabit
            p_in = _ent("type            fixedValue;", f"value           uniform {p_op:.9g};")
        p_out_bc = _ent("type            waveTransmissive;", "field           p;", "psi             thermo:psi;",
                        f"gamma           {g['gamma']:.6g};", f"fieldInf        {pk(p_out):.9g};",
                        f"lInf            {lchar:.6g};", f"value           uniform {pk(p_out):.9g};")
        if supersonic and ext:
            p_out_bc = _ent("type            zeroGradient;")
    elif wave:
        p_out_bc = _ent("type            waveTransmissive;", "field           p;", "psi             thermo:psi;",
                        f"gamma           {g['gamma']:.6g};", f"fieldInf        {pk(p_out):.9g};",
                        f"lInf            {lchar:.6g};", f"value           uniform {pk(p_out):.9g};")
    else:
        p_out_bc = _ent("type            fixedValue;", f"value           uniform {pk(p_out):.9g};")

    if cfg.bc == "flow_rate":
        a_tot = inlet_area(meta)
        for nm, port in meta.get("ports", {}).items():
            if not nm.startswith("inlet"):
                continue
            share = cfg.flow_rate * port["area_m2"] / a_tot
            if cfg.flow_rate_kind == "mass" and comp:
                key, val, extra = "massFlowRate", share, ["rho             rho;", f"rhoInlet        {rho:.9g};"]
            else:
                key, val, extra = "volumetricFlowRate", share / rho if cfg.flow_rate_kind == "mass" else share, []
            lines = (_f1(key, tab, lambda f, v=val: f"{v * f:.9g}") if tab else [f"{key:<15} {val:.9g};"]) + extra
            u_patch.append(_patch(nm, "type            flowRateInletVelocity;", *lines,
                                  "extrapolateProfile false;", "value           uniform (0 0 0);"))
    elif cfg.bc == "pressure":
        p0 = pk(float(cfg.dp))
        u_in = _ent("type            pressureInletOutletVelocity;", "value           uniform (0 0 0);")
        if tab:   # zamanla değişen basınç farkı: uniformTotalPressure / uniformFixedValue
            p0f = lambda f: f"{pk(float(cfg.dp) * f):.9g}"  # noqa: E731
            if cfg.dp_type == "static":
                p_in = _ent("type            uniformFixedValue;", *_f1("uniformValue", tab, p0f),
                            f"value           uniform {p0:.9g};")
            else:
                rho_l = ["rho             rho;", "psi             none;", "gamma           1;"] if comp else []
                p_in = _ent("type            uniformTotalPressure;", *rho_l, *_f1("p0", tab, p0f),
                            f"value           uniform {p0:.9g};")
        elif cfg.dp_type == "static":
            p_in = _ent("type            fixedValue;", f"value           uniform {p0:.9g};")
        elif hm:
            p_in = _ent("type            totalPressure;", "rho             none;", "psi             thermo:psi;",
                        f"gamma           {g['gamma']:.6g};", f"p0              uniform {p0:.9g};",
                        f"value           uniform {p0:.9g};")
            t_in_bc = _ent("type            totalTemperature;", "psi             thermo:psi;",
                           f"gamma           {g['gamma']:.6g};", f"T0              uniform {cfg.t_in:.9g};",
                           f"value           uniform {cfg.t_in:.9g};")
        elif comp:
            p_in = _ent("type            totalPressure;", "rho             rho;", "psi             none;",
                        "gamma           1;", f"p0              uniform {p0:.9g};", f"value           uniform {p0:.9g};")
        else:
            p_in = _ent("type            totalPressure;", f"p0              uniform {p0:.9g};",
                        f"value           uniform {p0:.9g};")

    if cfg.bc == "fan":
        pts = parse_fan_curve(cfg.fan_curve)
        # fanPressure: giriş toplam basıncı = p0 + dp_fan(Q). Q akı birimiyle (sıkıştırılabilir: kg/s), dp şablon birimi.
        qf = (lambda q: q * rho) if comp else (lambda q: q)
        df = (lambda d: d) if comp else (lambda d: d / rho)
        vals_ = " ".join(f"({qf(q):.9g} {df(d):.9g})" for q, d in pts)
        rho_l = ["rho             rho;", "psi             none;", "gamma           1;"] if comp else []
        u_in = _ent("type            pressureInletOutletVelocity;", "value           uniform (0 0 0);")
        p_in = _ent("type            fanPressure;", "direction       in;", *rho_l,
                    "fanCurve", "{", "    type            table;", f"    values          ({vals_});",
                    "    outOfBounds     clamp;", "}", f"p0              uniform {pk(0.0):.9g};",
                    f"value           uniform {pk(0.0):.9g};")

    for nm, v in outs.items():
        if nm == "*":
            continue
        if wave:
            p_patch.append(_patch(nm, "type            waveTransmissive;", "field           p;",
                                  "psi             thermo:psi;", f"gamma           {g['gamma']:.6g};",
                                  f"fieldInf        {pk(v):.9g};", f"lInf            {lchar:.6g};",
                                  f"value           uniform {pk(v):.9g};"))
        else:
            p_patch.append(_patch(nm, "type            fixedValue;", f"value           uniform {pk(v):.9g};"))

    if cfg.wall_t is not None:
        t_wall = _ent("type            fixedValue;", f"value           uniform {cfg.wall_t:.9g};")
    elif cfg.wall_q is not None:
        t_wall = _ent("type            externalWallHeatFluxTemperature;", "mode            flux;",
                      f"q               uniform {cfg.wall_q:.9g};", "kappaMethod     fluidThermo;",
                      f"value           uniform {cfg.t_in:.9g};")
    else:
        t_wall = _ent("type            zeroGradient;")

    if comp:
        p_dims, p_init = "[1 -1 -2 0 0 0 0]", f"{pk(p_out if not ext else 0.0):.9g}"
        if hm and not ext and cfg.bc == "pressure":
            # iç süpersonik akış (lüle): alan giriş toplam basıncıyla başlar, akış çıkıştan gelen genişleme dalgasıyla
            # kurulur. Çıkış basıncıyla başlatmak girişte 10:1 sıçrama yaratır -> köşe hücresi patlar (FPE).
            p_init = f"{pk(float(cfg.dp)):.9g}"
    else:
        p_dims, p_init = "[0 2 -2 0 0 0 0]", "0"
    vals = {
        "U_INLET_BC": u_in, "U_OUTLET_BC": u_out, "U_WALL": "slip" if inviscid else "noSlip",
        "U_PATCH_BC": "\n".join(u_patch), "P_DIMS": p_dims, "P_INIT": p_init,
        "P_INLET_BC": p_in, "P_OUTLET_BC": p_out_bc, "P_PATCH_BC": "\n".join(p_patch),
        "T_INLET_BC": t_in_bc, "T_IN": f"{cfg.t_in:.9g}", "T_INIT": f"{cfg.t_in:.9g}", "T_WALL_BC": t_wall,
        "T_PATCH_BC": "\n".join(t_patch),
        "ALPHAT_WALL": _ent("type            compressible::alphatWallFunction;", "Prt             0.85;",
                            "value           uniform 0;") if (comp and cfg.turb not in ("laminar", "inviscid"))
        else _ent("type            calculated;", "value           uniform 0;"),
    }
    if comp:
        liquid = g["liquid"]
        vals.update({
            "GAS_LABEL": g["label"], "THERMO_TYPE": "hePsiThermo" if hm else "heRhoThermo",
            "EOS": "rhoConst" if liquid else "perfectGas",
            "ENERGY": "sensibleInternalEnergy" if hm else "sensibleEnthalpy",
            "MOL_WEIGHT": f"{g['M']:.6g}", "CP": f"{g['cp']:.6g}", "MU": "0" if inviscid else f"{g['mu']:.6g}",
            "PR": f"{g['Pr']:.6g}",
            "EOS_DICT": f"    equationOfState\n    {{\n        rho             {g['rho']:.6g};\n    }}" if liquid else "",
        })
    return vals


def function_object_values(cfg, prof: dict, rho_report: float) -> dict:
    """controlDict / FO yer tutucuları (basınç, kuvvet yoğunluğu, izlenen alanlar)."""
    comp = prof["compressible"]
    if comp:
        prho = "        rho             rho;"
        frho = f"        rho             rho;\n        rhoInf          {rho_report:.9g};"
        pref = f"{float(cfg.p_op):.9g}"
    else:
        prho = f"        rho             rhoInf;\n        rhoInf          {rho_report:.9g};"
        frho = prho
        pref = "0"
    return {"PRESSURE_RHO": prho, "FORCE_RHO": frho, "P_REF": pref,
            "MINMAX_FIELDS": "U p T" if comp else "U p", "PATCH_EXTRA_FIELDS": " T" if comp else ""}


def time_values(meta: dict, cfg, prof: dict, plan: dict) -> dict:
    """Kararlı: iterasyon; zamana bağlı: uç zaman, başlangıç adımı, maxCo, yazma aralığı."""
    if not prof["transient"]:
        it = int(cfg.iters)
        return {"END_TIME": it, "DELTA_T": 1, "TIME_CONTROLS": "", "WRITE_CONTROL": "timeStep",
                "WRITE_INTERVAL": max(it // 5, 1),  # ara kayıt: zaman aşımında --resume ile devam "DDT_SCHEME": "steadyState", "N_OUTER": 1,
                "end_time": float(it), "dt": 1.0}
    u = max(prof["u_ref"], 1e-6)
    c = prof["gas"]["c"] if prof["highmach"] else 0.0
    dmin = plan["d0"] / 2 ** plan["lmax"]
    max_co = cfg.max_co if cfg.max_co else (0.2 if prof["highmach"] else 0.9)
    end = cfg.end_time
    if not end:
        if cfg.flow == "external":
            lref = plan.get("lref_m") or meta["lref_m"]
            span = (plan["hi"][0] - plan["lo"][0], plan["hi"][1] - plan["lo"][1], plan["hi"][2] - plan["lo"][2])
            if prof["highmach"]:
                end = 2.0 * max(span) / u  # 2 tünel geçiş süresi: şok yapısı oturur (STEADY_STATE denetler)
            else:
                end = 100.0 * lref / u     # ~15 girdap kopma periyodu (St ~ 0.2)
        else:
            q = u * max(inlet_area(meta), 1e-12)
            end = (5.0 if not prof["highmach"] else 3.0) * meta["volume_m3"] / q
    dt0 = 0.25 * max_co * dmin / (u + c)
    lines = ["adjustTimeStep  yes;", f"maxCo           {max_co:.6g};", f"maxDeltaT       {end / 50:.6g};"]
    return {"END_TIME": f"{end:.6g}", "DELTA_T": f"{dt0:.6g}", "TIME_CONTROLS": "\n".join(lines) + "\n",
            "WRITE_CONTROL": "adjustable", "WRITE_INTERVAL": f"{end / 10:.6g}",
            "DDT_SCHEME": "backward", "N_OUTER": 3 if max_co > 1.0 else 1, "end_time": end, "dt": dt0,
            "max_co": max_co}


def rotor_values(meta: dict, cfg, plan: dict) -> dict:
    """MRF bölgesi: eksen, merkez, yarıçap, boy (model birimi x scale), omega [rad/s]."""
    sc = cfg.scale
    bmin, bmax = meta["bbox_min"], meta["bbox_max"]
    center = [(bmin[i] + bmax[i]) / 2 for i in range(3)]
    if cfg.flow == "external":
        default_axis = meta["flow_dir"]
    else:
        default_axis = meta.get("inlet_inward") or [1.0, 0, 0]
    axis = _unit(parse_vec(cfg.rot_axis) or default_axis)
    origin = parse_vec(cfg.rot_origin, sc) or center
    corners = [[(bmin[0], bmax[0])[i & 1], (bmin[1], bmax[1])[(i >> 1) & 1], (bmin[2], bmax[2])[(i >> 2) & 1]]
               for i in range(8)]

    def radial(pt):
        d = [pt[i] - origin[i] for i in range(3)]
        a = sum(d[i] * axis[i] for i in range(3))
        return math.sqrt(max(sum(x * x for x in d) - a * a, 0.0)), a
    rad = [radial(c) for c in corners]
    radius = cfg.rot_radius * sc if cfg.rot_radius else 1.15 * max(r for r, _ in rad)
    if cfg.rot_length:
        length = cfg.rot_length * sc
        a0, a1 = -length / 2, length / 2
    else:
        lo_a, hi_a = min(a for _, a in rad), max(a for _, a in rad)
        pad = 0.1 * (hi_a - lo_a) + 1e-9
        a0, a1 = lo_a - pad, hi_a + pad
    p1 = [origin[i] + axis[i] * a0 for i in range(3)]
    p2 = [origin[i] + axis[i] * a1 for i in range(3)]
    omega = float(cfg.rot_rpm) * 2 * math.pi / 60
    patch = "body_rotor" if cfg.flow == "external" else "wall_rotor"
    return {"ROT_ORIGIN": vec(origin), "ROT_AXIS": vec(axis), "ROT_OMEGA": f"{omega:.9g}", "ROT_P1": vec(p1),
            "ROT_P2": vec(p2), "ROT_RADIUS": f"{radius:.9g}", "ROTOR_PATCH": patch, "COFR": vec(origin),
            # bölge snappyHexMesh'te silindir yüzeyine oturtulur (uyumlu arayüz); topoSet yalnızca kümeyi okur.
            # (cylinderToCell merdiven sınırı MRF bağıl akısında sahte kaynak üretir: tork %10-50 hatalı.)
            "ROT_CELL_SOURCE": "zoneToCell", "ROT_CELL_ARGS": "        zones   (rotor);",
            "omega": omega, "axis": axis, "origin": origin, "radius": radius, "length": a1 - a0, "patch": patch}


def model_label(prof: dict) -> str:
    return {"incompressible": "sıkıştırılamaz", "compressible": "sıkıştırılabilir (ideal gaz)",
            "highmach": "yüksek Mach (yoğunluk tabanlı)"}.get(prof["model"], prof["model"])


def bc_label(cfg) -> str:
    if cfg.bc == "flow_rate":
        unit = "kg/s" if cfg.flow_rate_kind == "mass" else "m3/s"
        txt = f"debi {cfg.flow_rate:.6g} {unit}"
    elif cfg.bc == "pressure":
        txt = f"dP {cfg.dp:g} Pa ({'toplam' if cfg.dp_type != 'static' else 'statik'})"
    elif cfg.bc == "fan":
        txt = f"fan eğrisi {cfg.fan_curve} (L/dk:Pa)"
    else:
        txt = f"U {cfg.vel:g} m/s"
    if getattr(cfg, "inlet_table", ""):
        txt += f" x f(t) [{cfg.inlet_table}]"
    if cfg.outlet_p:
        txt += f" | çıkış p {cfg.outlet_p}"
    return txt
