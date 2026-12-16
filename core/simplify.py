"""Geometri sadeleştirme (yalnızca alt süreçte, core.cad içinden çağrılır).

CFD ağı için anlamsız küçük ayrıntıları kaldırır; böylece snappyHexMesh daha az hücreyle, daha
kararlı çalışır:
  * Diş (vida/somun) yüzeyleri  : helisel serbest-biçim yüzey kümeleri algılanır; dış dişte silindir
                                  (diş dibi + diş tepesi -> anma çapı), iç dişte boru ile doldurulur.
  * Küçük radyus / pah            : BRepAlgoAPI_Defeaturing ile kaldırılır, komşu yüzeyler uzatılır.
  * Küçük delikler (yalnızca full): çapı eşikten küçük silindirik delikler kapatılır.
Her işlem ayrı denenir; başarısız olan (geçersiz katı, çoklu parça, aşırı hacim değişimi) geri alınır.
"""
from __future__ import annotations

import math
import time

import numpy as np

FREEFORM = {"BSPLINE", "BEZIER", "OTHER", "OFFSET", "REVOLUTION", "EXTRUSION"}
MODES = ("off", "auto", "full")
OP_TIMEOUT = 12.0  # tek defeaturing işlemi için sert sınır [sn]


def _gt(f) -> str:
    return str(f.geom_type).split(".")[-1].upper()


def _adjacency(solid):
    """Yüzey listesi + ortak kenar komşuluğu (kenar özdeşliği OCC hash ile)."""
    faces = solid.faces()
    owners: dict[int, list[int]] = {}
    for i, f in enumerate(faces):
        for e in f.edges():
            owners.setdefault(hash(e), []).append(i)
    nbr: dict[int, set] = {i: set() for i in range(len(faces))}
    for ids in owners.values():
        for x in ids:
            nbr[x].update(j for j in ids if j != x)
    return faces, nbr


def _clusters(ids: list[int], nbr: dict[int, set]) -> list[list[int]]:
    left, out = set(ids), []
    while left:
        stack = [left.pop()]
        comp = []
        while stack:
            i = stack.pop()
            comp.append(i)
            for j in nbr[i]:
                if j in left:
                    left.discard(j)
                    stack.append(j)
        out.append(sorted(comp))
    return out


def _sample(faces, ids, tol):
    """Kümedeki yüzeylerden üçgen merkezi, normal, alan ve düğüm noktaları."""
    P, N, W, V = [], [], [], []
    for i in ids:
        try:
            vs, tris = faces[i].tessellate(tol, 0.3)
        except Exception:  # noqa: BLE001 - üçgenlenemeyen yüzey atlanır
            continue
        if not tris:
            continue
        v = np.array([[p.X, p.Y, p.Z] for p in vs], float)
        t = np.array(tris, int)
        a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
        cr = np.cross(b - a, c - a)
        ar = np.linalg.norm(cr, axis=1)
        ok = ar > 0
        P.append((a + b + c)[ok] / 3)
        N.append(cr[ok] / ar[ok, None])
        W.append(ar[ok] / 2)
        V.append(v)
    if not P:
        return None
    return np.vstack(P), np.vstack(N), np.concatenate(W), np.vstack(V)


