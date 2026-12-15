# 02 — CFD RUNNER (komut sablonlari)

Windows: `cfd.bat ...`  |  Docker ici / Linux: `python cfd_tool.py ...`  |  Yol: proje kokune gore.

## run — tekli analiz (varsayilan kalite: medium)
```
cfd.bat run <dosya.step|klasor> --vel <m/s> [--flow internal|external] [--flow-dir +x] [--fluid air|water]
        [--rho R] [--nu NU] [--scale 0.001] [--force-scale] [--quality fast|medium|fine]
        [--turb kOmegaSST|kEpsilon|laminar] [--iter 500] [--cores auto] [--timeout 300]
        [--inlet-dir -x] [--outlet-dir +x|+y,-y] [--name ad] [--dry-run] [--force] [--wait sn]
        [--extract-fluid auto|on|off] [--preview-out onizleme.npz]
```
- `--dry-run`: ~2 sn on kontrol (kapali kati, birim, yamalar, locationInMesh, OpenFOAM) -> `PREFLIGHT OK`.
- Ayni geometri + ayni parametre daha once `OK` cozulduyse sonuc onbellekten gelir (`--force` ezer).
- Klasor girdisi: `inlet.stl`, `outlet.stl` (veya `outlet_1.stl`...), `wall.stl` (ortak kenarli, kapali).
- `--extract-fluid` (yalnizca STEP + ic akis): `auto` (varsayilan) delikli duzlemsel uc yuzeyi olan cidarli parcada
  agizlari tapalayip ic boslugu akiskan hacmi yapar; akiskan hacmi STEP'lerinde hicbir sey degistirmez.
  `on` zorlar (agiz/bosluk yoksa NO_OPENING / NO_CAVITY), `off` kapatir.
- `--preview-out X.npz`: kilitsiz on kontrol + 3B onizleme verisi (calisan analizi beklemez).
- Her basarili kosum `runs/<vaka>/view3d.npz` yazar (duvar basinci, 3 merkez kesit, akim cizgileri).

## opt — hibrit optimizasyon (varsayilan kalite: fast)
```
cfd.bat opt --script geometries/x.py --min a1[,a2] --max u1[,u2] --vel <m/s> [--evals 12] [--step auto]
        [--flow ...] [--inlet-dir ...] [--outlet-dir ...] [--keep-mesh] [--name seri]
```
- Hedef: ic akis `delta_p_total_pa`, dis akis `cd` -> minimize.
- Asama 1: Latin Hypercube (butcenin yarisi, evals >= 6). Asama 2: en iyi noktadan yerel arama
  (1 parametre: bounded Brent, 2-4 parametre: Powell, sinirli).
- Kuantizasyon: aday degerler `--step` adimina yuvarlanir (auto: aralik %1, en az 0.05) -> tekrarlar 0 sn.
- Plato: yerel asamada son 4 gecerli degerlendirmede iyilesme < %0.5 ise erken biter.
- Gecersiz CAD / ag / cozucu hatasi = FAILED + 1e12 ceza; dongu cokmez.
- Ciktilar: `runs/<seri>_report.html` (gecmis), `runs/<seri>_comparison.html` (en iyi 6), `runs/<seri>_eNNN/`.

## sweep — parametre taramasi
```
cfd.bat sweep --script geometries/x.py --values "10,20,30" --vel 2        (tek parametre)
cfd.bat sweep --script geometries/x.py --values "10,5;20,10" --vel 2      (coklu: ; ile ayrilir)
```

## compare — kiyaslama (ag silinmis olsa bile summary.json'dan)
`cfd.bat compare vaka_a vaka_b [vaka_c ...]` -> `runs/comparison_report.html`

## export3d — etkilesimli 3B HTML (cevrimdisi, paylasilabilir)
```
cfd.bat export3d <vaka>                 -> runs/<vaka>/view3d_U.html ve view3d_p.html
cfd.bat export3d <vaka> --field p --out sunum.html
cfd.bat export3d runs/_ui/onizleme.npz  -> geometri onizleme HTML
```

## clean — disk
`cfd.bat clean [--days 7] [--temp-only] [--purge-failed]`  (report.html ve summary.json'a dokunmaz)

## Kalite secimi
| kalite | kullanim | tipik hucre | katman | sure (4 cekirdek) |
|--------|----------|-------------|--------|-------------------|
| fast   | opt/sweep, eskiz | ~10k-60k | yok | 10-30 sn |
| medium | run varsayilani  | ~60k-150k | yok | 1-2 dk |
| fine   | son dogrulama    | ~150k-350k | 3 katman (kotuyse otomatik kaldirilir) | 3-8 dk |
