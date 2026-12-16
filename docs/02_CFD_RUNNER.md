# 02 — CFD RUNNER (komut şablonları)

Windows: `cfd.bat ...`  |  Docker içi / Linux: `python cfd_tool.py ...`  |  Yol: proje köküne göre.

## ask — asistan (Türkçe anlatım -> sorular -> gerekçeli ayarlar)
```
cfd.bat ask "<serbest Türkçe metin>" -g <dosya> [-a id=değer ...] [--yes] [--dry-run | --run] [--name ad]
```
Soru kimlikleri: flow, flow_conflict, scale, fluid, custom_rho, custom_nu (cSt|cP|m2/s), inlet_dir, inflow
(`"30 lpm"`, `"2 m/s"`, `"250 Pa"`, `"1 bar"`), speed_ext (`m/s|km/h|mach`), mach, flow_dir, closed_drive
(thermal|vof), hot_wall / cold_wall (`"-x 40 C"`), vof_frac (%), heat_src (t|q|solid), wall_t, heat_w (`W|kW|W/m2`),
material, t_in, rpm, goal. `id=?` = bilmiyorum (varsayılan, "varsayıldı" etiketiyle). Çıktıdaki eşdeğer `run`
komutu ayarların tamamıdır.

## run — tekli analiz (varsayılan kalite: medium)
```
cfd.bat run <dosya.step|klasör> (--vel <m/s> | --mach M | --flow-rate Q | --dp Pa) [--outlet-p ...]
        [--flow internal|external] [--flow-dir +x] [--fluid air|water|n2|co2|he|...] [--model auto|...]
        [--rho R] [--nu NU] [--scale 0.001] [--force-scale] [--quality fast|medium|fine]
        [--turb kOmegaSST|kEpsilon|laminar|inviscid] [--iter 500] [--cores auto] [--timeout 300]
        [--inlet-dir -x] [--outlet-dir +x|+y,-y] [--name ad] [--dry-run] [--force] [--wait sn]
        [--extract-fluid auto|on|off] [--preview-out onizleme.npz]
        [--simplify off|auto|full] [--simplify-size mm] [--mesh-parallel auto|on|off]
        [--t-in K] [--p-op Pa] [--wall-t K | --wall-q W/m2] [--transient] [--end-time s] [--max-co C]
        [--rpm N --rot-axis x] [--quasi-2d] [--mesh-study [--metric m]]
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

## Sınır koşulu (tam olarak BİRİ zorunlu)
| bayrak | anlamı | örnek |
|--------|--------|-------|
| `--vel 2` | giriş / serbest akış hızı [m/s] | iç ve dış akış |
| `--mach 2` | Ma x ses hızı(T_in) | dış akış, yüksek hız |
| `--flow-rate 12lpm` | giriş debisi; birden çok girişte alanla bölünür. Birim: `lpm`, `lps`, `m3/s`, `m3/h`, `kg/s`, `kg/h` (birimsiz = m3/s) | yalnızca iç akış |
| `--dp 250` | giriş TOPLAM basıncı - çıkış basıncı [Pa] (`--dp-type static`: statik basınç farkı); debi sonuçtur | yalnızca iç akış |
- `--outlet-p outlet_1=300,outlet_2=0` (veya tek değer `--outlet-p 500`): çıkış gösterge basınçları [Pa]. Verilmeyen çıkış 0.
  Farklı çıkış basınçlarında ters akış olabilir (BACKFLOW uyarısı) — bu gerçek fiziktir.
- Sıkıştırılabilirde basınçlar gösterge (gauge) verilir, çözücüye `--p-op` (mutlak çalışma basıncı, varsayılan 101325) eklenir.

## Fizik modeli (`--model`)
| model | çözücü (kararlı / zamana bağlı) | ne zaman |
|-------|----------------------------------|----------|
| `incompressible` (varsayılan) | simpleFoam / pimpleFoam | Ma < 0.3, sıvılar, ısı yok |
| `compressible` | rhoSimpleFoam / rhoPimpleFoam (ideal gaz; su için rhoConst) | 0.3 < Ma < 0.7, ısı transferi, yoğunluk değişimi |
| `highmach` | rhoCentralFoam (Kurganov, daima zamana bağlı) | transonik / süpersonik, şok |
| `auto` | Mach'a göre seçer; duvar ısıl koşulu -> compressible (`MODEL_AUTO` notu) | emin değilseniz |
- Gazlar: `--fluid air|n2|o2|co2|he|h2|ch4|ar|water`; özel gaz `--gas-mw --gas-cp --gas-mu --gas-pr`.
- `--t-in 293.15` giriş sıcaklığı [K], `--p-op 101325` çalışma basıncı [Pa].
- Isı: `--wall-t 350` (sabit duvar sıcaklığı) veya `--wall-q 2000` (W/m2, pozitif = akışkana). Rapor: T_out,
  duvar ısısı ve enerji dengesi (ṁ·cp·ΔT, `ENERGY_BALANCE`).
- `--turb inviscid`: sürtünmesiz (Euler) — şok/sıkıştırılabilirlik doğrulamasında.

## Zamana bağlı (`--transient`)
`--end-time` (varsayılan: dış akış 100·Lref/U, iç akış 5 geçiş süresi), `--max-co 0.9` (uyarlanır Δt).
Raporlanan değerler son yarının ortalamasıdır (fieldAverage); Cl salınımından Strouhal sayısı (FFT) ve Cl rms.
`--quasi-2d`: dış akışta silindir/kanat gibi uzun cisim için ince açıklıklı (0.5·D) kayma duvarlı tünel;
Aref = D·açıklık (`QUASI_2D` notu). Girdap kopması (Re 50-200) için laminer + transient önerilir.

## Dönen parça (MRF, `--rpm`)
`--rpm 3000 [--rot-axis x] [--rot-origin 0,0,0] [--rot-radius 25] [--rot-length 40]` (model birimi, mm).
Varsayılan eksen = akış yönü, merkez = sınır kutusu merkezi, yarıçap parçayı kapsar. Dönen silindir içindeki
duvarlar `body_rotor` olur: tork [N·m] ve mil gücü [W] raporlanır. highmach ile kullanılamaz (BAD_OPTION).
Yön sağ el kuralıdır (eksen yönünde başparmak).

## Kapalı hacim, kaldırma kuvveti (`--flow closed`, `--gravity`)
`--flow closed --gravity -z --wall-t "-x=310,+x=290"`: giriş/çıkışsız hacim; düz duvarlar yönlerine göre
`wall_px/mx/py/my/pz/mz`. buoyantSimpleFoam/PimpleFoam (p_rgh; gazda ideal gaz, suda Boussinesq). Rapor: Nusselt
(sıcak/soğuk duvar), Rayleigh, duvar başına ısı ve ortalama basınç. İç akışta `--gravity` = karışık taşınım.

## Eşlenik ısı (`--solid`, yalnızca dış akış, kararlı)
`--solid aluminum|copper|steel|plastic|"k=..,rho=..,cp=.." --solid-q <W>`: cisim katı bölge olur
(chtMultiRegionSimpleFoam; snappy cellZone `solid` -> topoSet `fluid` -> splitMeshRegions). Rapor: katı T_max/T_ort,
yüzey T, arayüz ısısı (= kaynak, CHT_BALANCE), h, Nu. En az 2000-3000 iter; çözüm tek çekirdek.

## İki faz (`--vof`, interFoam, zamana bağlı)
`--vof "box=x0,y0,z0,x1,y1,z1[;inlet=water|air]"` + `--gravity -z`: başlangıç su kutusu (model birimi), giriş fazı.
İç akış veya kapalı hacim. Rapor: sıvı hacmi ve değişimi, kapalı hacimde duvar ortalama basınçları. maxCo = maxAlphaCo 0.5.
Suda tek fazlı çözümlerde kavitasyon göstergesi otomatik: p_min mutlak, buhar basıncı, σ, CAVITATION uyarısı.

## Diğer bölge/sınır seçenekleri
- `--fan-curve "0:300,20:200,40:0"` (L/dk:Pa) giriş fan eğrisi (iç akış). `--inlet-table "rampa:0.5"` | `"0:0,1:1"` |
  `"puls:0.2,5"` zamanla değişen giriş çarpanı (transient).
- `--porous "box=...;d=1e7;f=100"` veya `"box=...;dp=50@1,180@2[;len=20][;dir=x]"` Darcy-Forchheimer bölgesi.
- `--roughness 0.045` [mm] duvar kum pürüzü (kEpsilon önerilir). `--rot-mode ami` kayan ağ (MRF yerine).
- `--preset <ad>` akıllı varsayılanlar (`cfd.bat presets`); açık bayrak her zaman ezer.
- `--resume` aynı vakanın son çözümünden devam; `--init-from <vaka>` mapFields ile başlangıç alanı.

## batch / export / sens
```
cfd.bat batch vakalar.csv [--parallel auto] [--force]        (name,source,+CLI sütunları; ; veya , ayırıcı)
cfd.bat export <vaka> [--pdf] [--xlsx]  |  cfd.bat export --results
cfd.bat sens --script geometries/x.py --base 30,20 [--delta 10] [--names a,b] [--objective dp] <fizik bayrakları>
```

## Ağ bağımsızlığı (`run ... --mesh-study`)
Aynı ayarlarla kaba/orta/ince (taban hücre ölçeği 1.96/1.4/1.0) üç ağ çözülür; Celik (2008) GCI ile gözlenen
mertebe p, Richardson ekstrapolasyonu ve GCI_ince [%] hesaplanır. `--metric delta_p_total_pa|cd|...` izlenen
metrik. Çıktı: `runs/<vaka>_mesh_study.html` + `.json`. GCI < %5 -> ağdan bağımsız kabul edilir.

## validate — çözücü doğrulama paketi
```
cfd.bat validate --quick            (~3 dk: laminer boru, debi BC, basınç BC, ısı dengesi)
cfd.bat validate                    (tam: + türbülanslı/pürüzlü boru, küre Cd, Mach 2 koni, lüle, silindir Re100,
                                     dönen küre MRF/AMI, kavite Ra1e5, VOF hidrostatik, CHT küre)
cfd.bat validate --cases sphere_cd,cone_mach2 [--force] [--cores 4]
```
Her vaka analitik/deneysel referansla kıyaslanır, sapma ve tolerans `runs/validation_report.html` (+ `.json`)
içinde verilir. Ayrıntı: docs/04_VALIDATION.md.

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
- Hedef: iç akış `delta_p_total_pa`, dış akış `cd` -> minimize. `--objective q:max | t_out:target=320 |
  share:outlet_1:target=50` (target = ters tasarım). `--objectives "dp:min,q:max"` -> LHS + Pareto cephesi + diz
  noktası (`runs/<seri>_pareto.html`).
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