def _surface_axes(faces):
    """Silindir/koni eksenleri: [(doğrultu, eksen noktası, yarıçap | None)] (diş ekseni adayları)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder

    out = []
    for f in faces:
        try:
            s = BRepAdaptor_Surface(f.wrapped)
            t = s.GetType()
            if t == GeomAbs_Cylinder:
                c = s.Cylinder()
                ax, r = c.Axis(), c.Radius()
            elif t == GeomAbs_Cone:
                ax, r = s.Cone().Axis(), None
            else:
                continue
            d, p = ax.Direction(), ax.Location()
            out.append((np.array([d.X(), d.Y(), d.Z()], float), np.array([p.X(), p.Y(), p.Z()], float), r))
        except Exception:  # noqa: BLE001
            continue
    return out


def _basis(a):
    a = a / np.linalg.norm(a)
    t = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(a, t)
    u /= np.linalg.norm(u)
    return a, u, np.cross(a, u)


def _fit_axis(P, W, dirs):
    """Her aday eksen için çember uydurur; dar halka + tam 360° kapsama en iyi skoru alır."""
    best = None
    for d in dirs:
        a, u, v = _basis(np.asarray(d, float))
        x, y = P @ u, P @ v
        A = np.c_[x, y, np.ones_like(x)]
        try:
            sol, *_ = np.linalg.lstsq(A * np.sqrt(W)[:, None], -(x * x + y * y) * np.sqrt(W), rcond=None)
        except np.linalg.LinAlgError:
            continue
        cx, cy = -sol[0] / 2, -sol[1] / 2
        rr = math.sqrt(max(cx * cx + cy * cy - sol[2], 0.0))
        if rr <= 0:
            continue
        r = np.hypot(x - cx, y - cy)
        ang = np.arctan2(y - cy, x - cx)
        cover = len(np.unique(np.floor((ang + np.pi) / (2 * np.pi) * 36).astype(int)))
        lo, hi = np.percentile(r, 1), np.percentile(r, 99)
        score = (hi - lo) / max(rr, 1e-12)
        if cover >= 34 and (best is None or score < best["score"]):
            center = cx * u + cy * v
            best = {"axis": a, "center": center, "r_min": float(lo), "r_max": float(hi), "score": float(score)}
    return best


def _cyl(r, z0, h, center, a):
    from build123d import Plane, Solid
    org = center + a * z0
    return Solid.make_cylinder(r, h, Plane(origin=tuple(org), z_dir=tuple(a)))


def _bbox_box(solid):
    from build123d import Plane, Solid
    bb = solid.bounding_box()
    return Solid.make_box(bb.size.X, bb.size.Y, bb.size.Z, Plane((bb.min.X, bb.min.Y, bb.min.Z)))


def _single(shape):
    from build123d import Solid
    sols = shape.solids() if hasattr(shape, "solids") else [shape]
    if len(sols) != 1:
        return None
    s = sols[0] if isinstance(sols[0], Solid) else Solid(sols[0].wrapped)
    return s if s.is_valid and s.volume > 0 else None


def _fill_threads(solid, mode, diag, tol, deadline, log):
    """Helisel diş yüzeylerini bulur ve doldurur. Döner: (katı, dolgu sayısı)."""
    from build123d import Vector

    faces, nbr = _adjacency(solid)
    free = [i for i, f in enumerate(faces) if _gt(f) in FREEFORM]
    if not free:
        return solid, 0
    axes = _surface_axes(faces)
    fills, n = [], 0
    for comp in _clusters(free, nbr):
        if time.time() > deadline:
            log.append("Süre bütçesi doldu; kalan diş kümeleri atlandı.")
            break
        smp = _sample(faces, comp, tol)
        if smp is None or len(smp[0]) < 30:
            continue
        P, N, W, V = smp
        c0 = (P * W[:, None]).sum(0) / W.sum()
        ev = np.linalg.eigh(np.cov((P - c0).T, aweights=W))[1]
        dirs = [np.eye(3)[k] for k in range(3)] + [ev[:, k] for k in range(3)] + [x[0] for x in axes]
        uniq = []
        for d in dirs:
            d = d / np.linalg.norm(d)
            if all(abs(d @ e) < 0.9999 for e in uniq):
                uniq.append(d)
        fit = _fit_axis(P - c0, W, uniq)
        if fit is None or fit["score"] > 0.4:
            continue
        a = fit["axis"]
        center = c0 + fit["center"]
        nz = N @ a
        wt = W / W.sum()
        z = (V - center) @ a
        _, u, v = _basis(a)
        rv = np.hypot((V - center) @ u, (V - center) @ v)
        fit["r_min"], fit["r_max"] = float(rv.min()), float(rv.max())  # düğümler yüzey üstünde: gerçek dip/tepe
        depth = fit["r_max"] - fit["r_min"]
        zmin, zmax = float(z.min()), float(z.max())
        # dişin iki yanağı: eksenel normal bileşeni her iki işarette de belirgin olmalı
        if wt[nz > 0.25].sum() < 0.1 or wt[nz < -0.25].sum() < 0.1 or (zmax - zmin) < depth:
            continue
        if mode == "auto" and depth > 0.1 * diag:
            continue
        zm = 0.5 * (zmin + zmax)
        rt = max(fit["r_min"] - 0.3 * depth, 0.5 * fit["r_min"])
        hits = sum(bool(solid.is_inside(Vector(*(center + a * zm + rt * (math.cos(t) * u + math.sin(t) * v)))))
                   for t in np.linspace(0, 2 * np.pi, 8, endpoint=False))
        eps = max(0.03 * depth, 1e-6 * diag)
        h = zmax - zmin + 2 * eps
        try:
            if hits >= 5:  # dış diş (cıvata): malzeme eksen tarafında -> anma (diş üstü) silindiri
                fill = _cyl(fit["r_max"] + eps, zmin - eps, h, center, a)
                kind = "dış"
            elif hits <= 3:  # iç diş (somun/boru): eksen tarafı boş -> diş dibi borusu
                # yarıçap tam diş tepesine eşitlenmez: çakışık yüzeyli Boolean OCC'de kırık şeritler bırakır
                r_in = max(fit["r_min"] - eps, 1e-9)
                fill = _cyl(fit["r_max"] + eps, zmin - eps, h, center, a) - \
                    _cyl(r_in, zmin - 2 * eps, h + 2 * eps, center, a)
                kind = "iç"
            else:
                continue
            fill = fill & _bbox_box(solid)
        except Exception:  # noqa: BLE001
            continue
        r_fill = fit["r_max"] + eps if kind == "dış" else r_in
        fills.append((fill, kind, 2 * fit["r_max"], 2 * fit["r_min"], zmax - zmin, (center, a, r_fill, eps, h)))
    for fill, kind, dmaj, dmin, length, geo in fills:
        try:
            new = _single(solid.fuse(fill).clean())
        except Exception:  # noqa: BLE001
            new = None
        if new is None:
            log.append(f"{kind} diş doldurulamadı (Boolean hatası); olduğu gibi bırakıldı.")
            continue
        solid = _remove_steps(new, *geo, deadline)
        n += 1
        log.append(f"{kind} diş dolduruldu: ⌀{dmaj:.3g}/⌀{dmin:.3g}, boy {length:.3g}")
    return solid, n


def _radial_span(face, center, a):
    pts = []
    for e in face.edges():
        for t in (0.0, 0.25, 0.5, 0.75, 1.0):
            p = e.position_at(t)
            pts.append([p.X, p.Y, p.Z])
    d = np.array(pts) - center
    r = np.linalg.norm(d - np.outer(d @ a, a), axis=1)
    return float(r.min()), float(r.max())


def _remove_steps(solid, center, a, r_fill, eps, h, deadline):
    """Dolgu silindiri ile komşu gerçek silindir arasında kalan ~eps genişlikli basamakları kaldırır.

    Dolgu yarıçapı çakışık Boolean'dan kaçınmak için eps kadar kaydırılır; geride kalan ince halka yüzeyler
    akışkan çıkarmada sahte 'ağız' sayılır ve ağa gereksiz ayrıntı katar. Dolgu silindiri + ince halkalar
    defeaturing ile silinir, komşu yüzeyler uzar (iç dişte delik gerçek çapında devam eder).
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder

    faces, nbr = _adjacency(solid)
    rm = []
    for i, f in enumerate(faces):
        try:
            srf = BRepAdaptor_Surface(f.wrapped)
            if srf.GetType() != GeomAbs_Cylinder:
                continue
            c = srf.Cylinder()
            d = c.Axis().Direction()
            if abs(c.Radius() - r_fill) > 1e-6 * max(r_fill, 1.0) or abs(abs(d.X() * a[0] + d.Y() * a[1] + d.Z() * a[2]) - 1) > 1e-6:
                continue
        except Exception:  # noqa: BLE001
            continue
        rings = []
        for j in nbr[i]:
            if _gt(faces[j]) != "PLANE":
                continue
            lo, hi = _radial_span(faces[j], center, a)
            if hi - lo <= 3 * eps + 1e-9:
                rings.append(j)
        if rings:
            rm.append([i] + rings)
    for grp in rm:
        if time.time() > deadline:
            break
        v0 = solid.volume
        new = _defeature(solid, grp, min(OP_TIMEOUT, deadline - time.time()))
        if new is not None and abs(new.volume - v0) <= 2 * math.pi * (r_fill + eps) * 3 * eps * h * 1.5 + 1e-9:
            return _remove_steps(new, center, a, r_fill, eps, h, deadline)  # indeksler değişti: yeniden tara
    return solid


