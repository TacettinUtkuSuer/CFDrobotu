"""Asistan: CFD bilmeyen kullanıcı için Türkçe serbest metin -> eksik bilgi soruları -> gerekçeli ayar önerisi.

Tamamen çevrimdışı ve kural tabanlıdır (yapay zekâ / API yok). Saf fonksiyonlar: OpenFOAM ve Streamlit gerekmez.
Akış:
    st = new_state(); st = add_message(st, "borudan 30 L/dk su geçiyor, basınç kaybı?")
    st["probe"] = cad.probe_geometry(src); st = refresh(st)
    q = questions(st)            # sıradaki eksik bilgiler (sade Türkçe, birim seçmeli, "Bilmiyorum" varsayılanlı)
    st = answer(st, q[0]["id"], değer)  /  st = answer_unknown(st, q[0]["id"])
    prop = decide(st)            # {"settings": {...}, "reasons": [...], "assumptions": [...], "estimates": {...}}
    to_args(prop["settings"])    # cfd_tool run argümanları
Arayüz önerileri formdaki elle girilmiş değerlerin üzerine YAZMAZ: diff_rows() karşılaştırma tablosu üretir,
elle değiştirilmiş alanlar varsayılan olarak seçilmez (onay gerekir).
İleride bir dil modeli eklenmek istenirse yalnızca parse_text() yerine geçecek bir çözümleyici yazılır
(PARSERS listesi); kararlar ve sınırlar daima bu kural motorundan geçer.
"""
from __future__ import annotations

import copy
import math
import re

from core import physics as PH

# =============================================================================
# sabitler
# =============================================================================
DIRS = ["+x", "-x", "+y", "-y", "+z", "-z"]
DIR_TR = {"+x": "+x (sağ)", "-x": "-x (sol)", "+y": "+y (arka)", "-y": "-y (ön)", "+z": "+z (üst)", "-z": "-z (alt)"}
WORD_DIR = {"sol": "-x", "sag": "+x", "ust": "+z", "alt": "-z", "on": "-y", "arka": "+y", "tavan": "+z", "taban": "-z",
            "zemin": "-z"}
SCALE_M = {"mm": 0.001, "m": 1.0, "inç": 0.0254}
UNIT_MIN_M, UNIT_MAX_M = 0.001, 50.0
FLUID_TR = {"air": "hava", "water": "su", "n2": "azot", "o2": "oksijen", "co2": "karbondioksit", "he": "helyum",
            "h2": "hidrojen", "ch4": "metan (doğalgaz)", "ar": "argon"}
FLOW_TR = {"internal": "iç akış (parçanın içinden)", "external": "dış akış (parçanın etrafından)",
           "closed": "kapalı hacim (giriş/çıkış yok)"}
TURB_TR = {"kOmegaSST": "k-ω SST", "kEpsilon": "k-ε", "laminar": "laminer", "inviscid": "viskozitesiz (Euler)"}
MODEL_TR = {"incompressible": "sıkıştırılamaz", "compressible": "sıkıştırılabilir / ısıl", "highmach": "yüksek Mach"}
QUAL_TR = {"fast": "hızlı", "medium": "orta", "fine": "ince"}
SOLID_TR = {"aluminum": "alüminyum", "copper": "bakır", "steel": "paslanmaz çelik", "plastic": "plastik (ABS)"}
GOAL_TR = {"dp": "basınç kaybı", "drag": "sürükleme (hava direnci)", "lift": "kaldırma kuvveti",
           "split": "çıkışlara debi dağılımı", "temp": "sıcaklık", "heat": "ısı transferi", "torque": "tork / mil gücü",
           "pattern": "akış görüntüsü", "vortex": "girdap / salınım", "cavitation": "kavitasyon riski",
           "flow": "geçen debi", "level": "sıvı yüzeyi / hidrostatik"}
SRC_TR = {"metin": "yazdığınızdan", "geometri": "geometriden", "cevap": "cevabınız", "varsayıldı": "varsayıldı",
          "çıkarım": "hesaplandı"}
# bilinen akışkan listesinde olmayan sıvılar: tipik (rho [kg/m3], nu [m2/s])
CUSTOM_LIQUIDS = {"yag": ("yağ (hidrolik)", 870.0, 4.6e-5), "glikol": ("glikol-su %50", 1070.0, 3.5e-6),
                  "antifriz": ("antifriz (glikol-su %50)", 1070.0, 3.5e-6), "benzin": ("benzin", 740.0, 6.0e-7),
                  "dizel": ("dizel", 830.0, 3.0e-6), "mazot": ("mazot (dizel)", 830.0, 3.0e-6),
                  "etanol": ("etanol", 789.0, 1.5e-6), "alkol": ("alkol (etanol)", 789.0, 1.5e-6),
                  "sut": ("süt", 1030.0, 2.0e-6), "kan": ("kan", 1060.0, 3.3e-6), "bal": ("bal", 1420.0, 7.0e-3)}
ROUGHNESS = [("dokme demir", 0.26), ("pik", 0.26), ("galvaniz", 0.15), ("beton", 1.0), ("pasli", 0.5),
             ("kirecli", 0.5), ("eski boru", 0.5), ("celik boru", 0.045), ("paslanmaz", 0.015)]
UNSUPPORTED = {"yanma": "yanma / alev", "alev": "yanma / alev", "patlama": "patlama", "reaksiyon": "kimyasal reaksiyon",
               "partikul": "parçacık / toz taşınımı", "toz ": "parçacık / toz taşınımı", "kum ": "parçacık taşınımı",
               "buharlas": "buharlaşma / kaynama", "kaynama": "kaynama", "yogusma": "yoğuşma",
               "esneyen": "akış-yapı etkileşimi", "titreyen kanat": "akış-yapı etkileşimi", "radyasyon": "ışınım",
               "isinim": "ışınım", "gunes": "güneş ışınımı", "elektrik alan": "elektromanyetik"}

# formdaki alanlar: ad -> (etiket, varsayılan). Varsayılanlar app.py formunun ilk açılış değerleridir.
FIELDS = {
    "src": ("Geometri", None), "name": ("Vaka adı", ""), "flow": ("Akış tipi", "internal"),
    "fluid": ("Akışkan", "air"), "model": ("Fizik modeli", "incompressible"), "turb": ("Türbülans modeli", "kOmegaSST"),
    "scale": ("CAD birimi", "mm"), "flow_dir": ("Akış yönü", "+x"), "inlet_dir": ("Giriş yönü", "otomatik"),
    "outlet_dir": ("Çıkış yön(ler)i", ""), "quality": ("Ağ kalitesi", "medium"), "iters": ("İterasyon", 500),
    "bc": ("Giriş koşulu", "vel"), "vel": ("Giriş hızı [m/s]", 2.0), "q": ("Debi", 10.0), "qu": ("Debi birimi", "lpm"),
    "dp": ("Basınç farkı [Pa]", 250.0), "bc_ext": ("Serbest akış", "vel"), "vel_ext": ("Serbest akış hızı [m/s]", 10.0),
    "mach": ("Mach sayısı", 2.0), "t_in": ("T giriş [K]", 293.15), "p_op": ("p çalışma [Pa]", 101325.0),
    "wall": ("Duvar ısıl", "adiabatic"), "wall_t": ("Duvar sıcaklığı [K]", 350.0), "wall_q": ("Isı akısı [W/m²]", 1000.0),
    "wall_map": ("Yön bazlı duvar T [K]", "-x=310,+x=290"), "gravity_c": ("Yerçekimi yönü", "-z"),
    "gravity": ("Yerçekimi (iç akış)", ""), "transient": ("Zamana bağlı", False), "rpm": ("Devir [dev/dk]", 0.0),
    "rot_axis": ("Dönme ekseni", ""), "rot_mode": ("Dönen bölge yöntemi", "mrf"), "roughness": ("Duvar pürüzü [mm]", 0.0),
    "vof": ("İki faz (VOF)", ""), "solid": ("Cisim malzemesi (CHT)", ""), "solid_q": ("Katıda üretilen ısı [W]", 0.0),
    "quasi_2d": ("Yarı-2B", False), "rho": ("ρ [kg/m³]", 0.0), "nu": ("ν [m²/s]", 0.0),
}
WALL_TR = {"adiabatic": "adyabatik", "t": "sabit sıcaklık", "q": "ısı akısı", "map": "yön bazlı sıcaklık"}
BC_TR = {"vel": "hız", "flow": "debi", "dp": "basınç farkı", "fan": "fan eğrisi", "mach": "Mach"}


def _th(x: float) -> str:
    """Türkçe binlik ayırıcı: 31767 -> '31.767'."""
    return f"{x:,.0f}".replace(",", ".")


def fmt_value(field: str, v) -> str:
    """Karşılaştırma tablosu için okunur değer."""
    if v is None or v == "":
        return "—"
    tables = {"flow": FLOW_TR, "fluid": FLUID_TR, "model": MODEL_TR, "turb": TURB_TR, "quality": QUAL_TR,
              "wall": WALL_TR, "bc": BC_TR, "bc_ext": BC_TR, "solid": SOLID_TR,
              "rot_mode": {"mrf": "MRF (kararlı)", "ami": "AMI (kayan ağ)"}}
    if field in tables:
        return tables[field].get(v, str(v))
    if isinstance(v, bool):
        return "evet" if v else "hayır"
    if field in ("t_in", "wall_t"):
        return f"{float(v):.6g} K ({float(v) - 273.15:.4g} °C)"
    if field == "src":
        return str(v).replace("geometries/", "")
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


# =============================================================================
# metin normalleştirme
# =============================================================================
_FOLD = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u",
                       "³": "3", "²": "2", "’": "'", "–": "-", "—": "-"})


def fold(text: str) -> str:
    """Türkçe küçük harf + ASCII katlama ('İ'->'i', 'I'->'ı'->'i'); arama hep bu metinde yapılır."""
    t = (text or "").replace("İ", "i").replace("I", "ı").lower()
    return t.translate(_FOLD)


NUM = r"(\d+(?:[.,]\d+)?(?:e[-+]?\d+)?)"


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _neg_after(t: str, end: int) -> bool:
    return bool(re.match(r"\s*(?:\w+\s+)?(yok|degil|olmadan|haric|kullanma|istemiyorum)\b", t[end:end + 30]))


def _has(t: str, words) -> list[str]:
    hits = []
    for w in words:
        for m in re.finditer(r"\b" + w, t):
            if not _neg_after(t, m.end() + len(re.match(r"\w*", t[m.end():]).group(0))):
                hits.append(w.replace("\\", ""))
                break
    return hits


