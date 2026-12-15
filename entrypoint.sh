#!/bin/bash
# CFD_ENGINE giris betigi: OpenFOAM ortamini yukler, sanal ekrani hazirlar, komutu calistirir.
set -e
OF_BASHRC="/usr/lib/openfoam/openfoam2406/etc/bashrc"
if [ -f "$OF_BASHRC" ]; then
    # DIKKAT: OpenFOAM bashrc konumsal argumanlari (VAR=deger / dosya) yorumlar ve calistirir.
    # Komutun iki kez calismamasi icin argumanlar saklanir, bashrc argumansiz yuklenir.
    ARGS=("$@")
    set --
    set +e
    # shellcheck disable=SC1090
    source "$OF_BASHRC" >/dev/null 2>&1
    set -e
    set -- "${ARGS[@]}"
else
    echo "[WARN] OpenFOAM bashrc bulunamadi: $OF_BASHRC" >&2
fi
export PYVISTA_OFF_SCREEN=true
export MPLBACKEND=Agg
mkdir -p /tmp/cfd_work
cd /workspace 2>/dev/null || true
# Ilk acilis: test geometrileri (git'e girmez) ve eksik sablonlar otomatik kurulur; var olanlara dokunulmaz.
if [ -f setup_tool.py ] && [ ! -f geometries/test_manifold_hollow.step ]; then
    python setup_tool.py --keep >/dev/null 2>&1 || echo "[WARN] setup_tool.py calistirilamadi" >&2
fi
if [ "$#" -eq 0 ]; then
    exec streamlit run app.py --server.port 8501 --server.address 0.0.0.0 --server.headless true \
        --browser.gatherUsageStats false
fi
exec "$@"