def _classify(solid, size, mode):
    """Küçük özellik yüzey grupları: {'radyus': [...], 'pah': [...], 'delik': [...]} (yüzey indeksleri)."""
    from build123d import Vector
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Sphere, GeomAbs_Torus

    faces, nbr = _adjacency(solid)
    groups: dict[str, list[list[int]]] = {"radyus": [], "pah": [], "delik": []}
    cyl: dict[int, tuple] = {}
    fil, cham = [], []
    for i, f in enumerate(faces):
        try:
            s = BRepAdaptor_Surface(f.wrapped)
            t = s.GetType()
            if t == GeomAbs_Cylinder:
                c = s.Cylinder()
                u0, u1, _, _ = BRepTools.UVBounds_s(f.wrapped)
                cyl[i] = (c.Radius(), u1 - u0, c.Axis())
                continue
            if t == GeomAbs_Torus:
                if s.Torus().MinorRadius() < size:
                    fil.append(i)
                continue
            if t == GeomAbs_Sphere:
                if s.Sphere().Radius() < size:
                    fil.append(i)
                continue
            gt = _gt(f)
            if gt in ("PLANE", "CONE"):
                edges = f.edges()
                lmax = max((e.length for e in edges), default=0.0)
                if 3 <= len(edges) <= 6 and lmax > 0 and f.area / lmax < 0.75 * size and lmax > 3 * f.area / lmax:
                    cham.append(i)
        except Exception:  # noqa: BLE001
            continue
    # silindirler: aynı eksen + yarıçaptaki komşular birleştirilir (STEP delikleri çoğu kez iki yarım yüz)
    seen = set()
    for i, (r, du, ax) in cyl.items():
        if i in seen:
            continue
        grp, stack = [i], [i]
        seen.add(i)
        while stack:
            k = stack.pop()
            for j in nbr[k]:
                if j in cyl and j not in seen and abs(cyl[j][0] - r) < 1e-6 * max(r, 1) \
                        and cyl[j][2].IsCoaxial(ax, 1e-4, 1e-6 * max(r, 1)):
                    seen.add(j)
                    grp.append(j)
                    stack.append(j)
        span = sum(cyl[j][1] for j in grp)
        if span < 1.9 * math.pi:
            if r < size:
                fil.extend(grp)
            continue
        if mode != "full" or 2 * r >= size:
            continue
        # tam silindir: eksen üzerindeki nokta malzeme dışındaysa delik
        f0 = faces[grp[0]]
        loc = ax.Location()
        dz = ax.Direction()
        cc = f0.center()
        p = np.array([loc.X(), loc.Y(), loc.Z()])
        d = np.array([dz.X(), dz.Y(), dz.Z()])
        q = p + d * ((np.array([cc.X, cc.Y, cc.Z]) - p) @ d)
        if solid.is_inside(Vector(*q)):
            continue
        # kör delik tabanı: tüm komşuları gruptaysa (dip yüzeyi) gruba eklenir
        extra = [j for g in grp for j in nbr[g]
                 if j not in grp and len(nbr[j]) and nbr[j] <= set(grp) | {j}]
        groups["delik"].append(sorted(set(grp + extra)))
    groups["radyus"] = _clusters(sorted(set(fil)), nbr) if fil else []
    groups["pah"] = _clusters(sorted(set(cham) - set(fil)), nbr) if cham else []
    return faces, groups