# =============================================================================
# metin çözümleme
# =============================================================================
FLOW_WORDS = {
    "internal": ["boru", "kanal", "hortum", "vana", "dirsek", "manifold", "kollektor", "lule", "nozul", "tesisat",
                 "icinden", "esanjor", "radyator", "difuzor", "venturi", "dagitici", "hat ", "kanaldan", "ic akis",
                 "kanalin", "borunun", "borudan", "bacadan", "baca"],
    "external": ["etrafindan", "etrafinda", "cevresinden", "uzerinden gecen", "ruzgar", "arac", "araba", "otomobil",
                 "bina", "kanat", "cisim", "govde", "kure", "dis akis", "drone", "kamyon", "tabela", "aerodinamik",
                 "surukleme", "hava direnci", "bisiklet", "anten"],
    "closed": ["kapali kutu", "kapali hacim", "kapali kap", "kapali oda", "kapali kabin", "tank", "depo", "kavite",
               "dogal tasinim", "giris cikis yok", "giris ve cikis yok", "konteyner", "kabin", "kapali"],
}
FLUID_WORDS = [("water", r"su(yu|lu|da|dan|yun|ya|dur)?\b|sicak su|soguk su"), ("air", r"hava"),
               ("n2", r"azot|nitrojen"), ("o2", r"oksijen"), ("co2", r"karbondioksit|co2|karbon dioksit"),
               ("he", r"helyum"), ("h2", r"hidrojen"), ("ch4", r"metan|dogalgaz|dogal gaz"), ("ar", r"argon")]
GOAL_WORDS = {
    "dp": ["basinc kaybi", "basinc kayb", "basinc dusum", "basinc farki ne", "kayip", "pompa sec", "yuk kaybi",
           "ne kadar basinc"],
    "drag": ["surukleme", "drag", "hava direnci", "direnc katsayi", "cd\\b", "aerodinamik"],
    "lift": ["kaldirma kuvvet", "lift", "tasima kuvvet"],
    "split": ["dagilim", "esit dagil", "hangi cikis", "paylas", "dengeli", "dagiliyor"],
    "temp": ["sicakli", "kac derece", "isinma", "isinir", "sogur", "sogum", "kac c\\b"],
    "heat": ["isi transfer", "sogutma", "isi gecis", "nusselt", "isi kayb", "sogutur"],
    "torque": ["tork", "mil guc", "guc tuketim"],
    "pattern": ["akis nasil", "olu bolge", "akim cizgi", "akisi gor", "gorsel", "hiz dagilim", "nasil akiyor"],
    "vortex": ["girdap", "salinim", "titresim", "strouhal", "karman"],
    "cavitation": ["kavitasyon"],
    "flow": ["debi ne", "ne kadar debi", "kac litre", "ne kadar su gecer", "ne kadar hava gecer", "debiyi bul"],
    "level": ["hidrostatik", "su seviye", "serbest yuzey", "calkalan"],
}


def parse_text(text: str) -> dict:
    """Serbest Türkçe metinden olgular. Dönüş: {"facts": {slot: değer}, "goals": [...], "notes": [...],
    "evidence": {slot: "metindeki ifade"}}. Değer bulunamayan slot eklenmez."""
    t = fold(text)
    f: dict = {}
    ev: dict = {}
    notes: list[str] = []
    goals: list[str] = []

    def put(k, v, why):
        f[k] = v
        ev[k] = why

    # ---- akış tipi
    score = {k: _has(t, w) for k, w in FLOW_WORDS.items()}
    if score["closed"] and any(x in t for x in ("kapali", "kavite", "dogal tasinim", "giris cikis yok",
                                                  "giris ve cikis yok")):
        put("flow", "closed", ", ".join(score["closed"]))
    else:
        best = max(("internal", "external", "closed"), key=lambda k: len(score[k]))
        if score[best]:
            put("flow", best, ", ".join(score[best]))
    # ---- akışkan
    for key, pat in FLUID_WORDS:
        m = re.search(r"\b(?:" + pat + ")", t)
        if m:
            put("fluid", key, m.group(0).strip())
            break
    if "fluid" not in f and re.search(r"\bruzgar|hava direnci|aerodinamik", t):
        put("fluid", "air", "rüzgâr / aerodinamik")
    for w, (lbl, rho, nu) in CUSTOM_LIQUIDS.items():
        if re.search(r"\b" + w, t):
            put("fluid", "custom", lbl)
            f["custom_name"], f["custom_rho"], f["custom_nu"] = lbl, rho, nu
            break
    # ---- hız
    m = re.search(NUM + r"\s*(m/s|m/sn|m/saniye|metre/saniye|metre bolu saniye|metre saniye|mps)\b", t)
    if m:
        put("vel", _num(m.group(1)), m.group(0))
    m = re.search(NUM + r"\s*(km/h|km/sa|km/saat|kilometre/saat|kilometre saat|kmh)\b", t)
    if m:
        put("vel", _num(m.group(1)) / 3.6, m.group(0))
    # ---- debi
    q_units = [(r"l/dk|lt/dk|lt/dakika|litre/dakika|litre/dk|litre bolu dakika|litre dakika|litre/min|l/min|lpm|"
                r"l/dakika|lt/min|litre/dak", "lpm"),
               (r"m3/h|m3/sa|m3/saat|metrekup/saat|metre kup/saat|metrekup saat|m3h", "m3/h"),
               (r"m3/s|m3/sn|metrekup/saniye|metre kup/saniye", "m3/s"),
               (r"l/s|lt/s|lt/sn|l/sn|litre/saniye|litre/sn|litre saniye", "l/s"),
               (r"kg/s|kg/sn|kilogram/saniye", "kg/s"), (r"kg/h|kg/sa|kg/saat|kilogram/saat", "kg/h"),
               (r"g/s|g/sn|gram/saniye", "g/s"), (r"gpm", "gpm"), (r"cfm", "cfm")]
    for pat, unit in q_units:
        m = re.search(NUM + r"\s*(?:" + pat + r")(?![a-z])", t)
        if m:
            put("q", _num(m.group(1)), m.group(0))
            f["qu"] = unit
            break
    if "q" not in f:
        m = re.search(r"dakikada\s*" + NUM + r"\s*(litre|lt|l)\b", t) or \
            re.search(NUM + r"\s*(litre|lt)\s*(/|bolu|per)?\s*(dakika|dk)", t)
        if m:
            put("q", _num(m.group(1)), m.group(0))
            f["qu"] = "lpm"
        m2 = re.search(r"saatte\s*" + NUM + r"\s*(m3|metrekup|metre kup)", t)
        if m2:
            put("q", _num(m2.group(1)), m2.group(0))
            f["qu"] = "m3/h"
    # ---- basınç
    pmul = {"pa": 1.0, "kpa": 1e3, "mpa": 1e6, "bar": 1e5, "mbar": 100.0, "psi": 6894.757, "atm": 101325.0}
    for m in re.finditer(NUM + r"\s*(kpa|mpa|mbar|bar|psi|atm|pa)(?![a-z])", t):
        val = _num(m.group(1)) * pmul[m.group(2)]
        ctx = t[max(0, m.start() - 45):m.start()]
        if re.search(r"sistem|hat basinc|calisma|ortam|mutlak|hat |sebeke", ctx):
            absolute = "mutlak" in ctx or m.group(2) == "atm"
            put("p_op", val if absolute else val + 101325.0, m.group(0))
        elif re.search(r"kayip|kaybi|dusum", ctx) and "uygula" not in ctx:
            continue   # beklenen sonuç, giriş değil
        else:
            put("dp", val, m.group(0))
    # ---- Mach / ses hızı
    m = re.search(r"\b(?:mach|ma)\s*=?\s*" + NUM, t) or re.search(NUM + r"\s*mach\b", t)
    if m:
        put("mach", _num(m.group(1)), m.group(0))
    if re.search(r"supersonik|ses ustu|ses hizinin ustu", t):
        f["supersonic"] = True
        ev["supersonic"] = "süpersonik"
    # ---- sıcaklıklar
    temps = []
    for m in re.finditer(NUM + r"\s*(°\s*c|°|derece|santigrat|kelvin|k\b|c\b)", t):
        v = _num(m.group(1))
        k = v if m.group(2) in ("kelvin", "k") else v + 273.15
        ctx = t[max(0, m.start() - 50):m.start()]
        temps.append((k, ctx, m.group(0), t[m.end():m.end() + 25]))
    for k, ctx, raw, after in temps:
        wd = None
        best = -1
        for w, d in WORD_DIR.items():   # önce sayının önündeki en yakın yön kelimesi
            for mm in re.finditer(r"\b" + w + r"\w*\s*(duvar|yuzey|taraf|cidar)", ctx[-30:]):
                if mm.start() > best:
                    best, wd = mm.start(), d
        if wd is None:
            for w, d in WORD_DIR.items():
                mm = re.match(r"\s*(?:olan\s*)?(?:\w+\s+)?" + w + r"\w*\s*(duvar|yuzey|taraf|cidar)", after)
                if mm:
                    wd = d
        dm = re.search(r"([+-][xyz])\s*(duvar|yuzey|taraf)?\w*\s*$", ctx)
        wd = dm.group(1) if dm else wd
        hot = re.search(r"sicak", ctx[-25:])
        cold = re.search(r"soguk", ctx[-25:])
        if wd or ((hot or cold) and re.search(r"duvar|yuzey|taraf|cidar", ctx[-25:] + after)):
            f.setdefault("walls", []).append({"dir": wd, "t": k, "hot": bool(hot), "cold": bool(cold), "raw": raw})
        elif re.search(r"duvar|yuzey|cidar|isitil|isitici|govde|cip|sicakligi sabit", ctx[-30:]):
            put("wall_t", k, raw)
        elif re.search(r"giris|giren|ortam|disari|hava|su\b|suyu|akiskan|baslangic|ic sicaklik", ctx[-30:]):
            put("t_in", k, raw)
        elif "t_in" not in f:
            put("t_in", k, raw)
    if f.get("walls"):
        ev["walls"] = ", ".join(w["raw"] for w in f["walls"])
    # ---- ısı gücü / akısı
    m = re.search(NUM + r"\s*(w/m2|watt/m2|w/metrekare)", t)
    if m:
        put("wall_q", _num(m.group(1)), m.group(0))
    else:
        m = re.search(NUM + r"\s*(kw|kilowatt|w|watt)\b", t)
        if m:
            put("heat_w", _num(m.group(1)) * (1000.0 if m.group(2) in ("kw", "kilowatt") else 1.0), m.group(0))
    # ---- dönme
    m = re.search(NUM + r"\s*(rpm|dev/dk|devir/dk|devir/dakika|d/dk|devir)\b", t)
    if m:
        put("rpm", _num(m.group(1)), m.group(0))
    rot = _has(t, ["donuyor", "donen", "doner ", "pervane", "fan carki", "rotor", "cark", "karistirici", "mikser",
                   "turbin", "pompa carki"])
    if rot or "rpm" in f:
        put("rotating", True, ", ".join(rot) or ev.get("rpm", ""))
    if re.search(r"fan egri", t):
        put("fan", True, "fan eğrisi")
    # ---- iki faz / serbest yüzey
    vof = _has(t, ["serbest yuzey", "su seviye", "calkalan", "dalga", "yarisi su", "yarisina kadar", "yariya kadar",
                   "doluluk", "dolu", "hidrostatik", "tank"])
    m = re.search(r"%\s*" + NUM + r"|" + NUM + r"\s*%", t)
    frac = None
    if m and re.search(r"dolu|su|sivi|doluluk|seviye", t):
        frac = _num(m.group(1) or m.group(2)) / 100.0
    elif re.search(r"yarisi|yarisina|yariya|yari dolu|yarim dolu", t):
        frac = 0.5
    elif re.search(r"ceyreg", t):
        frac = 0.25
    if vof and (frac is not None or "serbest yuzey" in t or "calkalan" in t or "hidrostatik" in t):
        put("vof", True, ", ".join(vof))
        if frac is not None:
            put("vof_frac", min(max(frac, 0.01), 0.99), "doluluk")
    # ---- doğal taşınım
    nat = _has(t, ["dogal tasinim", "fan yok", "kendiliginden", "sicak duvar", "soguk duvar", "isinan oda",
                   "dogal konveksiyon", "kaldirma etkisi"])
    if nat:
        put("natural", True, ", ".join(nat))
    # ---- katı malzeme (eşlenik ısı)
    for w, key in (("aluminyum", "aluminum"), ("bakir", "copper"), ("paslanmaz", "steel"), ("celik", "steel"),
                   ("plastik", "plastic"), ("abs\\b", "plastic")):
        if re.search(r"\b" + w, t):
            put("material", key, w.replace("\\b", ""))
            break
    if _has(t, ["cip", "islemci", "isitici", "rezistans", "isi uret", "isi yay", "isiniyor", "isinan", "guc harca",
                "elektronik", "kart", "transistor", "led"]):
        put("heat_inside", True, "ısı üreten parça")
    # ---- pürüz
    for w, ks in ROUGHNESS:
        if w in t:
            put("roughness", ks, w)
            break
    if re.search(r"\b(pvc|plastik boru|pe boru|bakir boru|cam boru|puruzsuz)", t):
        put("roughness", 0.0, "pürüzsüz boru")
    # ---- zamana bağlı
    if _has(t, ["zamanla", "zamana bagli", "anlik", "salinim", "titres", "girdap kop", "strouhal", "acilis",
                "darbe", "karman", "periyodik"]):
        put("transient", True, "zamana bağlı ifade")
    # ---- kalite
    if re.search(r"kabaca|hizlica|on fikir|hizli bak|kaba bir|hizli bir|acele", t):
        put("quality", "fast", "kabaca / hızlı")
    elif re.search(r"cok hassas|nihai|son dogrulama|rapor icin|kesin sonuc|hassas", t):
        put("quality", "fine", "hassas / nihai")
    # ---- birim
    m = re.search(r"\b(mm|milimetre|metre|inc|inch)\s*(cinsinden|olarak|ile ciz|birim)", t) or \
        re.search(r"(birim[i]?\s*(?:de)?\s*)(mm|milimetre|metre|inc|inch)\b", t)
    if m:
        u = m.group(1) if m.group(1) in ("mm", "milimetre", "metre", "inc", "inch") else m.group(2)
        put("scale", {"mm": "mm", "milimetre": "mm", "metre": "m", "inc": "inç", "inch": "inç"}[u], m.group(0))
    # ---- yönler
    m = re.search(r"giris\w*\s*(?:ağzı|agzi|yonu|tarafi)?\s*([+-][xyz])\b", t)
    if m:
        put("inlet_dir", m.group(1), m.group(0))
    else:
        m = re.search(r"giris\w*\s*(?:agzi|ağzı)?\s*(sol|sag|ust|alt|on|arka)", t) or \
            re.search(r"(sol|sag|ust|alt|on|arka)\w*\s*(?:taraf\w*|agiz\w*)\s*giris", t)
        if m:
            put("inlet_dir", WORD_DIR[m.group(1)], m.group(0))
    m = re.search(r"cikis\w*\s*(?:agz\w*|yon\w*|taraf\w*)?\s*([+-][xyz](?:\s*(?:,|ve)\s*[+-][xyz])*)", t)
    if m:
        put("outlet_dir", ",".join(re.findall(r"[+-][xyz]", m.group(1))), m.group(0))
    m = re.search(r"([+-][xyz])\s*yon\w*", t)
    if m and "inlet_dir" not in f:
        put("flow_dir", m.group(1), m.group(0))
    if re.search(r"\b(2b|2d|iki boyut|kesit)\b", t):
        put("quasi_2d", True, "2B / kesit")
    # ---- hedefler
    for g, words in GOAL_WORDS.items():
        if _has(t, words):
            goals.append(g)
    if "tork" in t and "rotating" not in f:
        f["rotating"] = True
    if re.search(r"en iyi|optimum|optimiz|hangi aci daha|en uygun", t):
        notes.append("OPT: En iyi tasarımı aramak için Optimizasyon & Tarama sekmesini kullanın (parametrik "
                     "geometri betiği gerekir). Asistan önce tek tasarımı doğru kurar.")
    for w, lbl in UNSUPPORTED.items():
        if w in t:
            notes.append(f"KAPSAM: '{lbl}' bu aracın kapsamı dışında; yalnızca akış/ısı kısmı çözülür, bu etki "
                         "hesaba katılmaz.")
            break
    return {"facts": f, "goals": goals, "notes": notes, "evidence": ev}


