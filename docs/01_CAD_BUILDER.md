# 01 — CAD BUILDER (build123d parametrik geometri)

Amac: `cfd_tool.py opt/sweep` icin `build_geometry(*params) -> str` fonksiyonlu kisa betik yazmak.
Betik `geometries/<ad>.py` olarak kaydedilir. Fonksiyon STEP yazar ve **dosya yolunu (str)** dondurur.

## Zorunlu kurallar
1. Birim **mm**. Arac `--scale 0.001` ile metreye cevirir.
2. Ic akista model **akiskan hacmidir** (borunun ici dolu kati). Et kalinligi CIZME.
3. Dis akista model **kati cisimdir**. Tunel CIZME (blockMesh uretir).
4. Giris/cikis agizlari **duzlemsel** ve bir eksene dik olmali; en uc noktada bulunmali.
5. Tek kapali kati (Solid). Birden fazla parca varsa `+` ile birlestir.
6. Cikti yolu: `os.environ.get("CFD_GEOM_OUT", "geometries/_gen")` altinda, parametreleri iceren ad.
7. Gecersiz parametrede `raise ValueError("...")` (optimizer bunu FAILED + ceza olarak atlar).
8. Cikis kanalini cikis capinin en az 3 kati uzun tut (geri akis uyarisini onler).

## Beyaz liste (yalnizca bunlari kullan)
`BuildPart, BuildSketch, BuildLine, Box, Cylinder, Sphere, Cone, Torus, Circle, Rectangle, RectangleRounded,
Line, Polyline, TangentArc, ThreePointArc, Spline, Plane, Pos, Rot, Axis, Locations, extrude, revolve, sweep,
loft, fillet, chamfer, Mode, export_step`

## Sablon A — tek parametre (difuzor acisi)
```python
import math, os
from build123d import Cone, Cylinder, Pos, Rot, export_step

def build_geometry(half_angle_deg: float) -> str:
    d_in, d_out, l_in, l_out = 20.0, 40.0, 40.0, 120.0
    if not 2 <= half_angle_deg <= 30:
        raise ValueError("aci 2-30 derece olmali")
    l_cone = (d_out - d_in) / 2 / math.tan(math.radians(half_angle_deg))
    inlet = Pos(l_in / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(d_in / 2, l_in)
    cone = Pos(l_in + l_cone / 2, 0, 0) * Rot(0, 90, 0) * Cone(d_in / 2, d_out / 2, l_cone)
    outlet = Pos(l_in + l_cone + l_out / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(d_out / 2, l_out)
    part = inlet + cone + outlet
    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"diffuser_a{half_angle_deg:g}.step")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    export_step(part, out)
    return out
```
Calistir: `cfd.bat opt --script geometries/diffuser.py --min 3 --max 25 --vel 5 --evals 10`

## Sablon B — iki parametre (90 derece dirsek)
Hazir dosya: `geometries/parametric_elbow.py` -> `build_geometry(bend_radius, diameter)`.
Giris -x, cikis +y: `--inlet-dir -x --outlet-dir +y`.

## Sablon C — coklu cikis (T-manifold, iki parametre)
```python
import os
from build123d import Cylinder, Pos, Rot, export_step

def build_geometry(d_main: float, d_branch: float) -> str:
    if not 0.5 * d_main <= d_branch <= 1.5 * d_main:
        raise ValueError("kol capi ana capin 0.5-1.5 kati olmali")
    main = Pos(50, 0, 0) * Rot(0, 90, 0) * Cylinder(d_main / 2, 100)
    cross = Pos(100, 0, 0) * Rot(90, 0, 0) * Cylinder(d_branch / 2, 140)
    part = main + cross
    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"tee_{d_main:g}_{d_branch:g}.step")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    export_step(part, out)
    return out
```
Calistir: `cfd.bat sweep --script geometries/tee.py --values "16,16;16,20;16,24" --vel 2 --inlet-dir -x --outlet-dir +y,-y`
Ayni duzlemdeki kopuk agizlar otomatik `outlet_1`, `outlet_2`... olur.

## Kontrol
Betigi yazdiktan sonra: `python geometries/<ad>.py` (varsa `__main__`) veya tek noktali `sweep` + `--dry-run` yerine
`cfd.bat run geometries/_gen/<dosya>.step --vel 2 --dry-run` -> `PREFLIGHT OK` beklenir.
