"""Geometri hazirlama: birim sigortasi, sizdirmaz STL, coklu cikis, giris yonu, locationInMesh, Aref.

Bu modulun agir kismi (OpenCASCADE / trimesh) DAIMA kisa omurlu ayri bir alt surecte calisir:
    python -m core.cad '{"cmd": "prepare", ...}'
Ust surec yalnizca `prepare_geometry()` / `build_parametric()` cagirir ve JSON sonucu alir.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

from core import call_python_module, emit_error, emit_json

DIRS = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0),
        "+z": (0, 0, 1), "-z": (0, 0, -1)}
JITTER = (1.37e-5, 2.11e-5, 1.73e-5)  # blockMesh yuzey cakismasini onleyen asal kaydirma [m]
UNIT_MIN_M, UNIT_MAX_M = 0.001, 50.0


# =============================================================================
# Ust surec API'si (hafif; agir kutuphane import etmez)
# =============================================================================
def prepare_geometry(source: str, out_dir: str, flow: str = "internal", scale: float = 0.001,
                     force_scale: bool = False, inlet_dir: str | None = None,
                     outlet_dirs: str | None = None, flow_dir: str = "+x",
                     timeout: float = 30.0, extract_fluid: str = "auto",
                     preview_file: str | None = None) -> dict:
    """STEP/STL/klasor -> constant/triSurface/domain.stl + meta sozlugu (izole alt surec).

    extract_fluid: auto | on | off  (cidarli parcadan ic akiskan hacmi cikarma, yalnizca STEP + ic akis)
    preview_file : verilirse 3B onizleme verisi (.npz) buraya yazilir.
    """
    args = {"cmd": "prepare", "source": str(source), "out_dir": str(out_dir), "flow": flow,
            "scale": scale, "force_scale": force_scale, "inlet_dir": inlet_dir,
            "outlet_dirs": outlet_dirs, "flow_dir": flow_dir, "extract_fluid": extract_fluid,
            "preview_file": str(preview_file) if preview_file else None}
    return call_python_module("core.cad", args, timeout=timeout, stage="CAD")


def build_parametric(script: str, params: list[float], out_dir: str, timeout: float = 30.0) -> str:
    """Kullanici betigindeki build_geometry(*params) fonksiyonunu izole surecte calistirir."""
    args = {"cmd": "build", "script": str(script), "params": list(params), "out_dir": str(out_dir)}
    res = call_python_module("core.cad", args, timeout=timeout, stage="CAD")
    return res["path"]


# =============================================================================
# Alt surec tarafi
# =============================================================================
class _Fail(Exception):
    def __init__(self, code: str, reason: str, hint: str = ""):
        super().__init__(reason)
        self.code, self.reason, self.hint = code, reason, hint


def _parse_dir(d: str) -> tuple:
    d = d.strip().lower()
    if d not in DIRS:
        raise _Fail("BAD_DIRECTION", f"Gecersiz yon: '{d}'", "Gecerli yonler: +x, -x, +y, -y, +z, -z")
    return DIRS[d]


# ---------------------------------------------------------------------------- yukleme
def _load_step_solid(path: Path):
    """STEP -> tek kapali Solid (coklu katilar birlestirilir)."""
    from build123d import Solid, import_step

    shape = import_step(str(path))
    solids = shape.solids() if hasattr(shape, "solids") else [shape]
    if len(solids) == 0:
        raise _Fail("NOT_SOLID", "STEP dosyasinda kapali kati (Solid) bulunamadi.",
                    "CAD'de govdeyi kapali kati olarak disa aktarin (yuzey/shell degil).")
    solid = solids[0]
    if len(solids) > 1:
        fused = solids[0]
        for s in solids[1:]:
            fused = fused.fuse(s)
        fsol = fused.solids()
        if len(fsol) != 1:
            raise _Fail("MULTI_SOLID", f"STEP {len(solids)} ayri kati iceriyor ve birlestirilemedi.",
                        "Tek akiskan hacmi / tek cisim olacak sekilde CAD'de birlestirin (Boolean union).")
        solid = fsol[0]
    if not isinstance(solid, Solid):
        solid = Solid(solid.wrapped)
    if solid.volume <= 0:
        raise _Fail("NOT_SOLID", "Kati hacmi sifir/negatif.", "STEP dosyasini kapali kati olarak yeniden disa aktarin.")
    return solid


def _extract_fluid(solid, mode: str):
    """Cidarli (ici bos) parcadan ic akiskan hacmini cikarir.

    Yontem: deligi olan (ic teli bulunan) her duzlemsel uc yuzey, dis siniri boyunca disari dogru ince bir
    tapa ile kapatilir. Tapali parca icinde kapali bir bosluk kalir; buyuk kutu - tapali parca isleminden
    kutu sinirina degmeyen en buyuk parca akiskan hacmidir. Agiz yuzeyleri orijinal uc duzlemlerinde kalir.
    Donus: (solid, bilgi | None). mode=auto iken uygun agiz/bosluk yoksa parcaya dokunulmaz.
    """
    from build123d import Face, GeomType, Plane, Solid

    if mode == "off":
        return solid, None
    bb = solid.bounding_box()
    diag = float(bb.diagonal)
    plugs = []
    for f in solid.faces():
        if f.geom_type != GeomType.PLANE or not f.inner_wires():
            continue
        n = f.normal_at(f.center())
        plugs.append(Solid.extrude(Face(f.outer_wire()), n * (0.02 * diag)))
    if not plugs:
        if mode == "on":
            raise _Fail("NO_OPENING", "--extract-fluid on: delikli duzlemsel uc yuzey (boru agzi) bulunamadi.",
                        "Parca zaten akiskan hacmiyse --extract-fluid off kullanin; agizlar duz kesilmis olmali.")
        return solid, None
    try:
        capped = solid.fuse(*plugs).clean()
        m = 0.1 * diag
        lo = (bb.min.X - m, bb.min.Y - m, bb.min.Z - m)
        box = Solid.make_box(bb.size.X + 2 * m, bb.size.Y + 2 * m, bb.size.Z + 2 * m, Plane(lo))
        pieces = (box - capped).solids()
    except Exception as e:  # noqa: BLE001 - OCC Boolean hatasi -> anlasilir hata
        if mode == "on":
            raise _Fail("EXTRACT_FAIL", f"Akiskan hacmi Boolean islemi basarisiz: {type(e).__name__}",
                        "CAD'de akiskan hacmini (cavity/fluid volume) kendiniz cikarip yukleyin.") from e
        return solid, None
    tol = 0.02 * diag
    cav = [p for p in pieces
           if p.volume > 0 and all(getattr(p.bounding_box().min, ax) > getattr(bb.min, ax) - tol and
                                   getattr(p.bounding_box().max, ax) < getattr(bb.max, ax) + tol for ax in "XYZ")]
    if not cav:
        if mode == "on":
            raise _Fail("NO_CAVITY", "Agizlar kapatildi ama kapali ic bosluk olusmadi.",
                        "Tum agizlar duzlemsel ve delikli olmali; parcada baska acik delik olabilir.")
        return solid, None
    cav.sort(key=lambda p: p.volume, reverse=True)
    fluid = cav[0]
    if not isinstance(fluid, Solid):
        fluid = Solid(fluid.wrapped)
    info = {"openings": len(plugs), "cavities": len(cav), "part_volume": float(solid.volume),
            "fluid_volume": float(fluid.volume)}
    return fluid, info


def _triangulate(solid):
    """Katiyi tek seferde (ortak kenar dugumlerini koruyarak) uclgenler.

    BRepMesh_IncrementalMesh tum katiya uygulandiginda her kenar bir kez ayriklastirilir;
    komsu yuzeyler ayni kenar dugumlerini paylasir -> T-junction sizintisi olmaz.
    Donus: (vertices[N,3], faces[M,3], face_id[M], face_info list)
    """
    import numpy as np
    from build123d import GeomType
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location

    bb = solid.bounding_box()
    diag = float(np.linalg.norm([bb.size.X, bb.size.Y, bb.size.Z]))
    BRepMesh_IncrementalMesh(solid.wrapped, max(diag * 1e-3, 1e-9), False, 0.25, True)

    verts, faces, fid, info = [], [], [], []
    offset = 0
    for i, face in enumerate(solid.faces()):
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face.wrapped, loc)
        if tri is None:
            raise _Fail("MESH_FAIL", f"Yuzey {i} uclgenlenemedi.", "CAD'de cok kucuk/bozuk yuzeyleri onarin.")
        trsf = loc.Transformation()
        n_nodes = tri.NbNodes()
        for k in range(1, n_nodes + 1):
            p = tri.Node(k).Transformed(trsf)
            verts.append((p.X(), p.Y(), p.Z()))
        rev = face.wrapped.Orientation() == TopAbs_REVERSED
        for k in range(1, tri.NbTriangles() + 1):
            a, b, c = tri.Triangle(k).Get()
            if rev:
                b, c = c, b
            faces.append((offset + a - 1, offset + b - 1, offset + c - 1))
            fid.append(i)
        offset += n_nodes
        info.append({"planar": face.geom_type == GeomType.PLANE})
    return np.array(verts, float), np.array(faces, np.int64), np.array(fid, np.int64), info


PREVIEW_MAX_TRI = 250_000


def _write_preview(path: str, V, F, labels, names: list[str], meta: dict, ghost=None) -> None:
    """UI 3B onizlemesi icin kompakt veri: dugumler [mm], uclgenler, yama indeksi, (ops.) parca kabugu."""
    import numpy as np
    F = np.asarray(F)
    lab = np.array([names.index(x) for x in labels], np.int16)
    if len(F) > PREVIEW_MAX_TRI:
        keep = np.random.default_rng(0).choice(len(F), PREVIEW_MAX_TRI, replace=False)
        F, lab = F[keep], lab[keep]
    extra = {}
    if ghost is not None:
        gv, gf = ghost
        extra = {"ghost_v": (np.asarray(gv) * 1000).astype(np.float32), "ghost_f": np.asarray(gf, np.int32)}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, v=(np.asarray(V) * 1000).astype(np.float32), f=F.astype(np.int32), lab=lab,
                        names=np.array(names), meta=json.dumps(meta), **extra)


def _load_stl_dir(folder: Path):
    """Hazir inlet.stl / outlet*.stl / wall.stl (veya body.stl) dosyalarini etiketli tek ag yapar."""
    import numpy as np
    import trimesh

    files = sorted(folder.glob("*.stl")) + sorted(folder.glob("*.STL"))
    if not files:
        raise _Fail("NO_INPUT", f"Klasorde STL yok: {folder}", "inlet.stl, outlet.stl, wall.stl koyun veya .step verin.")
    verts, faces, labels = [], [], []
    off = 0
    for f in files:
        m = trimesh.load(str(f), force="mesh")
        name = f.stem.lower()
        verts.append(np.asarray(m.vertices, float))
        faces.append(np.asarray(m.faces, np.int64) + off)
        labels += [name] * len(m.faces)
        off += len(m.vertices)
    return np.vstack(verts), np.vstack(faces), np.array(labels, dtype=object)


# ---------------------------------------------------------------------------- yardimcilar
def _boundary_length(tris: "np.ndarray", vertices: "np.ndarray") -> float:
    import numpy as np
    edges = np.sort(np.vstack([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
    uniq, counts = np.unique(edges, axis=0, return_counts=True)
    b = uniq[counts == 1]
    if len(b) == 0:
        return 0.0
    return float(np.linalg.norm(vertices[b[:, 0]] - vertices[b[:, 1]], axis=1).sum())


def _connected_groups(face_ids: list[int], face_vsets: dict[int, set]) -> list[list[int]]:
    """Ortak dugum paylasan yuzeyleri ayni agiz (port) grubunda toplar (union-find)."""
    parent = {f: f for f in face_ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(face_ids):
        for b in face_ids[i + 1:]:
            if len(face_vsets[a] & face_vsets[b]) >= 2:
                parent[find(a)] = find(b)
    groups: dict[int, list[int]] = {}
    for f in face_ids:
        groups.setdefault(find(f), []).append(f)
    return list(groups.values())


def _projected_area(mesh, direction) -> float:
    """Akis eksenine dik on izdusum alani (shapely birlesimi; olmazsa raster yedegi)."""
    import numpy as np
    try:
        from trimesh.path.polygons import projected
        poly = projected(mesh, normal=direction, ignore_sign=True)
        if poly is not None and poly.area > 0:
            return float(poly.area)
    except Exception:  # noqa: BLE001 - yedek yonteme gec
        pass
    d = np.asarray(direction, float)
    d /= np.linalg.norm(d)
    u = np.cross(d, [0, 0, 1] if abs(d[2]) < 0.9 else [1, 0, 0])
    u /= np.linalg.norm(u)
    v = np.cross(d, u)
    pts = mesh.vertices
    pu, pv = pts @ u, pts @ v
    n = 400
    gu = np.linspace(pu.min(), pu.max(), n)
    gv = np.linspace(pv.min(), pv.max(), n)
    du, dv = gu[1] - gu[0], gv[1] - gv[0]
    origins = (gu[:, None, None] * u + gv[None, :, None] * v).reshape(-1, 3) - d * (abs(pts @ d).max() * 2 + 1)
    hits = mesh.ray.intersects_any(origins, np.tile(d, (len(origins), 1)))
    return float(hits.sum() * du * dv)


def _write_ascii_stl(path: Path, vertices, faces, labels, order: list[str]) -> None:
    import numpy as np
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        for name in order:
            sel = faces[labels == name]
            fh.write(f"solid {name}\n")
            tri = vertices[sel]
            nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            ln = np.linalg.norm(nrm, axis=1)
            ln[ln == 0] = 1.0
            nrm = nrm / ln[:, None]
            for t, nv in zip(tri, nrm):
                fh.write(f"  facet normal {nv[0]:.6e} {nv[1]:.6e} {nv[2]:.6e}\n    outer loop\n")
                for p in t:
                    fh.write(f"      vertex {p[0]:.9e} {p[1]:.9e} {p[2]:.9e}\n")
                fh.write("    endloop\n  endfacet\n")
            fh.write(f"endsolid {name}\n")


def _unit_check(longest_m: float, scale: float, force: bool) -> None:
    if force or UNIT_MIN_M <= longest_m <= UNIT_MAX_M:
        return
    raw = longest_m / scale
    sug = []
    for s, unit in ((0.001, "mm"), (1.0, "m"), (0.0254, "inc")):
        size = raw * s
        if UNIT_MIN_M <= size <= UNIT_MAX_M and abs(s - scale) > 1e-12:
            sug.append(f"--scale {s:g} ({unit} -> en uzun kenar {size:.4g} m)")
    hint = ("Dosya birimi yanlis olabilir. Oneri: " + " veya ".join(sug)) if sug else \
        "Olcek mantiksiz; dosya birimini kontrol edin."
    hint += " Bilincli mikro/makro analiz icin --force-scale."
    raise _Fail("UNIT_SANITY_CHECK",
                f"Olcekleme sonrasi en uzun kenar {longest_m:.4g} m (izinli: {UNIT_MIN_M}-{UNIT_MAX_M} m, --scale {scale:g}).",
                hint)


# ---------------------------------------------------------------------------- hazirla
def _prepare(a: dict) -> dict:
    import numpy as np
    import trimesh

    src = Path(a["source"])
    out = Path(a["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    flow = a["flow"]
    scale = float(a["scale"])
    warnings: list[str] = []
    if not src.exists():
        raise _Fail("NO_INPUT", f"Girdi bulunamadi: {src}", "Yolu kontrol edin (Docker icinde /workspace'e gore).")

    solid = None
    xmode = (a.get("extract_fluid") or "auto").lower()
    xinfo, ghost = None, None
    if xmode not in ("auto", "on", "off"):
        raise _Fail("BAD_OPTION", f"Gecersiz --extract-fluid: {xmode}", "auto, on veya off verin.")
    if xmode == "on" and (flow != "internal" or src.suffix.lower() not in (".step", ".stp")):
        raise _Fail("BAD_OPTION", "--extract-fluid on yalnizca ic akis (--flow internal) ve STEP girdisiyle calisir.",
                    "STL/klasor girdisinde akiskan hacmini CAD'de cikarip yukleyin.")
    if src.is_dir():
        v, f, labels = _load_stl_dir(src)
        v = v * scale
        mode = "stl_dir"
        fid = None
    elif src.suffix.lower() in (".step", ".stp"):
        solid = _load_step_solid(src)
        if flow == "internal":
            part = solid
            solid, xinfo = _extract_fluid(solid, xmode)
            if xinfo:
                xinfo["part_volume"] *= scale ** 3
                xinfo["fluid_volume"] *= scale ** 3
                if a.get("preview_file"):
                    gv, gf, _, _ = _triangulate(part)
                    ghost = (gv * scale, gf)
        v, f, fid, finfo = _triangulate(solid)
        v = v * scale
        labels = None
        mode = "step"
    elif src.suffix.lower() == ".stl":
        m = trimesh.load(str(src), force="mesh")
        v = np.asarray(m.vertices, float) * scale
        f = np.asarray(m.faces, np.int64)
        labels = np.array(["body" if flow == "external" else "wall"] * len(f), dtype=object)
        mode = "stl"
        fid = None
        if flow == "internal":
            raise _Fail("NEED_PORTS", "Tek STL ile ic akista giris/cikis ayrilamaz.",
                        "STEP verin ya da klasore inlet.stl, outlet.stl, wall.stl koyun.")
    else:
        raise _Fail("BAD_INPUT", f"Desteklenmeyen dosya: {src.suffix}", ".step/.stp, .stl veya STL klasoru verin.")

    # Sizdirmazlik: dugumleri birlestir (yuz sirasi korunur), dejenere uclgenleri at.
    mesh = trimesh.Trimesh(vertices=v, faces=f, process=False)
    mesh.merge_vertices(digits_vertex=9)
    keep = mesh.nondegenerate_faces(height=1e-14)
    mesh.update_faces(keep)
    mesh.remove_unreferenced_vertices()
    if fid is not None:
        fid = fid[keep]
    if labels is not None:
        labels = labels[keep]

    ext = mesh.bounds[1] - mesh.bounds[0]
    longest = float(ext.max())
    _unit_check(longest, scale, bool(a.get("force_scale")))
    if not mesh.is_watertight:
        raise _Fail("NOT_WATERTIGHT", "Yuzey kapali degil (watertight degil); snappyHexMesh sizinti yapar.",
                    "CAD'de bosluk/acik kenar birakmayin; STL klasoru kullaniyorsaniz parcalarin ortak kenarlari ayni olmali.")
    if mesh.volume < 0:
        mesh.invert()
    vol = float(mesh.volume)
    if vol <= 0:
        raise _Fail("NOT_SOLID", "Kapali hacim sifir.", "Kati modeli kontrol edin.")

    def inside(pts):
        pts = np.atleast_2d(np.asarray(pts, float))
        if solid is not None:
            from build123d import Vector
            return np.array([solid.is_inside(Vector(*(p / scale))) for p in pts])
        return mesh.contains(pts)

    V = mesh.vertices
    F = mesh.faces
    tri_area = mesh.area_faces
    tri_norm = mesh.face_normals
    tri_cent = mesh.triangles_center
    diag = float(np.linalg.norm(ext))
    meta: dict = {"flow": flow, "mode": mode, "scale": scale, "volume_m3": vol,
                  "surface_area_m2": float(mesh.area), "bbox_min": mesh.bounds[0].tolist(),
                  "bbox_max": mesh.bounds[1].tolist(), "longest_edge_m": longest,
                  "n_triangles": int(len(F)), "surface_file": "domain.stl", "surface_name": "domain",
                  "fluid_extracted": xinfo}
    if xinfo:
        meta["notes"] = [f"FLUID_EXTRACTED: cidarli parca algilandi; {xinfo['openings']} agiz kapatildi, akiskan hacmi "
                        f"{xinfo['fluid_volume'] * 1e6:.4g} cm3 cikarildi (parca {xinfo['part_volume'] * 1e6:.4g} cm3). "
                        "Istemiyorsaniz --extract-fluid off."]

    # ---------------------------------------------------------------- dis akis
    if flow == "external":
        labels = np.array(["body"] * len(F), dtype=object)
        d = np.array(_parse_dir(a.get("flow_dir") or "+x"), float)
        lref = float((V @ d).max() - (V @ d).min())
        aref = _projected_area(mesh, d)
        if aref <= 0 or lref <= 0:
            raise _Fail("AREF_ZERO", "Izdusum alani (Aref) veya boy (Lref) sifir.", "Cisim geometrisini kontrol edin.")
        L = longest
        center = (mesh.bounds[0] + mesh.bounds[1]) / 2
        upstream = center - d * (float((V @ d).max() - (V @ d).min()) / 2 + 1.5 * L)
        loc = upstream + np.array(JITTER)
        if inside(loc)[0]:
            raise _Fail("LOCATION_FAIL", "Tunel noktasi cisim icine dustu.", "Cisim geometrisini kontrol edin.")
        meta.update({"patches": ["body"], "ports": {}, "flow_dir": d.tolist(), "aref_m2": aref,
                     "lref_m": lref, "location_in_mesh": loc.tolist(), "dh_m": lref,
                     "char_min_m": float(sorted(ext)[0]), "body_center": center.tolist()})
        _write_ascii_stl(out / "domain.stl", V, F, labels, ["body"])
        meta["warnings"] = warnings
        if a.get("preview_file"):
            _write_preview(a["preview_file"], V, F, labels, ["body"], meta)
        return meta

    # ---------------------------------------------------------------- ic akis: port secimi
    if mode == "stl_dir":
        names = sorted(set(labels))
        if not any(n.startswith("inlet") for n in names) or not any(n.startswith("outlet") for n in names):
            raise _Fail("NEED_PORTS", f"Klasorde inlet*/outlet* STL yok (bulunan: {', '.join(names)}).",
                        "Dosya adlari inlet.stl, outlet.stl (veya outlet_1.stl...), wall.stl olmali.")
        labels = np.array([n if (n.startswith("inlet") or n.startswith("outlet")) else "wall" for n in labels],
                          dtype=object)
    else:
        n_faces = int(fid.max()) + 1
        face_vsets = {i: set(F[fid == i].ravel().tolist()) for i in range(n_faces)}
        face_area = np.bincount(fid, weights=tri_area, minlength=n_faces)
        face_normal = np.zeros((n_faces, 3))
        np.add.at(face_normal, fid, tri_norm * tri_area[:, None])
        fn = np.linalg.norm(face_normal, axis=1)
        fn[fn == 0] = 1
        face_normal /= fn[:, None]
        face_center = np.zeros((n_faces, 3))
        np.add.at(face_center, fid, tri_cent * tri_area[:, None])
        face_center /= np.maximum(face_area, 1e-300)[:, None]
        tol = max(diag * 1e-4, 1e-9)

        def extreme_faces(dvec):
            dvec = np.asarray(dvec, float)
            top = float((V @ dvec).max())
            sel = [i for i in range(n_faces)
                   if finfo[i]["planar"] and abs(face_normal[i] @ dvec) > 0.999
                   and abs(face_center[i] @ dvec - top) < tol]
            return _connected_groups(sel, face_vsets) if sel else []

        def available():
            return [k for k, dv in DIRS.items() if extreme_faces(dv)]

        def port_hint():
            av = available()
            if not av:
                return ("Hic duzlemsel uc yuzey yok: model bir kati cisimse --flow external kullanin; "
                        "ic akista agizlari duz kesin.")
            return f"Duzlemsel uc yuzeyi olan yonler: {', '.join(av)}. --inlet-dir/--outlet-dir verin."

        in_dir, out_dirs = a.get("inlet_dir"), a.get("outlet_dirs")
        if not in_dir and not out_dirs:
            ax = int(np.argmax(ext))
            in_dir, out_dirs = "-" + "xyz"[ax], "+" + "xyz"[ax]
            meta["auto_ports"] = f"{in_dir} -> {out_dirs}"
        elif not in_dir or not out_dirs:
            ax = int(np.argmax(ext))
            in_dir = in_dir or "-" + "xyz"[ax]
            out_dirs = out_dirs or "+" + "xyz"[ax]
        labels = np.array(["wall"] * len(F), dtype=object)
        in_groups = extreme_faces(_parse_dir(in_dir))
        if not in_groups:
            raise _Fail("PORT_NOT_FOUND", f"'{in_dir}' yonunde duzlemsel giris yuzeyi yok.", port_hint())
        for k, g in enumerate(in_groups):
            nm = "inlet" if len(in_groups) == 1 else f"inlet_{k + 1}"
            labels[np.isin(fid, g)] = nm
        out_groups = []
        for dname in [s for s in out_dirs.split(",") if s.strip()]:
            gs = extreme_faces(_parse_dir(dname))
            if not gs:
                raise _Fail("PORT_NOT_FOUND", f"'{dname.strip()}' yonunde duzlemsel cikis yuzeyi yok.", port_hint())
            out_groups += gs
        for k, g in enumerate(out_groups):
            mask = np.isin(fid, g)
            if np.any(labels[mask] != "wall"):
                raise _Fail("PORT_CONFLICT", "Giris ve cikis ayni yuzeyi gosteriyor.", "Farkli --inlet-dir / --outlet-dir verin.")
            labels[mask] = "outlet" if len(out_groups) == 1 else f"outlet_{k + 1}"
        meta["inlet_dir_used"], meta["outlet_dirs_used"] = in_dir, out_dirs

    # ---------------------------------------------------------------- port olculeri + giris yonu dogrulama
    names = sorted(set(labels), key=lambda n: (0 if n.startswith("inlet") else 1 if n.startswith("outlet") else 2, n))
    ports = {}
    for nm in names:
        if nm == "wall":
            continue
        sel = labels == nm
        area = float(tri_area[sel].sum())
        if area <= 0:
            raise _Fail("ZERO_AREA", f"'{nm}' yuzey alani sifir.", "CAD'de agiz yuzeylerini kontrol edin.")
        nvec = (tri_norm[sel] * tri_area[sel, None]).sum(0)
        nvec = nvec / np.linalg.norm(nvec)
        cen = (tri_cent[sel] * tri_area[sel, None]).sum(0) / area
        per = _boundary_length(F[sel], V)
        dh = 4 * area / per if per > 0 else 2 * np.sqrt(area / np.pi)
        ports[nm] = {"area_m2": area, "center": cen.tolist(), "normal_out": nvec.tolist(), "dh_m": float(dh)}

    inlet_names = [n for n in ports if n.startswith("inlet")]
    p0 = ports[inlet_names[0]]
    c0, n0, dh0 = np.array(p0["center"]), np.array(p0["normal_out"]), p0["dh_m"]
    step = max(0.05 * dh0, 1e-7)
    if inside(c0 - n0 * step)[0]:
        inward = -n0
    elif inside(c0 + n0 * step)[0]:
        inward = n0
        warnings.append("Giris yuzey normali ters cikti; hiz vektoru ic test ile duzeltildi.")
    else:
        raise _Fail("INLET_DIR_FAIL", "Giris merkezinden iceri adim akiskan hacminde degil.",
                    "STEP akiskan hacmi olmali. Cidarli (ici bos) parca ise --extract-fluid on deneyin "
                    "veya CAD'de ic hacmi (cavity) cikarip yukleyin.")

    # ---------------------------------------------------------------- locationInMesh
    dh_min = min(p["dh_m"] for p in ports.values())
    center = (mesh.bounds[0] + mesh.bounds[1]) / 2
    cands = [center, c0 + inward * 0.25 * dh0, c0 + inward * 0.5 * dh0]
    loc = None
    for c in cands:
        cj = c + np.array(JITTER)
        if inside(cj)[0]:
            loc = cj
            break
    if loc is None:
        g = [np.linspace(mesh.bounds[0][i], mesh.bounds[1][i], 11)[1:-1] for i in range(3)]
        grid = np.array(np.meshgrid(*g, indexing="ij")).reshape(3, -1).T + np.array(JITTER)
        ins = mesh.contains(grid)
        if ins.any():
            pts = grid[ins]
            _, dist, _ = trimesh.proximity.closest_point(mesh, pts)
            loc = pts[int(np.argmax(dist))]
    if loc is None:
        raise _Fail("LOCATION_FAIL", "Akiskan hacmi icinde guvenli locationInMesh noktasi bulunamadi.",
                    "Hacim cok ince olabilir; CAD'i ve --scale degerini kontrol edin.")

    if len(F) and (labels == "wall").sum() == 0:
        warnings.append("Duvar yuzeyi bulunamadi; tum yuzeyler giris/cikis.")
    meta.update({"patches": names, "ports": ports, "inlet_inward": inward.tolist(),
                 "dh_m": float(dh0), "dh_min_m": float(dh_min), "location_in_mesh": loc.tolist()})
    _write_ascii_stl(out / "domain.stl", V, F, labels, names)
    meta["warnings"] = warnings
    if a.get("preview_file"):
        _write_preview(a["preview_file"], V, F, labels, names, meta, ghost)
    return meta


def _build(a: dict) -> dict:
    import importlib.util
    script = Path(a["script"]).resolve()
    if not script.exists():
        raise _Fail("NO_SCRIPT", f"Betik bulunamadi: {script}", "--script yolunu kontrol edin.")
    out_dir = Path(a["out_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ["CFD_GEOM_OUT"] = str(out_dir)
    sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location("cfd_user_geometry", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "build_geometry"):
        raise _Fail("NO_FUNCTION", "Betikte build_geometry(*params) fonksiyonu yok.",
                    "docs/01_CAD_BUILDER.md sablonunu kullanin.")
    path = mod.build_geometry(*a["params"])
    if not path or not Path(path).exists():
        raise _Fail("NO_OUTPUT", f"build_geometry gecerli bir dosya yolu dondurmedi: {path}",
                    "Fonksiyon export_step(...) ile yazdigi .step yolunu (str) dondurmeli.")
    return {"path": str(Path(path).resolve())}


def _main() -> int:
    a = json.loads(sys.argv[1])
    try:
        res = _prepare(a) if a["cmd"] == "prepare" else _build(a)
        emit_json(res)
        return 0
    except _Fail as e:
        emit_error(e.code, e.reason, e.hint)
        return 2
    except Exception as e:  # noqa: BLE001 - alt surec asla sessiz cokmez
        tb = traceback.format_exc().strip().splitlines()
        emit_error("CAD_EXCEPTION", f"{type(e).__name__}: {e}",
                   "Geometri betigini/STEP dosyasini kontrol edin; ayrinti LAST_LINES'ta.", tb[-3:])
        return 2


if __name__ == "__main__":
    sys.exit(_main())