PARSERS = [parse_text]   # ileride ek (ör. dil modeli) çözümleyici buraya eklenebilir; çıktı aynı sözlük biçimi


# =============================================================================
# durum
# =============================================================================
def new_state() -> dict:
    return {"messages": [], "facts": {}, "goals": [], "notes": [], "probe": None, "src": None,
            "geom": {}, "asked": [], "dismissed": []}


def _set(st: dict, k: str, v, src: str, note: str = "") -> None:
    st["facts"][k] = {"v": v, "src": src, "note": note}


def fv(st: dict, k: str, default=None):
    x = st["facts"].get(k)
    return default if x is None else x["v"]


def add_message(st: dict, text: str) -> dict:
    """Kullanıcı mesajını çözümler, olguları birleştirir (yeni metin eski metin olgusunu ezer, cevapları ezmez
    -- ancak aynı slota yeni bir sayı yazıldıysa kullanıcı fikrini değiştirmiştir: metin kazanır)."""
    st = copy.deepcopy(st)
    st["messages"].append(text)
    for parser in PARSERS:
        r = parser(text)
        for k, v in r["facts"].items():
            _set(st, k, v, "metin", r["evidence"].get(k, ""))
        # giriş koşulu tek tiptir: yeni yazılan tip eskileri temizler
        for grp in (("q", "vel", "dp", "fan"),):
            new = [k for k in grp if k in r["facts"]]
            if new:
                for k in grp:
                    if k not in new:
                        st["facts"].pop(k, None)
        for g in r["goals"]:
            if g not in st["goals"]:
                st["goals"].append(g)
        for n in r["notes"]:
            if n not in st["notes"]:
                st["notes"].append(n)
    return refresh(st)


def set_probe(st: dict, src: str, probe: dict | None) -> dict:
    st = copy.deepcopy(st)
    st["src"], st["probe"] = src, probe
    for k in [k for k, x in st["facts"].items() if x["src"] == "geometri"]:
        st["facts"].pop(k)
    return refresh(st)


# =============================================================================
# geometriden çıkarım
# =============================================================================
def unit_candidates(probe: dict) -> list[str]:
    lo, hi = probe["bbox_min"], probe["bbox_max"]
    longest = max(h - l for l, h in zip(lo, hi))
    return [u for u, s in SCALE_M.items() if UNIT_MIN_M <= longest * s <= UNIT_MAX_M]


def geometry_facts(probe: dict | None) -> dict:
    """Yoklama sonucundan öneriler: {"flow": (değer, gerekçe, kesin_mi), "scale": ..., "ports": [...]}."""
    if not probe:
        return {}
    out: dict = {}
    lo, hi = probe["bbox_min"], probe["bbox_max"]
    ext = [h - l for l, h in zip(lo, hi)]
    longest = max(ext)
    cands = unit_candidates(probe)
    if len(cands) == 1:
        out["scale"] = (cands[0], f"en uzun kenar {longest:.4g} birim -> yalnızca {cands[0]} makul", True)
    elif "mm" in cands and longest >= 10:
        out["scale"] = ("mm", f"en uzun kenar {longest:.4g} birim; CAD varsayılanı mm", True)
    elif cands:
        out["scale"] = (cands[0], f"en uzun kenar {longest:.4g} birim: {' / '.join(cands)} olabilir", False)
    else:
        out["scale"] = ("mm", f"en uzun kenar {longest:.4g} birim hiçbir birimde makul değil", False)
    ends = probe.get("ends") or {}
    kind = probe.get("kind")
    if kind == "stl_dir":
        names = probe.get("stl_names", [])
        if any(n.startswith("inlet") for n in names):
            out["flow"] = ("internal", "klasörde inlet/outlet STL dosyaları var", True)
        else:
            out["flow"] = ("external", "klasörde giriş/çıkış dosyası yok", False)
    elif kind == "stl":
        out["flow"] = ("external", "tek STL dosyası (iç akış için STEP gerekir)", False)
    else:
        holed = [d for d, e in ends.items() if e.get("holed")]
        full = [d for d, e in ends.items() if e.get("box_frac", 0) > 0.95]
        if holed:
            out["flow"] = ("internal", f"içi boş (cidarlı) parça: {len(holed)} ağız ({', '.join(holed)})", True)
            out["ports"] = holed
        elif len(full) == 6:
            out["flow"] = ("closed", "kutu biçimli kapalı katı (6 düz yüz): kapalı hacim veya dış cisim olabilir", False)
        elif len(ends) >= 2:
            out["flow"] = ("internal", f"{len(ends)} düz uç yüzey ({', '.join(ends)}): akışkan hacmi (boru/kanal) "
                                       "gibi görünüyor", False)
            out["ports"] = list(ends)
        else:
            out["flow"] = ("external", "düz ağız yüzeyi yok: katı cisim (dış akış)", len(ends) == 0)
    out["ext"] = ext
    out["longest"] = longest
    return out


def port_area_m2(st: dict, d: str) -> float | None:
    p = st.get("probe") or {}
    e = (p.get("ends") or {}).get(d)
    if not e:
        return None
    s = SCALE_M.get(fv(st, "scale", "mm"), 0.001)
    return float(e.get("port_area") or e.get("area")) * s * s


def refresh(st: dict) -> dict:
    """Geometri olgularını yeniler (metin/cevap olgularını ezmez) ve türetilmiş varsayımları kurar."""
    gf = geometry_facts(st.get("probe"))
    st.setdefault("geom", {})
    st["geom"] = {k: v for k, v in gf.items() if k in ("flow", "scale")}
    for k in ("flow", "scale"):
        if k in gf and k not in st["facts"]:
            v, why, sure = gf[k]
            if sure:
                _set(st, k, v, "geometri", why)
    # ağızlar: iç akışta giriş/çıkış yönleri
    ports = gf.get("ports")
    if fv(st, "flow") == "internal" and ports:
        st["geom"]["ports"] = ports
        if "inlet_dir" not in st["facts"] and len(ports) == 2:
            a, b = ports
            # aynı eksende karşılıklı iki ağız: cad varsayılanı (en uzun eksen -yön giriş) ile uyumlu seçim
            inl = a if a.startswith("-") else b
            _set(st, "inlet_dir", inl, "geometri", f"iki ağız: {DIR_TR[a]} ve {DIR_TR[b]}; giriş {DIR_TR[inl]} kabul edildi")
        inl = fv(st, "inlet_dir")
        if inl and "outlet_dir" not in st["facts"]:
            outs = [d for d in ports if d != inl]
            if outs:
                _set(st, "outlet_dir", ",".join(outs), "geometri", "giriş dışındaki ağızlar")
    return st


