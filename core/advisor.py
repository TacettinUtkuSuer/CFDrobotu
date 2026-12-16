"""Otomatik model danışmanı: Re / Mach / geometri / ağ / sonuç ölçütlerinden [TAVSİYE] satırları üretir.

Saf fonksiyonlar (OpenFOAM gerekmez). pre_advice ön uçuşta (şeffaflık kutusundan sonra), post_advice sonuçta çağrılır.
Tavsiyeler bilgi amaçlıdır; hiçbir ayarı kendiliğinden değiştirmez (tam şeffaflık).
"""
from __future__ import annotations

from core import physics as PH


def _aspect_perp(meta: dict) -> tuple[float, int] | None:
    """Dış akışta akışa dik en uzun / en kısa boyut oranı ve uzun eksen (yarı-2B adayı)."""
    lo, hi, fd = meta.get("bbox_min"), meta.get("bbox_max"), meta.get("flow_dir")
    if not (lo and hi and fd):
        return None
    ax = max(range(3), key=lambda i: abs(fd[i]))
    perp = [i for i in range(3) if i != ax]
    ext = {i: hi[i] - lo[i] for i in perp}
    a, b = max(perp, key=ext.get), min(perp, key=ext.get)
    if ext[b] <= 0:
        return None
    return ext[a] / ext[b], a


def pre_advice(cfg, meta: dict, prof: dict, re_: float, plan: dict | None = None) -> list[str]:
    adv = []
    turb = cfg.turb
    model = prof.get("model", "incompressible")
    mach = prof.get("mach") or 0.0
    ext = cfg.flow == "external"
    # --- türbülans rejimi
    if not ext:
        if re_ < 2000 and turb not in ("laminar", "inviscid"):
            adv.append(f"Re = {re_:,.0f} < 2000 (iç akış): akış laminer; --turb laminar daha doğru ve hızlı.")
        elif re_ > 4000 and turb == "laminar":
            adv.append(f"Re = {re_:,.0f} > 4000: akış türbülanslı; --turb kOmegaSST önerilir.")
        elif 2000 <= re_ <= 4000:
            adv.append(f"Re = {re_:,.0f} geçiş bölgesinde (2000-4000): laminer ve kOmegaSST ile iki çözüm alıp "
                       "aralığı raporlayın.")
    else:
        if re_ < 1000 and turb not in ("laminar", "inviscid"):
            adv.append(f"Re = {re_:,.0f} < 1000 (dış akış): --turb laminar önerilir.")
        if 1e4 <= re_ <= 3e5 and turb not in ("laminar", "inviscid") and model != "highmach":
            adv.append(f"Re = {re_:,.0f} alt-kritik bölgede: küt cisimlerde RANS ayrılmayı geciktirir ve Cd'yi düşük "
                       "verir (küre: ~0.22 / deney 0.47); akım çizgili gövdelerde sorun yoktur.")
        if 47 <= re_ <= 2e5 and not cfg.transient and model != "highmach":
            adv.append("Küt cisim + Re > 47: girdap kopması (Kármán) olası; kararlı çözüm salınım yapabilir. "
                       "Strouhal / Cl için --transient kullanın.")
        asp = _aspect_perp(meta)
        if asp and asp[0] >= 4 and not cfg.quasi2d:
            adv.append(f"Cisim akışa dik eksende {asp[0]:.1f}:1 uzun (silindir / kanat kesiti): --quasi-2d ile hücre "
                       "sayısı ~10 kat azalır.")
    # --- sıkıştırılabilirlik
    if model == "incompressible" and cfg.fluid != "water" and mach > 0.3:
        adv.append(f"Ma ~ {mach:.2f} > 0.3: yoğunluk değişimi > %5; --model compressible (veya auto) kullanın.")
    if model == "compressible" and mach > 0.8:
        adv.append(f"Ma ~ {mach:.2f} > 0.8: transonik; şok yakalama için --model highmach önerilir.")
    if model == "highmach" and mach < 0.5:
        adv.append(f"Ma ~ {mach:.2f} < 0.5: rhoCentralFoam düşük Mach'ta çok küçük zaman adımı ister; "
                   "--model compressible daha verimli.")
    if model == "compressible" and mach < 0.1 and not PH.thermal_requested(cfg) and not cfg.transient \
            and not getattr(cfg, "gravity", "") and cfg.fluid != "water":
        adv.append(f"Ma ~ {mach:.2f} ve ısı transferi yok: sıkıştırılamaz model aynı sonucu daha hızlı verir.")
    # --- duvar modeli
    if turb == "kEpsilon" and not getattr(cfg, "roughness", None):
        adv.append("kEpsilon y+ > 30 duvar fonksiyonu ister; ayrılmalı akışlarda kOmegaSST daha güvenilir.")
    if getattr(cfg, "roughness", None) and turb == "kOmegaSST":
        adv.append("Pürüzlü duvar: kOmegaSST omega duvar fonksiyonu pürüzü görmez (sürtünme düşük çıkabilir); "
                   "--turb kEpsilon pürüz duvar fonksiyonuyla tutarlıdır (doğrulama: pipe_rough).")
    # --- ağ / kalite
    if cfg.quality == "fast":
        adv.append("Kalite 'fast' ön tasarım içindir; nihai sayı için --quality medium/fine veya --mesh-study.")
    if plan and plan.get("estimate", 0) > 3e6:
        adv.append(f"Tahmini ~{plan['estimate'] / 1e6:.1f}M hücre: CPU'da uzun sürer; önce --quality fast ile "
                   "deneyin veya --quasi-2d / simetri düşünün.")
    if cfg.transient and not ext and not cfg.end_time and model != "highmach":
        adv.append("İç akış zamana bağlı: ortalamanın oturması için --end-time >= 4 geçiş süresi verin.")
    return adv