def _defeature_child(solid, idx, path):  # pragma: no cover - çatallanmış alt süreçte çalışır
    from build123d import export_brep
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing

    faces = solid.faces()
    d = BRepAlgoAPI_Defeaturing()
    d.SetShape(solid.wrapped)
    for i in idx:
        d.AddFaceToRemove(faces[i].wrapped)
    d.SetRunParallel(False)
    d.Build()
    if d.IsDone():
        from build123d import Shape
        export_brep(Shape.cast(d.Shape()), path)


def _defeature(solid, idx, timeout):
    """BRepAlgoAPI_Defeaturing, sert zaman aşımlı çatallanmış alt süreçte (OCC bazen dakikalarca takılır)."""
    import multiprocessing as mp
    import os
    import tempfile

    if timeout < 1:
        return None
    fd, path = tempfile.mkstemp(suffix=".brep")
    os.close(fd)
    os.unlink(path)
    try:
        import warnings
        with warnings.catch_warnings():
            # çocuk süreç takılsa bile sert zaman aşımıyla öldürülür; fork uyarısı gereksiz gürültü
            warnings.simplefilter("ignore", DeprecationWarning)
            p = mp.get_context("fork").Process(target=_defeature_child, args=(solid, list(idx), path), daemon=True)
            p.start()
        p.join(timeout)
        if p.is_alive():
            p.kill()
            p.join(2)
            return None
        if not os.path.exists(path):
            return None
        from build123d import import_brep
        return _single(import_brep(path))
    except Exception:  # noqa: BLE001
        return None
    finally:
        if os.path.exists(path):
            os.unlink(path)