# =============================================================================
# sorular
# =============================================================================
QTY_UNITS_INT = [("lpm", "L/dk (debi)"), ("m3/h", "m³/saat (debi)"), ("l/s", "L/s (debi)"), ("m3/s", "m³/s (debi)"),
                 ("kg/s", "kg/s (kütle debisi)"), ("kg/h", "kg/saat (kütle debisi)"), ("m/s", "m/s (hız)"),
                 ("Pa", "Pa (basınç farkı)"), ("kPa", "kPa (basınç farkı)"), ("bar", "bar (basınç farkı)")]
QTY_UNITS_EXT = [("m/s", "m/s"), ("km/h", "km/saat"), ("mach", "Mach sayısı")]
TEMP_UNITS = [("C", "°C"), ("K", "K")]
POWER_UNITS = [("W", "W (toplam güç)"), ("kW", "kW (toplam güç)"), ("W/m2", "W/m² (ısı akısı)")]
VISC_UNITS = [("cSt", "cSt (= mm²/s, kinematik)"), ("cP", "cP (= mPa·s, dinamik)"), ("m2/s", "m²/s")]


def _thermal(st: dict) -> bool:
    return any(k in st["facts"] for k in ("wall_t", "wall_q", "heat_w", "walls", "heat_inside", "material")) \
        or any(g in st["goals"] for g in ("temp", "heat")) or bool(fv(st, "natural"))


def _q(qid, text, kind, why="", options=None, units=None, default=None, default_label="", unit_default=None):
    return {"id": qid, "text": text, "kind": kind, "why": why, "options": options or [], "units": units or [],
            "default": default, "default_label": default_label, "unit_default": unit_default}


def questions(st: dict) -> list[dict]:
    """Eksik / çelişkili bilgiler için sıralı soru listesi (boşsa analiz kurulabilir)."""
    qs: list[dict] = []
    F, probe = st["facts"], st.get("probe")
    dis = set(st.get("dismissed", []))
    g = st.get("geom", {})
    gl = geometry_facts(probe)
    flow = fv(st, "flow")
    # 1) akış tipi
    if "flow" not in F:
        guess = gl.get("flow", ("internal", "", False))
        qs.append(_q("flow", "Akışkan parçanın İÇİNDEN mi geçiyor, ETRAFINDAN mı akıyor, yoksa giriş/çıkışı olmayan "
                             "kapalı bir hacim mi?", "choice",
                     why=f"Geometri: {guess[1]}" if guess[1] else "Analiz türünü belirler.",
                     options=[(k, v) for k, v in FLOW_TR.items()], default=guess[0],
                     default_label=FLOW_TR[guess[0]]))
    elif probe and F["flow"]["src"] == "metin" and "flow" in gl and "flow_conflict" not in dis:
        gv, why, sure = gl["flow"]
        if sure and gv != flow and not (gv == "closed" and flow == "external"):
            qs.append(_q("flow_conflict", f"Yazdığınıza göre {FLOW_TR[flow]}, ama geometri {FLOW_TR[gv]} gibi "
                                          f"görünüyor ({why}). Hangisi doğru?", "choice",
                         options=[(flow, f"Yazdığım: {FLOW_TR[flow]}"), (gv, f"Geometri: {FLOW_TR[gv]}")],
                         default=flow, default_label=FLOW_TR[flow]))
    # 2) birim
    if probe and "scale" not in F:
        cands = unit_candidates(probe) or list(SCALE_M)
        lon = gl["longest"]
        qs.append(_q("scale", f"Parçanın en uzun kenarı {lon:.4g} birim. Çizim hangi birimde?", "choice",
                     why="Yanlış birim sonuçları 1000 kat bozar.",
                     options=[(u, f"{u} → {lon * SCALE_M[u]:.4g} m") for u in SCALE_M],
                     default=cands[0], default_label=cands[0]))
    # 3) akışkan
    if "fluid" not in F:
        qs.append(_q("fluid", "Hangi akışkan akıyor?", "choice",
                     options=[(k, v) for k, v in FLUID_TR.items()] + [("custom", "listede yok (yağ, glikol...)")],
                     default="air", default_label="hava"))
    elif fv(st, "fluid") == "custom":
        if "custom_rho" not in F:
            qs.append(_q("custom_rho", "Sıvının yoğunluğu nedir? [kg/m³]", "number", default=1000.0,
                         default_label="1000 kg/m³ (su gibi)"))
        if "custom_nu" not in F:
            qs.append(_q("custom_nu", "Sıvının viskozitesi nedir?", "quantity", units=VISC_UNITS, unit_default="cSt",
                         why="Yağ ~46 cSt, glikol-su ~3.5 cSt, su 1 cSt", default=1e-6, default_label="1 cSt (su gibi)"))
    # 4) iç akış: giriş ağzı
    if flow == "internal" and probe and "inlet_dir" not in F:
        ports = g.get("ports") or gl.get("ports") or []
        if len(ports) >= 3 or (len(ports) == 2 and "inlet_dir" not in F):
            opts = []
            for d in ports:
                a = port_area_m2(st, d) or 0
                opts.append((d, f"{DIR_TR[d]} · Ø{math.sqrt(4 * a / math.pi) * 1000:.3g} mm"))
            qs.append(_q("inlet_dir", f"Parçada {len(ports)} ağız var. Akışkan hangisinden GİRİYOR? (diğerleri çıkış)",
                         "choice", why="3B önizlemede ağızların yerini görebilirsiniz.", options=opts,
                         default=ports[0], default_label=DIR_TR[ports[0]]))
    # 5) sınır koşulu
    if flow == "internal" and not any(k in F for k in ("q", "vel", "dp", "fan", "mach")) and not fv(st, "vof"):
        liquid = fv(st, "fluid") in ("water", "custom")
        qs.append(_q("inflow", "Ne kadar akış var? Debi, hız veya uygulanan basınç farkından birini yazın.", "quantity",
                     why="Sonuçların hepsi bu değere bağlıdır; pompa/fan etiketinde veya tesisat projesinde yazar.",
                     units=QTY_UNITS_INT, unit_default="lpm" if liquid else "m3/h",
                     default=(1.0 if liquid else 5.0), default_label=f"giriş hızı {1 if liquid else 5} m/s"))
    if flow == "external" and not any(k in F for k in ("vel", "mach")):
        qs.append(_q("speed_ext", "Akış (rüzgâr / araç) hızı ne kadar?", "quantity", units=QTY_UNITS_EXT,
                     unit_default="km/h", default=10.0, default_label="10 m/s (36 km/sa)"))
    if flow == "external" and fv(st, "supersonic") and "mach" not in F:
        qs.append(_q("mach", "Süpersonik akış: Mach sayısı kaç?", "number", default=2.0, default_label="Mach 2"))
    if flow == "external" and probe and "flow_dir" not in F:
        ext = gl.get("ext") or [1, 1, 1]
        if max(ext) - min(ext) > 0.05 * max(ext):
            ax = "xyz"[max(range(3), key=lambda i: ext[i])]
            qs.append(_q("flow_dir", "Akış hangi yöne doğru? (örn. araç burnu -x'teyse rüzgâr +x yönüne eser)",
                         "choice", options=[(d, DIR_TR[d]) for d in DIRS], default=f"+{ax}",
                         default_label=f"+{ax} (en uzun eksen boyunca)"))
    # 6) kapalı hacim: tahrik
    if flow == "closed" and not fv(st, "vof") and not F.get("walls") and "wall_t" not in F:
        if fv(st, "fluid") == "water" and "closed_drive" not in dis and not fv(st, "natural"):
            qs.append(_q("closed_drive", "Kapalı hacimde akışı ne oluşturuyor?", "choice",
                         options=[("thermal", "sıcak / soğuk duvar (doğal taşınım)"),
                                  ("vof", "kısmen su dolu, serbest yüzey (tank, çalkalanma)")],
                         default="thermal", default_label="sıcak / soğuk duvar"))
        else:
            wd = _wall_dirs(st)
            qs.append(_q("hot_wall", "Hangi duvar SICAK ve sıcaklığı kaç?", "dir_temp",
                         options=[(d, DIR_TR[d]) for d in wd], units=TEMP_UNITS, unit_default="C",
                         default=(wd[1] if len(wd) > 1 else wd[0], 30.0), default_label=f"{DIR_TR[wd[1] if len(wd) > 1 else wd[0]]}, 30 °C",
                         why="Kapalı hacimde akış sıcak duvarda yükselen, soğuk duvarda inen akışkanla oluşur."))
    if flow == "closed" and F.get("walls"):
        walls = fv(st, "walls")
        if len(walls) == 1:
            wd = [d for d in _wall_dirs(st) if d != walls[0].get("dir")] or _wall_dirs(st)
            qs.append(_q("cold_wall", "Karşıdaki SOĞUK duvar hangisi ve sıcaklığı kaç?", "dir_temp",
                         options=[(d, DIR_TR[d]) for d in wd], units=TEMP_UNITS, unit_default="C",
                         default=(wd[0], 10.0), default_label=f"{DIR_TR[wd[0]]}, 10 °C"))
        for i, w in enumerate(walls):
            if not w.get("dir"):
                wd = _wall_dirs(st)
                qs.append(_q(f"wall_dir_{i}", f"{w['raw']} olan duvar hangi tarafta?", "choice",
                             options=[(d, DIR_TR[d]) for d in wd], default=wd[i % len(wd)],
                             default_label=DIR_TR[wd[i % len(wd)]]))
    if fv(st, "vof") and "vof_frac" not in F:
        qs.append(_q("vof_frac", "Kap başlangıçta yüzde kaç dolu?", "number", default=50.0, default_label="%50",
                     why="Su alttan (yerçekimi -z yönünde) bu yüksekliğe kadar doldurulur."))
    # 7) ısı
    if flow in ("internal", "external") and _thermal(st) and not any(
            k in F for k in ("wall_t", "wall_q", "heat_w", "heat_src")):
        opts = [("t", "duvar/yüzey sıcaklığı biliniyor"), ("q", "duvara verilen ısı gücü biliniyor (W)")]
        if flow == "external":
            opts.append(("solid", "parçanın içinde ısı üretiliyor (çip, ısıtıcı)"))
        dflt = "solid" if flow == "external" and fv(st, "heat_inside") else "t"
        qs.append(_q("heat_src", "Isı nereden geliyor?", "choice", options=opts, default=dflt,
                     default_label=dict(opts)[dflt]))
    hs = fv(st, "heat_src")
    if hs == "t" and "wall_t" not in F:
        qs.append(_q("wall_t", "Duvar / yüzey sıcaklığı kaç?", "quantity", units=TEMP_UNITS, unit_default="C",
                     default=60.0, default_label="60 °C"))
    if (hs in ("q", "solid")) and "heat_w" not in F and "wall_q" not in F:
        qs.append(_q("heat_w", "Ne kadar ısı veriliyor / üretiliyor?", "quantity", units=POWER_UNITS, unit_default="W",
                     default=10.0, default_label="10 W"))
    if flow == "external" and (hs == "solid" or (fv(st, "heat_inside") and "heat_w" in F and hs is None)) \
            and "material" not in F:
        qs.append(_q("material", "Parça hangi malzemeden?", "choice",
                     options=[(k, v) for k, v in SOLID_TR.items()], default="aluminum", default_label="alüminyum"))
    if _thermal(st) and "t_in" not in F and flow != "closed":
        qs.append(_q("t_in", "Akışkanın giriş (ortam) sıcaklığı kaç?", "quantity", units=TEMP_UNITS,
                     unit_default="C", default=20.0, default_label="20 °C"))
    # 8) dönme
    if fv(st, "rotating") and "rpm" not in F:
        qs.append(_q("rpm", "Dönen parça dakikada kaç devir yapıyor? [dev/dk]", "number", default=1000.0,
                     default_label="1000 dev/dk (sonuçlar devirle güçlü değişir!)"))
    # 9) hedef
    if not st["goals"] and "goal" not in dis:
        opts = [(k, v) for k, v in GOAL_TR.items()]
        dflt = {"internal": "dp", "external": "drag", "closed": "heat"}.get(flow or "internal", "pattern")
        qs.append(_q("goal", "Bu analizden ne öğrenmek istiyorsunuz?", "choice", options=opts, default=dflt,
                     default_label=GOAL_TR[dflt]))
    return qs