def post_advice(m: dict, warnings: list[str], cfg) -> list[str]:
    adv = []
    codes = {w.split(":")[0] for w in warnings}
    yp = m.get("y_plus_avg")
    if yp is not None and cfg.turb not in ("laminar", "inviscid"):
        if yp < 5 and cfg.turb == "kEpsilon":
            adv.append(f"y+ = {yp:.1f} < 5: kEpsilon yerine düşük-Re uyumlu kOmegaSST kullanın.")
        elif 5 < yp < 30:
            adv.append(f"y+ = {yp:.1f} tampon bölgede: ağı inceltin (fine) veya kabalaştırın (y+ > 30) — iki çözümün "
                       "farkı belirsizliği gösterir.")
    if "CONVERGENCE" in codes and not m.get("transient") and cfg.flow == "external":
        adv.append("Kararlı çözüm yakınsamadı: akış fiziksel olarak salınımlı olabilir (girdap kopması); --transient deneyin.")
    if "CONVERGENCE" in codes and cfg.flow == "internal":
        adv.append("Yakınsama zayıf: --iter 1000+ veya çıkış kanalını uzatın (geri akış varsa).")
    if "BACKFLOW" in codes:
        adv.append("Çıkışta ters akış: geometriye >= 5 Dh düz çıkış uzantısı ekleyin.")
    if "MASS_BALANCE" in codes and m.get("mesh_cells", 0) < 50000:
        adv.append("Kütle hatası + az hücre: --quality medium/fine ile yeniden çözün.")
    if "CAVITATION" in codes:
        adv.append("Kavitasyon riski: sistem basıncını (--p-op) yükseltin, keskin köşeleri yuvarlatın veya giriş "
                   "hızını düşürün; buhar oluşumu bölgesinde tek fazlı sonuç güvenilmezdir.")
    if "CHT_BALANCE" in codes:
        adv.append("Katı ısıl zaman sabiti uzundur: --iter 3000+ verin veya --resume ile devam edin.")
    if m.get("liquid_volume_change_pct") is not None and abs(m["liquid_volume_change_pct"]) > 1:
        adv.append(f"VOF sıvı hacmi %{m['liquid_volume_change_pct']:.2f} değişti: maxCo'yu düşürün (--max-co 0.3) "
                   "veya ağı inceltin.")
    if m.get("solid_t_max_k") is not None and m.get("solid_t_max_k") - float(getattr(cfg, "t_in", 293.15)) > 80:
        adv.append("Katı sıcaklığı > 80 K yükseldi: soğutma yetersiz; malzeme/kanatçık ya da akış hızını gözden geçirin "
                   "(sabit özellik varsayımı büyük ΔT'de kabadır).")
    return adv
