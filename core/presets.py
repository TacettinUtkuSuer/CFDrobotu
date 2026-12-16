"""Hazır ayarlar (--preset): uygulama türüne göre akıllı varsayılanlar.

Ön ayar yalnızca argparse VARSAYILANLARINI değiştirir: komut satırında açıkça verilen her bayrak ön ayarı ezer.
Sınır koşulu (--vel / --flow-rate / --dp / --fan-curve / --mach) bilinçli olarak ön ayara konmaz.
Anahtarlar argparse 'dest' adlarıdır.
"""
from __future__ import annotations

PRESETS: dict[str, dict] = {
    "hava-kanali": {
        "desc": "HVAC / hava kanalı: iç akış, hava, kOmegaSST, medium",
        "set": {"flow": "internal", "fluid": "air", "turb": "kOmegaSST", "quality": "medium", "iters": 800},
        "bc": "--vel 5 veya --flow-rate 500m3/h"},
    "su-borusu": {
        "desc": "Su tesisatı: iç akış, su, kEpsilon + çelik pürüzü 0.045 mm",
        "set": {"flow": "internal", "fluid": "water", "turb": "kEpsilon", "roughness": 0.045, "quality": "medium",
                "iters": 800},
        "bc": "--flow-rate 30lpm"},
    "fan": {
        "desc": "Fan / pompa kanalı: fan eğrisi veya dönen bölge (MRF), kOmegaSST, 1000 iter",
        "set": {"flow": "internal", "turb": "kOmegaSST", "iters": 1000, "quality": "medium"},
        "bc": "--fan-curve '0:300,20:200,40:0'  veya  --vel 3 --rpm 3000"},
    "supersonik-lule": {
        "desc": "Süpersonik lüle / jet: highmach (rhoCentralFoam), viskozitesiz, maxCo 0.3",
        "set": {"flow": "internal", "model": "highmach", "turb": "inviscid", "max_co": 0.3, "quality": "medium"},
        "bc": "--dp 190000 --p-op 20000 (giriş toplam basıncı = p_op + dp)"},
    "elektronik-sogutma": {
        "desc": "Elektronik soğutma: sıkıştırılabilir hava + enerji, duvar ısı akısı, 1500 iter",
        "set": {"flow": "internal", "fluid": "air", "model": "compressible", "turb": "kOmegaSST", "iters": 1500,
                "quality": "medium"},
        "bc": "--vel 2 --wall-q 500"},
    "dis-aero": {
        "desc": "Dış aerodinamik: rüzgâr tüneli, kOmegaSST, 800 iter",
        "set": {"flow": "external", "turb": "kOmegaSST", "iters": 800, "quality": "medium"},
        "bc": "--vel 30"},
    "girdap": {
        "desc": "Girdap kopması (silindir/kanat kesiti): dış akış, yarı-2B, zamana bağlı, laminer",
        "set": {"flow": "external", "transient": True, "quasi_2d": True, "turb": "laminar", "quality": "medium"},
        "bc": "--vel 0.15 (Re ~100)"},
    "isi-esanjoru": {
        "desc": "Isı eşanjörü kanalı: su, enerji denklemi, sabit duvar sıcaklığı, 1500 iter",
        "set": {"flow": "internal", "fluid": "water", "model": "compressible", "turb": "kOmegaSST", "iters": 1500,
                "quality": "medium"},
        "bc": "--flow-rate 10lpm --wall-t 350"},
}


def names() -> list[str]:
    return list(PRESETS)


def apply(parser_or_sub, name: str) -> dict:
    """Alt ayrıştırıcının varsayılanlarını ön ayarla değiştirir; uygulanan sözlüğü döndürür."""
    pre = PRESETS[name]["set"]
    known = {a.dest for a in parser_or_sub._actions}
    vals = {k: v for k, v in pre.items() if k in known}
    parser_or_sub.set_defaults(**vals)
    return vals


def listing() -> str:
    w = max(len(n) for n in PRESETS)
    rows = [f"  {n:<{w}}  {p['desc']}\n  {'':<{w}}  örnek sınır koşulu: {p['bc']}" for n, p in PRESETS.items()]
    return "Hazır ayarlar (--preset <ad>; açık bayraklar ön ayarı ezer):\n" + "\n".join(rows)