def _wall_dirs(st: dict) -> list[str]:
    ends = (st.get("probe") or {}).get("ends") or {}
    wd = [d for d in DIRS if d in ends]
    return wd or ["-x", "+x", "-z", "+z", "-y", "+y"]


def _to_k(v: float, unit: str | None) -> float:
    return float(v) if unit == "K" else float(v) + 273.15


def answer(st: dict, qid: str, value, unit: str | None = None, src: str = "cevap") -> dict:
    """Soru cevabını olgulara yazar."""
    st = copy.deepcopy(st)
    if qid in ("flow", "flow_conflict"):
        _set(st, "flow", value, src)
        st["dismissed"].append("flow_conflict")
        for k in ("inlet_dir", "outlet_dir"):
            if st["facts"].get(k, {}).get("src") == "geometri":
                st["facts"].pop(k)
    elif qid == "scale":
        _set(st, "scale", value, src)
    elif qid == "fluid":
        _set(st, "fluid", value, src)
        if value == "custom":
            pass
    elif qid == "custom_rho":
        _set(st, "custom_rho", float(value), src)
    elif qid == "custom_nu":
        rho = fv(st, "custom_rho", 1000.0)
        v = float(value)
        nu = v * 1e-6 if unit == "cSt" else v * 1e-3 / rho if unit == "cP" else v
        _set(st, "custom_nu", nu, src)
    elif qid == "inlet_dir":
        _set(st, "inlet_dir", value, src)
        st["facts"].pop("outlet_dir", None)
    elif qid == "inflow":
        v, u = float(value), unit or "m/s"
        for k in ("q", "vel", "dp", "fan"):
            st["facts"].pop(k, None)
        if src == "varsayıldı":
            u = "m/s"
        if u == "m/s":
            _set(st, "vel", v, src)
        elif u in ("Pa", "kPa", "bar"):
            _set(st, "dp", v * {"Pa": 1.0, "kPa": 1e3, "bar": 1e5}[u], src)
        else:
            _set(st, "q", v, src)
            _set(st, "qu", u, src)
    elif qid == "speed_ext":
        v, u = float(value), unit or "m/s"
        if src == "varsayıldı":
            u = "m/s"
        if u == "mach":
            _set(st, "mach", v, src)
        else:
            _set(st, "vel", v / 3.6 if u == "km/h" else v, src)
    elif qid == "mach":
        _set(st, "mach", float(value), src)
    elif qid == "flow_dir":
        _set(st, "flow_dir", value, src)
    elif qid == "closed_drive":
        if value == "vof":
            _set(st, "vof", True, src)
        else:
            _set(st, "natural", True, src)
    elif qid in ("hot_wall", "cold_wall"):
        d, tv = value
        walls = list(fv(st, "walls", []) or [])
        walls.append({"dir": d, "t": _to_k(tv, unit or "C"), "hot": qid == "hot_wall", "cold": qid == "cold_wall",
                      "raw": f"{tv:g} {'K' if unit == 'K' else '°C'}"})
        _set(st, "walls", walls, src)
    elif qid.startswith("wall_dir_"):
        i = int(qid.rsplit("_", 1)[1])
        walls = copy.deepcopy(fv(st, "walls", []))
        walls[i]["dir"] = value
        _set(st, "walls", walls, src)
    elif qid == "vof_frac":
        _set(st, "vof_frac", min(max(float(value) / 100.0, 0.01), 0.99), src)
    elif qid == "heat_src":
        _set(st, "heat_src", value, src)
        if value == "solid":
            _set(st, "heat_inside", True, src)
    elif qid == "wall_t":
        _set(st, "wall_t", _to_k(value, unit or "C"), src)
    elif qid == "heat_w":
        if unit == "W/m2":
            _set(st, "wall_q", float(value), src)
        else:
            _set(st, "heat_w", float(value) * (1000.0 if unit == "kW" else 1.0), src)
    elif qid == "material":
        _set(st, "material", value, src)
    elif qid == "t_in":
        _set(st, "t_in", _to_k(value, unit or "C"), src)
    elif qid == "rpm":
        _set(st, "rpm", float(value), src)
    elif qid == "goal":
        st["goals"] = [value]
    st["asked"].append(qid)
    return refresh(st)


def answer_unknown(st: dict, qid: str) -> dict:
    """'Bilmiyorum': sorunun varsayılanı 'varsayıldı' etiketiyle yazılır."""
    q = next((x for x in questions(st) if x["id"] == qid), None)
    if q is None:
        return st
    unit = q.get("unit_default")
    if qid in ("hot_wall", "cold_wall", "wall_t", "t_in"):
        unit = "C"
    if qid == "custom_nu":
        unit = "m2/s"
    if qid == "heat_w":
        unit = "W"
    if qid == "goal":
        st = copy.deepcopy(st)
        st["goals"] = [q["default"]]
        st["dismissed"].append("goal")
        return st
    return answer(st, qid, q["default"], unit, src="varsayıldı")


# =============================================================================
# karar: ayarlar + gerekçeler
# =============================================================================
def _fluid_props(st: dict, t_k: float, p: float) -> dict:
    fl = fv(st, "fluid", "air")
    if fl == "custom":
        return {"rho": fv(st, "custom_rho", 1000.0), "nu": fv(st, "custom_nu", 1e-6), "c": 1400.0, "liquid": True,
                "Pr": 7.0, "label": fv(st, "custom_name", "özel sıvı")}

    class _C:   # gas_props'un ihtiyaç duyduğu alanlar
        pass
    c = _C()
    c.fluid, c.t_in, c.p_op, c.rho = fl, t_k, p, None
    for a in ("gas_mw", "gas_cp", "gas_mu", "gas_pr"):
        setattr(c, a, None)
    g = PH.gas_props(c)
    return {"rho": g["rho"], "nu": g["nu"], "c": g["c"], "liquid": g["liquid"], "Pr": g["Pr"], "label": g["label"]}


def ready(st: dict) -> bool:
    return bool(st.get("src")) and not questions(st)


