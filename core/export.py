"""Rapor dışa aktarımı: PDF (matplotlib PdfPages) ve Excel .xlsx (standart kütüphane zip + OOXML).

Ek paket gerektirmez (openpyxl / reportlab imajda yok; çevrimdışı ağda kurulamaz). xlsx: her sayfa bir tablo,
sayılar sayısal hücre, başlık satırı kalın + dondurulmuş. PDF: özet sayfası (ayarlar, metrikler, güven puanı,
uyarılar, tavsiyeler) + rapordaki grafik/kesit resimleri (summary.json içindeki base64 PNG'ler).
"""
from __future__ import annotations

import base64
import io
import math
import re
import textwrap
import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

# =============================================================================
# xlsx (OOXML, minimal ama Excel / LibreOffice uyumlu)
# =============================================================================
_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
{sheets}
<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
</Types>"""
_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
</Relationships>"""
_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFD9EFEC"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


_NUM = re.compile(r"-?\d+(\.\d*)?([eE][-+]?\d{1,3})?")


def _col(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref: str, v, style: int = 0) -> str:
    st = f' s="{style}"' if style else ""
    if isinstance(v, bool):
        return f'<c r="{ref}" t="b"{st}><v>{int(v)}</v></c>'
    if isinstance(v, (int, float)) and math.isfinite(v):
        return f'<c r="{ref}"{st}><v>{v!r}</v></c>'
    if v is None or v == "":
        return ""
    if isinstance(v, str) and len(v) != 16 and _NUM.fullmatch(v.strip()):  # CSV sayısal metni (imza hariç)
        return f'<c r="{ref}"{st}><v>{float(v)!r}</v></c>'
    txt = escape(str(v))[:32000]
    return f'<c r="{ref}" t="inlineStr"{st}><is><t xml:space="preserve">{txt}</t></is></c>'


def _sheet_xml(rows: list[list]) -> str:
    widths = {}
    out = []
    for r, row in enumerate(rows):
        cells = "".join(_cell(f"{_col(c)}{r + 1}", v, 1 if r == 0 else 0) for c, v in enumerate(row))
        out.append(f'<row r="{r + 1}">{cells}</row>')
        for c, v in enumerate(row):
            widths[c] = min(60, max(widths.get(c, 8), len(str(v if v is not None else "")) + 2))
    cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{w}" customWidth="1"/>' for c, w in sorted(widths.items()))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
            'state="frozen"/></sheetView></sheetViews>'
            + (f"<cols>{cols}</cols>" if cols else "") + f"<sheetData>{''.join(out)}</sheetData></worksheet>")


def write_xlsx(path: Path, sheets: dict[str, list[list]]) -> Path:
    """sheets: {sayfa adı: [[başlık...], [satır...], ...]}."""
    names = []
    for n in sheets:
        clean = "".join(ch for ch in n if ch not in "[]:*?/\\")[:31] or "Sayfa"
        while clean in names:
            clean = clean[:28] + f"_{len(names)}"
        names.append(clean)
    wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
          + "".join(f'<sheet name="{escape(n)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, n in enumerate(names))
          + "</sheets></workbook>")
    wb_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               + "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                         f'relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(names)))
               + f'<Relationship Id="rId{len(names) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                 'relationships/styles" Target="styles.xml"/></Relationships>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:creator>CFD_ENGINE</dc:creator>'
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}'
            '</dcterms:created></cp:coreProperties>')
    ct = _CT.format(sheets="".join(
        f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(len(names))))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("docProps/core.xml", core)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/styles.xml", _STYLES)
        for i, rows in enumerate(sheets.values()):
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", _sheet_xml(rows))
    tmp.replace(path)
    return path


def read_xlsx_rows(path: Path, sheet: int = 1) -> list[list[str]]:
    """Test / geri okuma: bir sayfanın hücre metinleri (yalnızca bu modülün yazdığı biçim için)."""
    with zipfile.ZipFile(path) as z:
        x = z.read(f"xl/worksheets/sheet{sheet}.xml").decode()
    rows = []
    for r in re.findall(r"<row [^>]*>(.*?)</row>", x):
        rows.append([v or t for v, t in re.findall(r"<c [^>]*>(?:<v>(.*?)</v>|<is><t[^>]*>(.*?)</t></is>)</c>", r)])
    return rows


# =============================================================================
# vaka -> tablo
# =============================================================================
def _flat(d: dict, pre: str = "") -> list[tuple[str, object]]:
    out = []
    for k, v in d.items():
        if isinstance(v, dict):
            out += _flat(v, f"{pre}{k}.")
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            continue
        else:
            out.append((pre + k, ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else v))
    return out


