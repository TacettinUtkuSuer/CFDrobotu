"""Parametrik 90 derece dirsek (ic akis hacmi) - CFD_ENGINE opt/sweep ornegi.

Parametreler (mm):
    bend_radius : dirsek merkez hatti yaricapi (D'den buyuk olmali)
    diameter    : boru ic capi

Giris -x yuzeyinde (x=0), cikis +y yuzeyinde. Kullanim:
    python cfd_tool.py opt   --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 \
                             --inlet-dir -x --outlet-dir +y --evals 12
    python cfd_tool.py sweep --script geometries/parametric_elbow.py --values "15,20;30,20;60,20" --vel 2 \
                             --inlet-dir -x --outlet-dir +y
"""
import os

from build123d import BuildLine, BuildPart, BuildSketch, Circle, Line, Plane, TangentArc, export_step, sweep

L_IN = 60.0   # giris duz kolu [mm]
L_OUT = 80.0  # cikis duz kolu [mm] (geri akisa karsi uzun tutulur)


def build_geometry(bend_radius: float, diameter: float) -> str:
    r, d = float(bend_radius), float(diameter)
    if r <= 0.6 * d:
        raise ValueError(f"bend_radius ({r}) > 0.6*diameter ({0.6 * d}) olmali")
    with BuildPart() as part:
        with BuildLine() as path:
            l1 = Line((0, 0, 0), (L_IN, 0, 0))
            arc = TangentArc(l1 @ 1, (L_IN + r, r, 0), tangent=l1 % 1)
            Line(arc @ 1, (L_IN + r, r + L_OUT, 0))
        with BuildSketch(Plane(origin=(0, 0, 0), z_dir=(1, 0, 0))):
            Circle(d / 2)
        sweep(path=path.wire())
    out_dir = os.environ.get("CFD_GEOM_OUT", os.path.join(os.path.dirname(__file__), "_gen"))
    os.makedirs(out_dir, exist_ok=True)
    path_out = os.path.join(out_dir, f"elbow_r{r:g}_d{d:g}.step")
    export_step(part.part, path_out)
    return path_out


if __name__ == "__main__":
    print(build_geometry(30, 20))