def _remove_small(solid, size, mode, deadline, log):
    counts = {"radyus": 0, "pah": 0, "delik": 0}
    for cat in ("delik", "radyus", "pah"):
        if time.time() > deadline:
            log.append("Süre bütçesi doldu; kalan küçük özellikler atlandı.")
            break
        faces, groups = _classify(solid, size, mode)
        grps = groups[cat]
        if not grps:
            continue
        v0 = solid.volume
        # önce hepsi tek seferde; olmazsa grup grup
        new = _defeature(solid, [i for g in grps for i in g], min(OP_TIMEOUT, deadline - time.time()))
        if new is not None and abs(new.volume - v0) / v0 < 0.03:
            solid = new
            counts[cat] += len(grps)
            continue
        for g in grps:
            if time.time() > deadline:
                break
            faces, groups2 = _classify(solid, size, mode)
            # indeksler değişmiş olabilir: aynı merkezli grubu yeniden bul
            c = np.mean([[p.X, p.Y, p.Z] for p in (faces[i].center() for i in g if i < len(faces))], 0) \
                if all(i < len(faces) for i in g) else None
            cand = None
            for g2 in groups2[cat]:
                c2 = np.mean([[p.X, p.Y, p.Z] for p in (faces[i].center() for i in g2)], 0)
                if c is not None and np.linalg.norm(c2 - c) < size:
                    cand = g2
                    break
            if cand is None:
                continue
            v1 = solid.volume
            new = _defeature(solid, cand, min(OP_TIMEOUT, deadline - time.time()))
            if new is not None and abs(new.volume - v1) / v1 < 0.02:
                solid = new
                counts[cat] += 1
    return solid, counts


def simplify(solid, mode: str = "auto", size: float | None = None, budget: float = 40.0):
    """Döner: (katı, bilgi | None). Bilgi: diş/radyus/pah/delik sayıları, hacim değişimi, eşik."""
    if mode == "off":
        return solid, None
    t0 = time.time()
    deadline = t0 + budget
    bb = solid.bounding_box()
    diag = float(bb.diagonal)
    if size is None or size <= 0:
        size = (0.01 if mode == "auto" else 0.02) * diag
    tol = max(diag * 5e-4, 1e-6)
    v0 = float(solid.volume)
    nf0 = len(solid.faces())
    log: list[str] = []
    out, n_thr = _fill_threads(solid, mode, diag, tol, deadline, log)
    out, counts = _remove_small(out, size, mode, deadline, log)
    total = n_thr + sum(counts.values())
    if total == 0:
        return solid, None
    v1 = float(out.volume)
    info = {"mode": mode, "size": float(size), "threads": n_thr, "fillets": counts["radyus"],
            "chamfers": counts["pah"], "holes": counts["delik"], "faces_before": nf0,
            "faces_after": len(out.faces()), "volume_change_pct": 100.0 * (v1 - v0) / v0,
            "seconds": round(time.time() - t0, 2), "log": log}
    return out, info


def summary_tr(info: dict) -> str:
    """Tek satır Türkçe özet."""
    parts = []
    for k, lbl in (("threads", "diş"), ("fillets", "radyus"), ("chamfers", "pah"), ("holes", "delik")):
        if info.get(k):
            parts.append(f"{info[k]} {lbl}")
    return (f"{', '.join(parts)} sadeleştirildi (eşik {info['size']:.3g}, yüzey {info['faces_before']}→"
            f"{info['faces_after']}, hacim {info['volume_change_pct']:+.2f}%)")
