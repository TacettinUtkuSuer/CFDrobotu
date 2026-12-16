# 02 — CFD RUNNER (komut şablonları)

Windows: `cfd.bat ...`  |  Docker içi / Linux: `python cfd_tool.py ...`  |  Yol: proje köküne göre.

## run — tekli analiz (varsayılan kalite: medium)
```
cfd.bat run <dosya.step|klasör> --vel <m/s> [--flow internal|external] [--flow-dir +x] [--fluid air|water]
        [--rho R] [--nu NU] [--scale 0.001] [--force-scale] [--quality fast|medium|fine]
        [--turb kOmegaSST|kEpsilon|laminar] [--iter 500] [--cores auto] [--timeout 300]
        [--inlet-dir -x] [--outlet-dir +x|+y,-y] [--name ad] [--dry-run] [--force] [--wait sn]
        [--extract-fluid auto|on|off] [--preview-out onizleme.npz]
        [--simplify off|auto|full] [--simplify-size mm] [--mesh-parallel auto|on|off]
```
- `--dry-run`: ~2 sn ön kontrol (kapalı katı, birim, yamalar, locationInMesh, OpenFOAM) -> `PREFLIGHT OK`.
- Aynı geometri + aynı parametre daha önce `OK` çözüldüyse sonuç önbellekten gelir (`--force` ezer).
- Klasör girdisi: `inlet.stl`, `outlet.stl` (veya `outlet_1.stl`...), `wall.stl` (ortak kenarli, kapalı).
- `--extract-fluid` (yalnızca STEP + iç akış): `auto` (varsayılan) delikli düzlemsel uç yüzeyi olan cidarlı parçada
  ağızları tapalayıp iç boşluğu akışkan hacmi yapar; akışkan hacmi STEP'lerinde hiçbir şey değiştirmez.
  `on` zorlar (ağız/boşluk yoksa NO_OPENING / NO_CAVITY), `off` kapatır.
- `--simplify` (yalnızca STEP, varsayılan `auto`): CFD için anlamsız ayrıntıyı ağdan önce kaldırır.
  `auto`: diş/vida yüzeyleri (dış diş -> anma çapı silindiri, iç diş -> düz delik), köşegenin %1'inden küçük
  radyus ve pahlar. `full`: ek olarak köşegenin %2'sinden küçük çaplı delikler kapanır. `off`: dokunma.
  `--simplify-size 0.5` eşiği model biriminde (mm) ezer. Kaldırılanlar `[INFO] SIMPLIFIED:` satırında ve
  önizlemede (orijinal parça yarı saydam) görünür; her işlem doğrulanır, bozulursa geri alınır.
  Sadeleştirme akışkan hacmi çıkarmadan önce yapılır: dişli ağızlı cidarlı boru doğrudan çözülebilir.
- `--mesh-parallel`: `auto` (varsayılan) >60k hücre tahmini ve >1 çekirdekte snappyHexMesh'i MPI ile paralel
  çalıştırır (decomposePar -> snappyHexMesh -parallel -> reconstructParMesh). Hata olursa seri ağa düşer
  (`MESH_MPI_FALLBACK`). `on` zorlar, `off` kapatır.
- `--cores auto`: ağ tahminine göre ~20k hücre/çekirdek, en fazla (fiziksel çekirdek - 1), üst sınır 32
  (`CFD_MAX_CORES` ortam değişkeniyle değiştirilir). Küçük ağda fazla çekirdek MPI yüküyle yavaşlatır.
- `--preview-out X.npz`: kilitsiz ön kontrol + 3B önizleme verisi (çalışan analizi beklemez).
- Her başarılı koşum `runs/<vaka>/view3d.npz` yazar (duvar basıncı, 3 merkez kesit, akım çizgileri).

## opt — hibrit optimizasyon (varsayılan kalite: fast)
```
cfd.bat opt --script geometries/x.py --min a1[,a2] --max u1[,u2] --vel <m/s> [--evals 12] [--step auto]
        [--flow ...] [--inlet-dir ...] [--outlet-dir ...] [--keep-mesh] [--name seri] [--parallel auto|N]
```
- `--parallel` (opt ve sweep): keşif (LHS) noktaları ve tarama setleri **aynı anda** çözülür.
  `auto`: fast kalitede çekirdek başına bir vaka, medium/fine'da 2 çekirdeklik vakalar; boş bellekle sınırlanır.
  Vaka başına çekirdek = kullanılabilir çekirdek / eşzamanlı vaka (`--cores N` ezer). `1`: eski sıralı davranış.
  Yerel arama (Powell/Brent) doğası gereği sıralıdır ve tüm çekirdekleri kullanır.
  Paralel çıktıda her satırın başında vaka etiketi bulunur: `[e003]   [MESH] ...`.
- Hedef: iç akış `delta_p_total_pa`, dış akış `cd` -> minimize.
- Aşama 1: Latin Hypercube (bütçenin yarısı, evals >= 6). Aşama 2: en iyi noktadan yerel arama
  (1 parametre: bounded Brent, 2-4 parametre: Powell, sınırlı).
- Kuantizasyon: aday değerler `--step` adımına yuvarlanır (auto: aralık %1, en az 0.05) -> tekrarlar 0 sn.
- Plato: yerel aşamada son 4 geçerli değerlendirmede iyileşme < %0.5 ise erken biter.
- Geçersiz CAD / ağ / çözücü hatası = FAILED + 1e12 ceza; döngü çökmez.
- Çıktılar: `runs/<seri>_report.html` (geçmiş), `runs/<seri>_comparison.html` (en iyi 6), `runs/<seri>_eNNN/`.

## sweep — parametre taraması
```
cfd.bat sweep --script geometries/x.py --values "10,20,30" --vel 2        (tek parametre)
cfd.bat sweep --script geometries/x.py --values "10,5;20,10" --vel 2      (çoklu: ; ile ayrılır)
```
Tüm setler `--parallel auto` ile eşzamanlı çözülür (`--parallel 1`: sıralı).

## compare — kıyaslama (ağ silinmis olsa bile summary.json'dan)
`cfd.bat compare vaka_a vaka_b [vaka_c ...]` -> `runs/comparison_report.html`

## export3d — etkileşimli 3B HTML (çevrimdışı, paylaşılabilir)
```
cfd.bat export3d <vaka>                 -> runs/<vaka>/view3d_U.html ve view3d_p.html
cfd.bat export3d <vaka> --field p --out sunum.html
cfd.bat export3d runs/_ui/onizleme.npz  -> geometri önizleme HTML
```

## clean — disk
`cfd.bat clean [--days 7] [--temp-only] [--purge-failed]`  (report.html ve summary.json'a dokunmaz)

## Kalite secimi
| kalite | kullanım | tipik hücre | katman | süre (4 çekirdek) |
|--------|----------|-------------|--------|-------------------|
| fast   | opt/sweep, eskiz | ~10k-60k | yok | 10-30 sn |
| medium | run varsayılanı  | ~60k-150k | yok | 1-2 dk |
| fine   | son doğrulama    | ~150k-350k | 3 katman (kötüyse otomatik kaldırılır) | 3-8 dk |
