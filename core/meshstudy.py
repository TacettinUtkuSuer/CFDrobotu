"""Ağ bağımsızlığı çalışması: 3 ağ (kaba/orta/ince), Celik et al. (2008, ASME JFE) GCI yöntemi.

Hücre boyutu tüm ağda aynı oranla ölçeklenir (seviyeler sabit, arka plan hücresi x 1.96 / 1.4 / 1.0), gerçek
oran ise hücre sayısından h = (1/N)^(1/3) ile hesaplanır. Çıktı: gözlenen mertebe p, Richardson
ekstrapolasyonu, ince ağ GCI'si (belirsizlik bandı), yakınsama türü.
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path

SCALES = (1.96, 1.4, 1.0)  # kaba, orta, ince (arka plan hücre boyutu çarpanı)


def gci(f: list[float], n: list[int], fs: float = 1.25, dim: int = 3) -> dict:
    """f, n: [ince, orta, kaba] metrik ve hücre sayıları -> GCI sözlüğü (dim: 3B ağ için 3)."""
    f1, f2, f3 = f
    n1, n2, n3 = n
    r21 = (n1 / n2) ** (1 / dim)
    r32 = (n2 / n3) ** (1 / dim)
    e21, e32 = f2 - f1, f3 - f2
    out = {"f": f, "cells": n, "r21": r21, "r32": r32, "p": None, "f_ext": None, "gci_fine_pct": None,
           "err_extrap_pct": None, "e21_pct": abs(e21 / f1) * 100 if f1 else None}
    if abs(e21) < 1e-14 * max(abs(f1), 1e-30) or abs(e32) < 1e-14 * max(abs(f1), 1e-30):
        out["type"] = "ağdan bağımsız (fark ~0)"
        out["gci_fine_pct"] = 0.0
        return out
    ratio = e21 / e32
    if ratio < 0:
        out["type"] = "salınımlı"
    elif ratio > 1:
        out["type"] = "ıraksayan"
    else:
        out["type"] = "monoton"
    if r21 <= 1.0 or r32 <= 1.0:
        out["type"] += " (hücre sayısı artmadı)"
        return out
    s = 1.0 if e32 / e21 > 0 else -1.0
    p = abs(math.log(abs(e32 / e21))) / math.log(r21)
    for _ in range(100):  # Celik sabit nokta iterasyonu (r21 != r32)
        q = math.log(max((r21 ** p - s) / (r32 ** p - s), 1e-12))
        p_new = abs(math.log(abs(e32 / e21)) + q) / math.log(r21)
        if abs(p_new - p) < 1e-8:
            p = p_new
            break
        p = max(min(p_new, 20.0), 1e-3)
    out["p"] = p
    rp = r21 ** p
    f_ext = (rp * f1 - f2) / (rp - 1)
    out["f_ext"] = f_ext
    ea21 = abs((f1 - f2) / f1) if f1 else 0.0
    out["gci_fine_pct"] = fs * ea21 / (rp - 1) * 100
    out["err_extrap_pct"] = abs((f_ext - f1) / f_ext) * 100 if f_ext else None
    if out["type"] != "monoton":
        # salınımlı / ıraksayan: GCI geçersiz, belirsizlik yarı aralık olarak verilir
        out["gci_fine_pct"] = (max(f) - min(f)) / 2 / abs(f1) * 100 if f1 else None
        out["p"], out["f_ext"] = None, None
    return out


def verdict(g: dict) -> str:
    gp = g.get("gci_fine_pct")
    if gp is None:
        return "Değerlendirilemedi"
    if g["type"].startswith("ağdan"):
        return "Ağdan bağımsız"
    if g["type"] != "monoton":
        return f"{g['type'].capitalize()} yakınsama: belirsizlik ±%{gp:.2g} (yarı aralık); ağı inceltin"
    if gp < 2:
        return f"Ağdan bağımsız sayılır (GCI %{gp:.2g} < %2)"
    if gp < 5:
        return f"Kabul edilebilir (GCI %{gp:.2g}); hassas karşılaştırma için --quality fine"
    return f"Ağa duyarlı (GCI %{gp:.2g} > %5): --quality fine veya ince ağ önerilir"


def write_report(out: Path, base: str, key: str, label: str, runs: list[dict], g: dict | None) -> Path:
    from core.report import CSS, fmt
    rows = "".join(f"<tr><td>{html.escape(r['level'])}</td><td>{r['scale']:g}</td><td>{fmt(r.get('cells'))}</td>"
                   f"<td>{fmt(r.get('value'), 5)}</td><td>{html.escape(r.get('case') or '-')}</td>"
                   f"<td>{r.get('status')}</td></tr>" for r in runs)
    gtab = ""
    if g:
        gtab = (f"<h2>GCI (Celik 2008)</h2><table>"
                f"<tr><th>Yakınsama türü</th><td>{html.escape(g['type'])}</td></tr>"
                f"<tr><th>r21 / r32 (hücre sayısından)</th><td>{g['r21']:.3f} / {g['r32']:.3f}</td></tr>"
                f"<tr><th>Gözlenen mertebe p</th><td>{fmt(g.get('p'), 3)}</td></tr>"
                f"<tr><th>Richardson ekstrapolasyonu</th><td>{fmt(g.get('f_ext'), 5)}</td></tr>"
                f"<tr><th>İnce ağ GCI</th><td>{fmt(g.get('gci_fine_pct'), 3, '%')}</td></tr>"
                f"<tr><th>İnce - orta farkı</th><td>{fmt(g.get('e21_pct'), 3, '%')}</td></tr>"
                f"<tr><th>Karar</th><td><b>{html.escape(verdict(g))}</b></td></tr></table>")
        if g.get("gci_fine_pct") is not None and runs[-1].get("value") is not None:
            v = runs[-1]["value"]
            band = abs(v) * g["gci_fine_pct"] / 100
            gtab += f'<p class="sub">Sonuç: {label} = {fmt(v, 5)} ± {fmt(band, 3)} (ince ağ, %95 güven bandı yaklaşımı)</p>'
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>Ağ bağımsızlığı - {html.escape(base)}</title>
<style>{CSS}</style></head><body><div class="wrap"><h1>Ağ bağımsızlığı: {html.escape(base)}</h1>
<div class="sub">Metrik: {html.escape(label)} ({html.escape(key)}) &middot; 3 ağ, düzgün ölçekleme (seviyeler sabit)</div>
<h2>Koşumlar</h2><table><tr><th>Ağ</th><th>Hücre boyutu çarpanı</th><th>Hücre</th><th>{html.escape(label)}</th>
<th>Vaka</th><th>Durum</th></tr>{rows}</table>{gtab or '<div class="warn">GCI için üç başarılı koşum gerekir.</div>'}
</div></body></html>"""
    out.write_text(doc, encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps({"base": base, "key": key, "runs": runs, "gci": g}, indent=1,
                                                   default=str), encoding="utf-8")
    return out