def decide(st: dict) -> dict:
    """Olgulardan form ayarları + tek satırlık gerekçeler + varsayımlar + Re/Mach tahminleri."""
    F = st["facts"]
    s: dict = {}
    reasons: list[str] = []
    assumptions: list[str] = [f"{FIELDS.get(k, (k,))[0]}: {fmt_value(k, x['v'])} ({x['note'] or 'varsayılan'})"
                              for k, x in F.items() if x["src"] == "varsayıldı" and k in FIELDS]
    for k, x in F.items():
        if x["src"] == "varsayıldı" and k not in FIELDS:
            assumptions.append(f"{k}: {x['v']}")
    flow = fv(st, "flow", "internal")
    scale = fv(st, "scale", "mm")
    sc = SCALE_M[scale]
    probe = st.get("probe") or {}
    if st.get("src"):
        s["src"] = st["src"]
        stem = re.sub(r"\.(step|stp|stl)$", "", str(st["src"]).split("/")[-1], flags=re.I)
        s["name"] = f"{stem}_asistan"
    s["flow"], s["scale"] = flow, scale
    t_in = float(fv(st, "t_in", 293.15))
    p_op = float(fv(st, "p_op", 101325.0))
    fl = fv(st, "fluid", "air")
    s["fluid"] = "water" if fl == "custom" else fl
    props = _fluid_props(st, t_in, p_op)
    if fl == "custom":
        s["rho"], s["nu"] = float(props["rho"]), float(props["nu"])
        reasons.append(f"{props['label']}: listede olmayan sıvı → su modeli, ρ = {props['rho']:g} kg/m³, "
                       f"ν = {props['nu']:.3g} m²/s ile çözülür (ısıl özellikler suyunkiler).")
    # --- karakteristik boy ve hız
    ext = [(h - l) * sc for l, h in zip(probe.get("bbox_min", [0] * 3), probe.get("bbox_max", [0.05] * 3))]
    L = max(ext) if any(ext) else 0.05
    U = 0.0
    if flow == "internal":
        inl = fv(st, "inlet_dir")
        a_in = port_area_m2(st, inl) if inl else None
        if a_in is None and probe.get("ends"):
            a_in = min(port_area_m2(st, d) or 1e9 for d in probe["ends"])
        if not a_in:
            a_in = math.pi * (0.25 * min(x for x in ext if x > 0) if any(ext) else 0.01) ** 2
        D = math.sqrt(4 * a_in / math.pi)
        L = D
        if inl:
            s["inlet_dir"] = inl
        if fv(st, "outlet_dir"):
            s["outlet_dir"] = fv(st, "outlet_dir")
        if "q" in F:
            s["bc"], s["q"], s["qu"] = "flow", float(fv(st, "q")), fv(st, "qu", "lpm")
            qv, kind = PH.parse_flow_rate(f"{s['q']:g}{s['qu']}")
            U = (qv / props["rho"] if kind == "mass" else qv) / a_in
            reasons.append(f"Giriş: debi {s['q']:g} {s['qu']} → giriş ağzında ortalama hız ≈ {U:.3g} m/s "
                           f"(ağız Ø ≈ {D * 1000:.3g} mm).")
        elif "dp" in F:
            s["bc"], s["dp"] = "dp", float(fv(st, "dp"))
            U = math.sqrt(2 * s["dp"] / props["rho"]) * 0.5
            reasons.append(f"Giriş: basınç farkı {s['dp']:g} Pa → debi sonuç olarak hesaplanır.")
        elif "vel" in F:
            s["bc"], s["vel"] = "vel", float(fv(st, "vel"))
            U = s["vel"]
        elif fv(st, "vof"):
            U = 0.0
    elif flow == "external":
        d = fv(st, "flow_dir")
        if not d:
            ax = max(range(3), key=lambda i: ext[i]) if any(ext) else 0
            d = f"+{'xyz'[ax]}"
        s["flow_dir"] = d
        ax = "xyz".index(d[1])
        L = ext[ax] if any(ext) else 0.05
        if "mach" in F or fv(st, "supersonic"):
            s["bc_ext"], s["mach"] = "mach", float(fv(st, "mach", 2.0))
            U = s["mach"] * props["c"]
        else:
            s["bc_ext"], s["vel_ext"] = "vel", float(fv(st, "vel", 10.0))
            U = s["vel_ext"]
    else:
        L = min(x for x in ext if x > 0) if any(ext) else 0.05
    re_ = U * L / props["nu"] if props["nu"] else 0.0
    ma = U / props["c"] if props["c"] and not props["liquid"] else 0.0
    est = {"U": U, "L": L, "Re": re_, "Ma": ma, "rho": props["rho"], "nu": props["nu"]}
    # --- ısı / kaldırma / iki faz
    thermal = False
    s["wall"] = "adiabatic"
    if flow == "closed":
        s["gravity_c"] = "-z"
        if fv(st, "vof"):
            frac = float(fv(st, "vof_frac", 0.5))
            lo, hi = probe.get("bbox_min", [-1, -1, -1]), probe.get("bbox_max", [1, 1, 1])
            pad = [0.01 * (h - l) for l, h in zip(lo, hi)]
            ztop = lo[2] + frac * (hi[2] - lo[2])
            s["vof"] = (f"box={lo[0] - pad[0]:.6g},{lo[1] - pad[1]:.6g},{lo[2] - pad[2]:.6g},"
                        f"{hi[0] + pad[0]:.6g},{hi[1] + pad[1]:.6g},{ztop:.6g}")
            s["fluid"] = "water"
            reasons.append(f"Kapalı kap, %{frac * 100:.0f} su: iki fazlı serbest yüzey (VOF, interFoam); yerçekimi -z.")
            est["U"] = math.sqrt(9.81 * max(ext[2] if any(ext) else 0.05, 1e-3))
        else:
            walls = fv(st, "walls", []) or []
            if fv(st, "wall_t") is not None and not walls:
                walls = [{"dir": _wall_dirs(st)[0], "t": fv(st, "wall_t")}]
            wm = ",".join(f"{w['dir']}={w['t']:.6g}" for w in walls if w.get("dir"))
            if wm:
                s["wall"], s["wall_map"] = "map", wm
            thermal = True
            temps = [w["t"] for w in walls] + [t_in]
            dT = max(temps) - min(temps) if temps else 0
            beta = 2.07e-4 if props["liquid"] else 1.0 / max(t_in, 1)
            Lc = L
            if len(walls) >= 2 and all(w.get("dir") for w in walls[:2]):
                axw = "xyz".index(walls[0]["dir"][1])
                Lc = ext[axw] or L
            ra = 9.81 * beta * dT * Lc ** 3 / (props["nu"] * props["nu"] / props["Pr"]) if dT > 0 else 0
            est["Ra"] = ra
            est["U"] = math.sqrt(max(9.81 * beta * dT * Lc, 0.0))   # kaldırma hız ölçeği
            est["Re"] = est["U"] * Lc / props["nu"]
            reasons.append(f"Kapalı hacim, sıcak/soğuk duvar: doğal taşınım (kaldırma kuvveti, yerçekimi -z), "
                           f"ΔT = {dT:.3g} K, Ra ≈ {ra:.3g}.")
            # sıcak duvar sıcaklığı başlangıç sıcaklığı olarak ortalama
            if walls and "t_in" not in F:
                t_in = sum(w["t"] for w in walls) / len(walls)
                s["t_in"] = round(t_in, 2)
    else:
        if fv(st, "wall_t") is not None and fv(st, "heat_src") != "solid":
            s["wall"], s["wall_t"] = "t", float(fv(st, "wall_t"))
            thermal = True
            reasons.append(f"Duvar sıcaklığı {s['wall_t'] - 273.15:.4g} °C sabit: enerji denklemi açılır.")
        elif fv(st, "wall_q") is not None:
            s["wall"], s["wall_q"] = "q", float(fv(st, "wall_q"))
            thermal = True
            reasons.append(f"Duvara {s['wall_q']:g} W/m² ısı akısı: enerji denklemi açılır.")
        elif fv(st, "heat_w") is not None:
            hw = float(fv(st, "heat_w"))
            if flow == "external" and (fv(st, "heat_src") == "solid" or fv(st, "heat_inside") or fv(st, "material")):
                s["solid"] = fv(st, "material", "aluminum")
                s["solid_q"] = hw
                thermal = True
                reasons.append(f"Parçanın içinde {hw:g} W ısı üretiliyor: eşlenik ısı transferi (katı "
                               f"{SOLID_TR.get(s['solid'], s['solid'])} + akışkan birlikte çözülür, "
                               "chtMultiRegionSimpleFoam).")
            else:
                area = float(probe.get("area") or 0) * sc * sc
                if flow == "internal":
                    area -= sum(port_area_m2(st, d) or 0 for d in (probe.get("ends") or {}))
                area = max(area, 1e-9)
                s["wall"], s["wall_q"] = "q", round(hw / area, 6)
                thermal = True
                reasons.append(f"{hw:g} W tüm duvara yayılı kabul edildi → ısı akısı ≈ {s['wall_q']:.4g} W/m² "
                               f"(duvar alanı ≈ {area * 1e4:.4g} cm²).")
                assumptions.append("Isı tüm duvarlara eşit dağıtıldı (yerel ısıtıcı varsa sonuç ortalamadır).")
        if thermal or abs(t_in - 293.15) > 1e-6 or abs(p_op - 101325.0) > 1e-6:
            s["t_in"], s["p_op"] = round(t_in, 2), p_op
    # --- dönen parça
    if fv(st, "rotating") and fv(st, "rpm"):
        s["rpm"] = float(fv(st, "rpm"))
        s["rot_mode"] = "mrf"
        omega = s["rpm"] * 2 * math.pi / 60
        reasons.append(f"Dönen parça {s['rpm']:g} dev/dk: dönen referans çerçevesi (MRF, kararlı ve hızlı). "
                       "Rotor-stator etkileşimi önemliyse 'AMI kayan ağ' seçilebilir.")
        tip = omega * 0.5 * L
        if tip > U:
            est["U_tip"] = tip
    # --- model
    if fv(st, "vof"):
        s["model"] = "incompressible"
    elif not props["liquid"] and (ma >= 0.7 or fv(st, "supersonic")):
        s["model"] = "highmach"
        reasons.append(f"Ma ≈ {ma:.2f} ≥ 0.7: şok dalgaları olabilir → yüksek Mach çözücüsü (rhoCentralFoam).")
    elif not props["liquid"] and ma >= 0.3:
        s["model"] = "compressible"
        reasons.append(f"Ma ≈ {ma:.2f} ≥ 0.3: yoğunluk %5'ten fazla değişir → sıkıştırılabilir ideal gaz.")
    elif thermal or s.get("solid"):
        s["model"] = "compressible"
        reasons.append("Isı transferi var: enerji denklemi için " +
                       ("sabit yoğunluklu sıvı + enerji (Boussinesq kaldırma)" if props["liquid"]
                        else "ideal gaz modeli") + " kullanılır.")
    else:
        s["model"] = "incompressible"
        if flow != "closed":
            reasons.append(f"Ma ≈ {ma:.3f} < 0.3 ve ısı yok: yoğunluk sabit kabul edilir (sıkıştırılamaz, en hızlı).")
    # --- türbülans
    rough = fv(st, "roughness")
    if s["model"] == "highmach":
        s["turb"] = "inviscid"
        reasons.append("Süpersonik akışta basınç/şok yapısını viskozite değil sıkıştırılabilirlik belirler → "
                       "viskozitesiz (Euler) çözüm.")
    elif flow == "closed" and not fv(st, "vof"):
        ra = est.get("Ra", 0)
        s["turb"] = "laminar" if ra < 1e8 else "kOmegaSST"
        reasons.append(f"Ra ≈ {ra:.2g} {'< 1e8: doğal taşınım laminer' if ra < 1e8 else '≥ 1e8: türbülanslı'} → "
                       f"{TURB_TR[s['turb']]}.")
    elif fv(st, "vof"):
        s["turb"] = "laminar"
        reasons.append("Kap içi serbest yüzey, düşük hız: laminer.")
    else:
        lim_lo, lim_hi = (2000, 4000) if flow == "internal" else (1000, 1000)
        if re_ < lim_lo:
            s["turb"] = "laminar"
            reasons.append(f"Re ≈ {_th(re_)} < {lim_lo}: akış laminer → laminer model (daha doğru ve hızlı).")
        else:
            s["turb"] = "kEpsilon" if rough else "kOmegaSST"
            extra = " (geçiş bölgesi: sonuç belirsizliği daha yüksek)" if re_ <= lim_hi and flow == "internal" else ""
            reasons.append(f"Re ≈ {_th(re_)}: akış türbülanslı{extra} → "
                           + ("k-ε (pürüzlü duvar fonksiyonuyla tutarlı)." if rough else
                              "k-ω SST (ayrılmalı akışlarda güvenilir)."))
    if rough is not None and flow == "internal" and s["turb"] not in ("laminar", "inviscid"):
        s["roughness"] = float(rough)
        if rough:
            reasons.append(f"Boru pürüzü ks = {rough:g} mm ({F['roughness']['note']}): sürtünme kaybına eklenir.")
    # --- zamana bağlı
    trans = bool(fv(st, "transient")) or "vortex" in st["goals"]
    if trans and s["model"] != "highmach" and not s.get("solid"):
        s["transient"] = True
        reasons.append("Zamana bağlı davranış istendi (girdap / salınım): zamana bağlı çözüm (daha uzun sürer).")
    elif flow == "external" and 47 < re_ < 2e5 and s["model"] != "highmach" and not s.get("solid"):
        reasons.append("Not: bu Re aralığında küt cisimlerde girdap kopması olur; salınımı görmek isterseniz "
                       "'zamana bağlı' açılabilir. Ortalama kuvvet için kararlı çözüm yeterli kabul edildi.")
    if fv(st, "quasi_2d") and flow == "external":
        s["quasi_2d"] = True
        reasons.append("2B kesit istendi: yarı-2B dilim (hücre sayısı ~10 kat az).")
    # --- kalite / iterasyon
    s["quality"] = fv(st, "quality", "medium")
    iters = 500
    if thermal:
        iters = 1500
    if s.get("solid"):
        iters = 2500
    if flow == "closed" and not fv(st, "vof"):
        iters = 2000
    if s["quality"] == "fast":
        iters = max(300, iters // 2)
    s["iters"] = iters
    reasons.append(f"Ağ kalitesi '{QUAL_TR[s['quality']]}'"
                   + {"fast": " (ön fikir; nihai sayı için orta/ince)", "medium": " (tasarım kararı için dengeli)",
                      "fine": " (nihai doğrulama, uzun sürer)"}[s["quality"]] + f", {iters} iterasyon.")
    est["minutes"] = estimate_minutes(s, probe)
    return {"settings": s, "reasons": reasons, "assumptions": assumptions, "estimates": est,
            "notes": list(st.get("notes", [])), "goals": list(st.get("goals", []))}


def estimate_minutes(s: dict, probe: dict) -> float:
    """Kaba süre tahmini [dk] (CPU, otomatik çekirdek): yalnızca kullanıcıya fikir vermek için."""
    base = {"fast": 2.0, "medium": 6.0, "fine": 20.0}[s.get("quality", "medium")]
    k = s.get("iters", 500) / 500
    if s.get("transient") or s.get("model") == "highmach" or s.get("vof"):
        k *= 3
    if s.get("flow") == "external":
        k *= 1.5
    if s.get("solid"):
        k *= 2
    if s.get("quasi_2d"):
        k *= 0.3
    return round(base * k, 1)


# =============================================================================
# ayarlar -> CLI argümanları (form mantığının aynası)
# =============================================================================
def to_args(s: dict) -> list[str]:
    flow = s.get("flow", "internal")
    a = ["--flow", flow, "--fluid", s.get("fluid", "air"), "--quality", s.get("quality", "medium"),
         "--turb", s.get("turb", "kOmegaSST"), "--iter", str(int(s.get("iters", 500))),
         "--scale", f"{SCALE_M[s.get('scale', 'mm')]:g}"]
    if s.get("model", "incompressible") != "incompressible":
        a += ["--model", s["model"]]
    if flow == "external":
        a.append(f"--flow-dir={s.get('flow_dir', '+x')}")
        if s.get("bc_ext") == "mach":
            a += ["--mach", f"{s['mach']:g}"]
        else:
            a += ["--vel", f"{s.get('vel_ext', 10.0):g}"]
        if s.get("quasi_2d"):
            a.append("--quasi-2d")
    elif flow == "internal":
        if s.get("inlet_dir"):
            a.append(f"--inlet-dir={s['inlet_dir']}")
        if s.get("outlet_dir"):
            a.append(f"--outlet-dir={s['outlet_dir']}")
        bc = s.get("bc", "vel")
        if bc == "flow":
            a += ["--flow-rate", f"{s['q']:g}{s.get('qu', 'lpm')}"]
        elif bc == "dp":
            a += ["--dp", f"{s['dp']:g}"]
        elif not s.get("vof"):
            a += ["--vel", f"{s.get('vel', 2.0):g}"]
    else:
        a += ["--gravity", s.get("gravity_c", "-z")]
    wall = s.get("wall", "adiabatic")
    if wall == "t":
        a += ["--wall-t", f"{s['wall_t']:g}"]
    elif wall == "q":
        a += ["--wall-q", f"{s['wall_q']:g}"]
    elif wall == "map":
        a += ["--wall-t", s["wall_map"]]
    if "t_in" in s or "p_op" in s:
        a += ["--t-in", f"{s.get('t_in', 293.15):g}", "--p-op", f"{s.get('p_op', 101325.0):g}"]
    if s.get("transient"):
        a.append("--transient")
    if s.get("rpm"):
        a += ["--rpm", f"{s['rpm']:g}"]
        if s.get("rot_mode", "mrf") != "mrf":
            a += ["--rot-mode", s["rot_mode"]]
    if s.get("roughness"):
        a += ["--roughness", f"{s['roughness']:g}"]
    if s.get("vof"):
        a += ["--vof", s["vof"]]
        if flow == "internal":
            a += ["--gravity", "-z"]
    if s.get("solid"):
        a += ["--solid", s["solid"], "--solid-q", f"{s.get('solid_q', 0.0):g}"]
    if s.get("rho"):
        a += ["--rho", f"{s['rho']:g}"]
    if s.get("nu"):
        a += ["--nu", f"{s['nu']:g}"]
    return a


# =============================================================================
# karşılaştırma (elle ayarları koruyan onay ekranı)
# =============================================================================
def diff_rows(current: dict, proposal: dict, origin: dict) -> list[dict]:
    """current: formdaki değerler; proposal: asistan ayarları; origin: alan -> 'elle'|'hazır ayar'|'asistan'|
    'varsayılan'. Yalnızca farklı olan alanlar döner. 'elle' ve 'hazır ayar' alanları varsayılan SEÇİLMEZ."""
    rows = []
    for k, pv in proposal.items():
        if k not in FIELDS:
            continue
        cv = current.get(k, FIELDS[k][1])
        same = (abs(float(cv) - float(pv)) <= 1e-9 * max(1.0, abs(float(pv)))
                if isinstance(pv, (int, float)) and not isinstance(pv, bool) and isinstance(cv, (int, float))
                and not isinstance(cv, bool) else cv == pv)
        if same:
            continue
        org = origin.get(k, "varsayılan")
        rows.append({"field": k, "label": FIELDS[k][0], "current": fmt_value(k, cv), "proposed": fmt_value(k, pv),
                     "origin": org, "manual": org in ("elle", "hazır ayar"),
                     "apply": org not in ("elle", "hazır ayar"), "value": pv})
    return rows


def conflict_warnings(current: dict, proposal: dict, origin: dict) -> list[str]:
    """Kullanıcının elle seçtiği değer fiziksel olarak sorunluysa uyarı (yine de değiştirilmez)."""
    w = []
    if origin.get("model") in ("elle", "hazır ayar"):
        cm, pm = current.get("model"), proposal.get("model")
        if cm == "incompressible" and pm in ("compressible", "highmach"):
            w.append("Elle seçtiğiniz 'sıkıştırılamaz' model bu akış için uygun olmayabilir (Mach ≥ 0.3 veya ısı "
                     "transferi var). Değiştirmek için ilgili satırı işaretleyin.")
    if origin.get("turb") in ("elle", "hazır ayar"):
        ct, pt = current.get("turb"), proposal.get("turb")
        if ct == "laminar" and pt in ("kOmegaSST", "kEpsilon"):
            w.append("Elle seçtiğiniz laminer model bu Reynolds sayısında türbülansı hesaba katmaz (kayıp düşük çıkar).")
        if ct in ("kOmegaSST", "kEpsilon") and pt == "laminar":
            w.append("Akış laminer görünüyor; türbülans modeli kaybı fazla tahmin edebilir.")
    if origin.get("flow") in ("elle", "hazır ayar") and current.get("flow") != proposal.get("flow"):
        w.append(f"Akış tipi formda '{fmt_value('flow', current.get('flow'))}'; asistan "
                 f"'{fmt_value('flow', proposal.get('flow'))}' öneriyor. Yanlış tip analizi tamamen geçersiz kılar.")
    return w


# =============================================================================
# özet ("Anladım: ...")
# =============================================================================
def understood(st: dict) -> list[tuple[str, str, str]]:
    rows = []
    F = st["facts"]
    lbl = {"flow": "Akış", "fluid": "Akışkan", "scale": "Birim", "q": "Debi", "vel": "Hız", "dp": "Basınç farkı",
           "mach": "Mach", "t_in": "Giriş sıcaklığı", "wall_t": "Duvar sıcaklığı", "wall_q": "Isı akısı",
           "heat_w": "Isı gücü", "rpm": "Devir", "inlet_dir": "Giriş ağzı", "outlet_dir": "Çıkış ağız(lar)ı",
           "flow_dir": "Akış yönü", "material": "Malzeme", "vof_frac": "Doluluk", "roughness": "Pürüz",
           "quality": "Kalite", "p_op": "Sistem basıncı"}
    for k, name in lbl.items():
        if k not in F:
            continue
        v = F[k]["v"]
        if k == "q":
            val = f"{v:g} {fv(st, 'qu', 'lpm')}"
        elif k == "vel":
            val = f"{v:.4g} m/s"
        elif k in ("dp", "p_op"):
            val = f"{v:,.0f} Pa"
        elif k in ("t_in", "wall_t"):
            val = f"{v - 273.15:.4g} °C"
        elif k == "heat_w":
            val = f"{v:g} W"
        elif k == "wall_q":
            val = f"{v:g} W/m²"
        elif k == "rpm":
            val = f"{v:g} dev/dk"
        elif k == "vof_frac":
            val = f"%{v * 100:.0f}"
        elif k == "roughness":
            val = f"{v:g} mm"
        elif k == "fluid" and v == "custom":
            val = fv(st, "custom_name", "özel sıvı")
        elif k in ("inlet_dir", "flow_dir"):
            val = DIR_TR.get(v, v)
        elif k == "material":
            val = SOLID_TR.get(v, v)
        else:
            val = fmt_value(k, v)
        rows.append((name, val, SRC_TR.get(F[k]["src"], F[k]["src"])))
    for w in fv(st, "walls", []) or []:
        rows.append(("Duvar" + (" (sıcak)" if w.get("hot") else " (soğuk)" if w.get("cold") else ""),
                     f"{DIR_TR.get(w.get('dir'), '?')} · {w['t'] - 273.15:.4g} °C", SRC_TR[F["walls"]["src"]]))
    for flag, name in (("rotating", "Dönen parça"), ("vof", "Serbest yüzey (iki faz)"), ("natural", "Doğal taşınım"),
                       ("transient", "Zamana bağlı"), ("heat_inside", "Parça içinde ısı üretimi")):
        if fv(st, flag):
            rows.append((name, "evet", SRC_TR.get(F[flag]["src"], "")))
    if st["goals"]:
        rows.append(("Hedef", ", ".join(GOAL_TR[g] for g in st["goals"]), "yazdığınızdan"))
    return rows


# =============================================================================
# hata ve sonuç yorumu (düz dil)
# =============================================================================
ERROR_PLAIN = {
    "UNIT_SANITY_CHECK": ("Parçanın boyu bu birimle mantıksız görünüyor; dosyanın birimi yanlış seçilmiş olabilir.",
                          "scale"),
    "PORT_NOT_FOUND": ("Belirtilen yönde düz bir giriş/çıkış ağzı bulamadım.", "inlet_dir"),
    "NEED_PORTS": ("Giriş ve çıkış ağızlarını ayırt edemedim. İç akış için STEP dosyası gerekir.", "flow"),
    "PORT_CONFLICT": ("Giriş ve çıkış aynı ağzı gösteriyor.", "inlet_dir"),
    "NOT_WATERTIGHT": ("Parçanın yüzeyinde açıklık var (kapalı katı değil). CAD'de 'katı (solid)' olarak kaydedin.",
                       None),
    "NOT_SOLID": ("Dosyada kapalı katı yok (yalnızca yüzey). CAD'de katı model olarak dışa aktarın.", None),
    "MULTI_SOLID": ("Dosyada birbirinden ayrı birden çok parça var. CAD'de tek gövdede birleştirin.", None),
    "LOCATION_FAIL": ("Akışkan bölgesinin içini bulamadım; parça çok ince veya karmaşık olabilir.", None),
    "NO_OPENING": ("İçi boş parçada düz kesilmiş ağız bulamadım. Parça zaten akışkan hacmiyse sorun yok.", "flow"),
    "NO_CAVITY": ("Ağızlar kapatıldı ama içeride kapalı boşluk oluşmadı; parçada başka açık delik olabilir.", None),
    "BAD_OPTION": ("Seçenekler birbiriyle çelişiyor.", None),
    "MESH_LEAK": ("Ağ parçanın dışına taştı (yüzeyde ince açıklık olabilir).", None),
    "BAD_MESH": ("Ağ kalitesi düşük; çok küçük detaylar sorun çıkarıyor. 'Sadeleştirme: Tam' deneyin.", None),
    "DIVERGED": ("Çözüm ıraksadı (sayılar kararsızlaştı). Genelde aşırı hız/ısı veya kaba ağdan olur.", None),
    "TIMEOUT": ("İşlem süre sınırını aştı. Daha hızlı kalite seçin veya süreyi artırın.", None),
    "BUSY": ("Başka bir analiz çalışıyor; bitmesini bekleyin.", None),
    "INTERRUPTED": ("Analiz durduruldu.", None),
    "PATCH_MISSING": ("Ağda beklenen bir yüzey (giriş/çıkış) oluşmadı.", "inlet_dir"),
}


def parse_digest(lines: list[str]) -> dict | None:
    """Log satırlarından ERROR_DIGEST alanları."""
    txt = "\n".join(lines)
    if "ERROR_DIGEST" not in txt:
        return None
    d = {}
    for key in ("STAGE", "CASE", "REASON", "LAST_LINES", "FIX_HINT"):
        m = re.search(rf"^{key}\s*:\s*(.*)$", txt, re.M)
        d[key.lower()] = m.group(1).strip() if m else ""
    m = re.match(r"([A-Z_]+):\s*(.*)", d.get("reason", ""))
    d["code"], d["detail"] = (m.group(1), m.group(2)) if m else ("", d.get("reason", ""))
    return d


def explain_error(code: str, detail: str = "", hint: str = "") -> dict:
    plain, ask = ERROR_PLAIN.get(code, ("Analiz bir hatayla durdu.", None))
    return {"plain": plain, "detail": detail, "hint": hint, "ask": ask}


WARN_PLAIN = {
    "CONVERGENCE": "Çözüm tam oturmadı; sonuç birkaç yüzde oynayabilir.",
    "MASS_BALANCE": "Giren ve çıkan debi tam tutmuyor; ağ kaba olabilir.",
    "BACKFLOW": "Çıkışta ters akış var; çıkış kanalı kısa olabilir (≥ 5 çap düz uzantı önerilir).",
    "YPLUS": "Duvar yakınındaki ağ seçilen duvar modeline tam uymuyor; sürtünme kaybı biraz sapabilir.",
    "MACH": "Hız sıkıştırılabilirlik sınırını aşıyor; sıkıştırılabilir model gerekir.",
    "STEADY_STATE": "Akış kendiliğinden salınıyor; zamana bağlı çözüm daha doğru olur.",
    "END_TIME": "Benzetim süresi kısa kaldı; ortalama henüz oturmamış olabilir.",
    "ENERGY_BALANCE": "Isı dengesi tutmuyor; daha uzun çözüm gerekir.",
    "LAMINAR_RE": "Reynolds sayısı laminer model için yüksek; türbülans modeli gerekir.",
    "CAVITATION": "Basınç buhar basıncına yaklaşıyor: kavitasyon (kabarcık) riski var.",
    "CHT_BALANCE": "Katının ısıl dengesi henüz oturmadı; daha uzun çözüm gerekir.",
}


def _fmt(v, digits=4):
    if v is None:
        return "—"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return str(v)
    if v != 0 and (abs(v) >= 1e6 or abs(v) < 1e-3):
        return f"{v:.3e}"
    return f"{v:,.{digits}g}".replace(",", " ")


def interpret(summary: dict, goals: list[str] | None = None) -> dict:
    """Sonuç özetini (summary.json) düz Türkçeye çevirir: cevap cümleleri, güven, sorunlar, sonraki adımlar."""
    m, stt = summary.get("metrics", {}), summary.get("settings", {})
    goals = list(goals or [])
    flow = stt.get("flow", "internal")
    if not goals:
        goals = {"internal": ["dp"], "external": ["drag"], "closed": ["heat"]}.get(flow, ["dp"])
    ans: list[str] = []
    if "dp" in goals and m.get("delta_p_total_pa") is not None:
        dp = float(m["delta_p_total_pa"])
        ans.append(f"Basınç kaybı (toplam) **{_fmt(dp)} Pa** ≈ {_fmt(dp / 1000, 3)} kPa ≈ {_fmt(dp / 1e5, 3)} bar"
                   + (f"; geçen debi {_fmt(m.get('flow_lpm'))} L/dk." if m.get("flow_lpm") is not None else "."))
        if m.get("flow_lpm") and dp > 0:
            q = float(m["flow_lpm"]) / 60000.0
            ans.append(f"Bu kaybı yenmek için gereken hidrolik güç ≈ {_fmt(dp * q, 3)} W (pompa/fan verimi hariç).")
    if ("flow" in goals or stt.get("bc_detail", "").startswith(("dp", "fan"))) and m.get("flow_lpm") is not None \
            and "dp" not in goals:
        ans.append(f"Geçen debi **{_fmt(m['flow_lpm'])} L/dk** ({_fmt(float(m['flow_lpm']) * 0.06, 3)} m³/saat).")
    if "split" in goals or len(m.get("outlets") or []) > 1:
        outs = m.get("outlets") or []
        if len(outs) > 1:
            parts = ", ".join(f"{o['name']} %{o['share_pct']:.1f}" for o in outs)
            spread = max(o["share_pct"] for o in outs) - min(o["share_pct"] for o in outs)
            ans.append(f"Debi dağılımı: {parts} → " + ("dengeli (fark < %5)." if spread < 5 else
                                                        f"dengesiz (en büyük fark %{spread:.1f})."))
    if "drag" in goals and m.get("cd") is not None:
        ans.append(f"Sürükleme kuvveti **{_fmt(m.get('fd_n'))} N**, sürükleme katsayısı Cd = {_fmt(m['cd'], 3)}.")
    if "lift" in goals and m.get("cl") is not None:
        ans.append(f"Kaldırma katsayısı Cl = {_fmt(m['cl'], 3)}" +
                   (f", kuvvet {_fmt(m.get('fl_n'))} N." if m.get("fl_n") is not None else "."))
    if ("temp" in goals or "heat" in goals) and m.get("t_out_k") is not None:
        ans.append(f"Çıkış sıcaklığı **{_fmt(float(m['t_out_k']) - 273.15)} °C** (ΔT {_fmt(m.get('dt_k'), 3)} K).")
    if m.get("solid_t_max_k") is not None:
        ans.append(f"Parçanın en sıcak noktası **{_fmt(float(m['solid_t_max_k']) - 273.15)} °C**, ortalaması "
                   f"{_fmt(float(m.get('solid_t_avg_k') or 0) - 273.15)} °C.")
    if ("heat" in goals or flow == "closed") and m.get("nusselt") is not None:
        ans.append(f"Isı transferi: Nusselt = {_fmt(m['nusselt'], 4)}" +
                   (f", net duvar ısısı {_fmt(m.get('heat_w'))} W." if m.get("heat_w") is not None else "."))
    elif "heat" in goals and m.get("heat_w") is not None:
        ans.append(f"Duvardan akışkana geçen ısı **{_fmt(m['heat_w'])} W**.")
    if "torque" in goals and m.get("torque_nm") is not None:
        ans.append(f"Rotor torku **{_fmt(m['torque_nm'])} N·m**, mil gücü {_fmt(m.get('shaft_power_w'))} W.")
    if m.get("strouhal") is not None:
        ans.append(f"Girdap kopma frekansı: Strouhal = {_fmt(m['strouhal'], 3)}.")
    if "cavitation" in goals or m.get("p_min_abs_pa") is not None:
        if m.get("p_min_abs_pa") is not None and m.get("p_vapor_pa") is not None:
            risk = float(m["p_min_abs_pa"]) < 1.2 * float(m["p_vapor_pa"])
            ans.append(f"En düşük basınç {_fmt(m['p_min_abs_pa'])} Pa (buhar basıncı {_fmt(m['p_vapor_pa'])} Pa) → "
                       + ("kavitasyon riski VAR." if risk else "kavitasyon riski yok."))
    if m.get("liquid_volume_m3") is not None:
        ans.append(f"Sıvı hacmi {_fmt(float(m['liquid_volume_m3']) * 1e6)} cm³ (değişim "
                   f"%{_fmt(m.get('liquid_volume_change_pct'), 3)}).")
    if not ans:
        ans.append("Analiz tamamlandı; ayrıntılı sayılar aşağıdaki metrik kartlarında ve raporda.")
    conf = summary.get("confidence") or {}
    sc = conf.get("score")
    if sc is None:
        ctext = "Güven puanı hesaplanmadı."
    elif sc >= 80:
        ctext = f"Sonuç güvenilir (güven {sc}/100): tasarım kararı için kullanılabilir."
    elif sc >= 60:
        ctext = f"Sonuç makul (güven {sc}/100): eğilimler doğru, mutlak değerde birkaç–on yüzde sapma olabilir."
    else:
        ctext = f"Sonuç zayıf (güven {sc}/100): yalnızca kaba fikir verir; aşağıdaki önerileri uygulayın."
    issues = []
    for w in summary.get("warnings") or []:
        code = w.split(":")[0].strip()
        issues.append(WARN_PLAIN.get(code, w))
    nxt = []
    codes = {w.split(":")[0].strip() for w in summary.get("warnings") or []}
    if "CONVERGENCE" in codes or "CHT_BALANCE" in codes or "ENERGY_BALANCE" in codes:
        nxt.append(("Daha uzun çöz (iterasyon ×2)", {"iters": int(stt.get("iterations") or stt.get("iters") or 500) * 2}))
    if "STEADY_STATE" in codes:
        nxt.append(("Zamana bağlı çözümle tekrarla", {"transient": True}))
    if "LAMINAR_RE" in codes:
        nxt.append(("Türbülans modeliyle tekrarla", {"turb": "kOmegaSST"}))
    if stt.get("quality") in ("fast", "medium"):
        nxt.append(("Daha kesin sonuç: ince ağla tekrarla",
                    {"quality": "fine" if stt.get("quality") == "medium" else "medium"}))
    return {"answer": ans, "confidence": ctext, "issues": issues, "next": nxt}