def case_sheets(s: dict) -> dict[str, list[list]]:
    m = s["metrics"]
    sheets = {"Özet": [["Alan", "Değer"], ["vaka", s["case_name"]], ["zaman", s["timestamp"]],
                       ["imza", s["run_hash"]]]}
    cf = s.get("confidence")
    if cf:
        sheets["Özet"] += [["güven puanı", cf["score"]], ["güven seviyesi", cf["level"]],
                           ["güven dökümü", " | ".join(cf["reasons"])]]
    sheets["Özet"] += [[k, v] for k, v in _flat(m) if k not in ("q_in_history",)]
    sheets["Ayarlar"] = [["Ayar", "Değer"]] + [[k, v] for k, v in _flat(s["settings"])]
    ports = [["Yama", "Tip", "Debi [L/dk]", "%Q", "P0 [Pa]", "p [Pa]", "Ters akış [%]", "T [K]"]]
    for i in m.get("inlets", []):
        ports.append([i["name"], "giriş", i.get("flow_lpm"), 100, i.get("p_total_pa"), i.get("p_static_pa"), None,
                      i.get("t_k")])
    for o in m.get("outlets", []):
        ports.append([o["name"], "çıkış", o.get("flow_lpm"), o.get("share_pct"), o.get("p_total_pa"),
                      o.get("p_static_pa"), o.get("backflow_pct"), o.get("t_k")])
    if len(ports) > 1:
        sheets["Ağızlar"] = ports
    sheets["Uyarılar"] = [["Tür", "Metin"]] + [[w.split(":")[0], w] for w in s.get("warnings", [])] + \
        [["TAVSİYE", a] for a in s.get("advice", [])]
    if m.get("q_in_history"):
        sheets["Debi geçmişi"] = [["t [s]", f"Q [{m.get('q_in_unit', '')}]"]] + [list(p) for p in m["q_in_history"]]
    sheets["Ağ"] = [["Alan", "Değer"]] + [[k, v] for k, v in _flat(s.get("mesh", {}))]
    return sheets


def results_sheets(rows: list[dict], columns: list[str]) -> dict[str, list[list]]:
    return {"Sonuçlar": [columns] + [[r.get(c) for c in columns] for r in rows]}


# =============================================================================
# PDF
# =============================================================================
def write_pdf(path: Path, s: dict) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.image as mpimg
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    from core.report import fmt
    m, st = s["metrics"], s["settings"]
    ext = st["flow"] == "external"
    lines = [("Vaka", s["case_name"]), ("Tarih", s["timestamp"]), ("İmza", s["run_hash"]),
             ("Akış / model", f"{'dış' if ext else 'iç'} | {st.get('model', 'incompressible')} | {st.get('solver', '')}"),
             ("Sınır koşulu", st.get("bc_detail", "")),
             ("Akışkan / türbülans", f"{st['fluid']} | {st['turb']} | kalite {st['quality']}")]
    cf = s.get("confidence")
    if cf:
        lines.append(("Güven puanı", f"{cf['score']} / 100 ({cf['level']})"))
    if ext:
        lines += [("Cd", fmt(m.get("cd"), 4)), ("Fd", fmt(m.get("fd_n"), 4, "N"))]
    else:
        lines += [("dP toplam", fmt(m.get("delta_p_total_pa"), 4, "Pa")),
                  ("dP statik", fmt(m.get("delta_p_static_pa"), 4, "Pa")),
                  ("Debi", fmt(m.get("flow_lpm"), 4, "L/dk")), ("Kütle hatası", fmt(m.get("mass_err_pct"), 2, "%"))]
    for k, lbl, nd, u in (("mass_flow_kgs", "Kütle debisi", 4, "kg/s"), ("t_out_k", "T çıkış", 5, "K"),
                          ("heat_w", "Duvar ısısı", 4, "W"), ("mach_max", "max Mach", 3, ""),
                          ("strouhal", "Strouhal", 4, ""), ("torque_nm", "Tork", 4, "N m"),
                          ("shaft_power_w", "Mil gücü", 4, "W"), ("reynolds", "Reynolds", 4, ""),
                          ("y_plus_avg", "y+ ort.", 3, ""), ("mesh_cells", "Hücre", 8, "")):
        if m.get(k) is not None:
            lines.append((lbl, fmt(m[k], nd, u)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with PdfPages(str(path)) as pdf:
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.07, 0.95, f"CFD Raporu: {s['case_name']}", fontsize=17, weight="bold", color="#1f2328")
        y = 0.91
        for k, v in lines:
            fig.text(0.07, y, k, fontsize=10, color="#57606a")
            fig.text(0.36, y, str(v), fontsize=10, color="#1f2328")
            y -= 0.022
        y -= 0.01
        for title, items, col in (("Sağlık uyarıları", s.get("warnings", []), "#9a6700"),
                                  ("Tavsiyeler", s.get("advice", []), "#1f6f66"),
                                  ("Güven dökümü", (cf or {}).get("reasons", []), "#57606a")):
            if not items or y < 0.08:
                continue
            fig.text(0.07, y, title, fontsize=12, weight="bold", color="#1f2328")
            y -= 0.022
            for it in items:
                for ln in textwrap.wrap(str(it), 105)[:4]:
                    if y < 0.05:
                        break
                    fig.text(0.09, y, ln, fontsize=8, color=col)
                    y -= 0.016
            y -= 0.008
        if not s.get("warnings"):
            fig.text(0.07, max(y, 0.05), "Tüm sağlık denetimleri geçti.", fontsize=10, color="#1a7f37")
        pdf.savefig(fig)
        plt.close(fig)
        for key, title in (("plot_metric", "Hedef metrik"), ("plot_residuals", "Artıklar"),
                           ("plot_splits", "Çıkış payları"), ("slice_U", "Hız kesiti"), ("slice_p", "Basınç kesiti"),
                           ("slice_T", "Sıcaklık kesiti"), ("slice_Ma", "Mach kesiti")):
            b64 = s.get("images", {}).get(key)
            if not b64:
                continue
            img = mpimg.imread(io.BytesIO(base64.b64decode(b64)), format="png")
            fig = plt.figure(figsize=(11.69, 8.27))
            ax = fig.add_axes([0.03, 0.03, 0.94, 0.88])
            ax.imshow(img)
            ax.axis("off")
            fig.text(0.03, 0.94, f"{s['case_name']} - {title}", fontsize=14, weight="bold")
            pdf.savefig(fig)
            plt.close(fig)
        info = pdf.infodict()
        info["Title"] = f"CFD Raporu - {s['case_name']}"
        info["Author"] = "CFD_ENGINE"
    return path
