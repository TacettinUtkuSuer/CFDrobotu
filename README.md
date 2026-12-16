# CFD_ENGINE — Yerel, hata toleranslı, yapay zekâ destekli akış analiz ve optimizasyon platformu

**CFD_ENGINE (`cfd_tool`)**, tasarım mühendisinin kendi bilgisayarında, internete ve GPU'ya ihtiyaç duymadan çalışan bir
**sanal rüzgâr tüneli ve akış test masasıdır**. Bir `.step` katı modelini veya `build123d` ile yazılmış parametrik bir
geometriyi tek komutla OpenFOAM (ESI v2406) analizine sokar. Sonuçta basınç kaybı (ΔP<sub>total</sub>), sürükleme
katsayısı (C<sub>d</sub>), manifold debi dağılımı, ısı transferi, Mach, Strouhal ve rotor torku gibi metrikleri tek dosyalık, taşınabilir bir HTML raporla verir.

```
cfd.bat run geometries\test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y

+-- SONUÇ -------------------------------------------------------------
| dP_total = 3.5949 Pa | dP_static = 1.7014 Pa | Q = 24.0214 L/dk | kütle hatası %8.3e-05
| Çıkışlar: outlet_1 %50.0, outlet_2 %50.0
| 31,560 hücre | 300 iter | 23 sn | runs/manifold/report.html
+----------------------------------------------------------------------
```

## Öne çıkan mühendislik özellikleri

| Alan | Ne yapar |
|------|----------|
| **Asistan (CFD bilgisi gerekmez)** | Arayüzün ilk sekmesi: derdinizi Türkçe yazın ("borudan dakikada 30 litre su geçiyor, basınç kaybı?"). Geometriyi inceler (iç/dış/kapalı, ağızlar, birim), eksik bilgiyi tek tek sade dille sorar ("Bilmiyorum" -> makul varsayım, *varsayıldı* etiketiyle), Re/Mach/Ra'ya göre modeli gerekçesiyle seçer, elle yaptığınız ayarları onayınız olmadan değiştirmez (karşılaştırmalı onay + geri al), sonucu düz Türkçe yorumlar. Tamamen çevrimdışı (`cfd_tool ask`). |
| **Birim sigortası** | Ölçek sonrası parça 1 mm'den küçük veya 50 m'den büyükse yanlış Reynolds sayısıyla koşmaz; doğru `--scale` önerir. |
| **Sızdırmaz STL** | STEP katısı tek seferde, ortak kenar düğümleri korunarak üçgenlenir; giriş/çıkış/duvar bölgeleri aynı kapalı yüzeyden ayrılır (T-junction sızıntısı olmaz). |
| **Cidarlı parça desteği** | İçi boş gerçek parça (metal gövde) yüklenebilir: düz ağızlar otomatik tapalanır, iç boşluk akışkan hacmi olur (`--extract-fluid`). |
| **Geometri sadeleştirme** | Diş/vida yüzeyleri (dış diş -> anma çapı, iç diş -> düz delik), küçük radyus ve pahlar, `full` modda küçük delikler ağdan önce kaldırılır; her işlem doğrulanır, bozulursa geri alınır (`--simplify`). |
| **Paralel optimizasyon** | Keşif (LHS) noktaları ve tarama setleri aynı anda çözülür; vaka başına çekirdek ve bellek otomatik bölünür (`--parallel`). |
| **Paralel ağ** | Büyük ağda snappyHexMesh MPI ile paralel (decomposePar -> snappy -> reconstructParMesh), hata olursa seri ağa düşer; çekirdek sayısı ağ boyutuna göre seçilir. |
| **Sınır koşulları** | Hız, Mach, debi (L/dk, m³/h, kg/s…; çok girişte alana göre bölünür), basınç farkı (toplam/statik) ve çıkış başına basınç (`--flow-rate`, `--dp`, `--outlet-p`). |
| **Sıkıştırılabilir + ısı** | İdeal gaz (hava, N₂, O₂, CO₂, He, H₂, CH₄, Ar, özel gaz) veya su; enerji denklemi, duvar sıcaklığı/ısı akısı, enerji dengesi denetimi (`--model compressible`). |
| **Yüksek Mach** | Transonik/süpersonik dış ve iç akış, şok yakalayan rhoCentralFoam (`--model highmach --mach 2`); `auto` modeli Mach'a göre seçer. |
| **Zamana bağlı** | pimpleFoam / rhoPimpleFoam, Courant'a göre uyarlanır Δt, zaman ortalaması, Strouhal (FFT); quasi-2D tünel (`--transient`, `--quasi-2d`). |
| **Dönen parça** | MRF dönen bölge (`--rpm`, eksen/merkez/yarıçap) veya gerçekten dönen kayan ağ (AMI, `--rot-mode ami`); tork ve mil gücü. |
| **Doğal taşınım** | Kapalı hacim (`--flow closed`), kaldırma kuvveti (`--gravity`), yön bazlı duvar sıcaklıkları; Nusselt ve Rayleigh. |
| **Eşlenik ısı (CHT)** | Isıtılan katı cisim + akışkan birlikte (`--solid aluminum --solid-q 15`): katı sıcaklıkları, arayüz ısı dengesi, h ve Nu. |
| **İki faz (VOF)** | Su/hava serbest yüzey (interFoam, `--vof`): tank, dolum, kanal; sıvı hacmi korunumu. Suda kavitasyon göstergesi (buhar basıncı, σ). |
| **Gelişmiş sınır/bölge** | Fan eğrisi (`--fan-curve`), zamanla değişen giriş (`--inlet-table`), gözenekli bölge (`--porous`, ölçümden katsayı uydurma), duvar pürüzü (`--roughness`). |
| **Güven puanı + danışman** | Her sonuçta 0-100 güven puanı (uyarılar, ağ kalitesi, doğrulama, GCI) ve `[TAVSİYE]` satırları (model, rejim, ağ). |
| **İş akışı** | Hazır ayarlar (`--preset`), toplu vaka CSV (`batch`), PDF/Excel dışa aktarım (`export`), devam (`--resume`), başka vakadan başlangıç (`--init-from`). |
| **Tasarım araçları** | Hedef değer (ters tasarım), çok amaçlı Pareto cephesi, tornado hassasiyet analizi (`sens`). |
| **Ağ bağımsızlığı** | 3 ağ + Celik GCI, Richardson ekstrapolasyonu, rapor (`--mesh-study`). |
| **Doğrulama paketi** | Shah, Colebrook (pürüzsüz/pürüzlü), küre Cd, Taylor-Maccoll koni, süpersonik lüle, Williamson silindir, Stokes dönen küre (MRF/AMI), kavite Nu, VOF hidrostatik, CHT, fan/gözenekli/rampa ile sapma raporu (`validate`). |
| **3B önizleme** | Analizden önce döndürülebilir model: giriş/çıkış/duvar renkli, akış yönü oklu, ağız tablosu (Dh, alan, normal). |
| **Profesyonel arayüz** | Koyu tema (grafit + petrol), gömülü Inter/JetBrains Mono, aşama göstergesi ve ilerleme çubuğu, metrik kartları; tamamen çevrimdışı. |
| **3B sonuç görüntüleyici** | Duvar basıncı, X/Y/Z kesitleri, hıza göre renkli akım çizgileri; tek dosya, çevrimdışı HTML olarak paylaşım (`export3d`). |
| **Çoklu çıkış** | Aynı düzlemdeki kopuk ağızlar otomatik `outlet_1`, `outlet_2`… olur; her çıkışın debi payı raporlanır. |
| **Doğrulanmış giriş yönü** | Hız vektörü, yüzey normaline körü körüne güvenilmeden "içeride mi?" testiyle akışkanın içine yöneltilir. |
| **Uyarlanır ağ bütçesi** | Arka plan hücresi akışkan hacminden, yüzey seviyesi hidrolik çaptan türetilir; RAM patlamaz. |
| **Gerçek checkMesh denetimi** | Çıkış kodu yerine metin taranır (Failed / skewness > 8 / non-ortho > 85); kötü katmanlı ağ otomatik katmansız yeniden üretilir. |
| **Iraksama bekçisi** | NaN, FPE, süreklilik hatası ve aşırı hız canlı izlenir; 500 iterasyon beklenmeden durdurulur. |
| **Sert zaman aşımları** | CAD 30 sn / Mesh 180 sn / Solver 300 sn (fine: 900 sn). Süreç grubu sahipsiz `mpirun` bırakmadan kapanır. |
| **Doğru fizik** | Kütle ağırlıklı toplam basınç kaybı (difüzörde yanıltıcı negatif değer vermez), statik ΔP, Cd/Fd, y⁺. |
| **Sağlık uyarıları** | Yakınsama, kütle korunumu, Mach sınırı, geri akış, y⁺, kararlı hâl (transient), enerji dengesi, laminer Re. |
| **Hibrit optimizasyon** | Latin Hypercube keşfi + sınırlı Brent/Powell yerel arama; ağ gürültüsüne karşı parametre kuantizasyonu, plato erken bitişi, 1e12 hata cezası. |
| **SHA256 önbellek** | Aynı geometri ve parametreler bir daha çözülmez (STEP zaman damgası imzadan çıkarılır). |
| **Excel kilidi koruması** | `results.csv` Excel'de açıkken araç çökmez; kayıt `results_pending.csv`'ye düşer, sonra birleştirilir. |
| **Çevrimdışı** | Motor bir kez internette paketlenir, şirket bilgisayarında `.tar.gz` ile internetsiz kurulur. |

## Sistem mimarisi

```
 Kullanıcı / AI asistan
   |  cfd.bat (terminal)          baslat.bat -> tarayıcı --app penceresi
   v                                          v
 +----------------------------- Docker: cfd_engine:2406 ------------------------------+
 |  cfd_tool.py (run|opt|sweep|sens|batch|export|compare|validate|export3d|clean)      |
 |     |                         ^                                                     |
 |     |                    app.py (Streamlit, 5 sekme, 3B önizleme/sonuç, Durdur)     |
 |     v                                                                               |
 |  core/cad.py  --[izole alt süreç, 30 sn]-->  build123d / OpenCASCADE / trimesh       |
 |     |  akışkan hacmi çıkarma, birim sigortası, sızdırmaz STL, çoklu çıkış, Aref      |
 |     v                                                                               |
 |  core/cfd.py  -- /tmp/cfd_work/<vaka> (hızlı Linux diski) --------------------------|
 |     |  master_template/ -> blockMesh -> surfaceFeatureExtract -> snappyHexMesh      |
 |     |  -> checkMesh -> decomposePar -> simple/pimple/rho*/buoyant*/interFoam/cht ->   |
 |     |  reconstructPar   [sert timeout + süreç grubu temizliği + MPI yedeği]          |
 |     v                                                                               |
 |  core/physics.py -- model/çözücü seçimi, sınır koşulları, gazlar, zaman, MRF       |
 |  core/report.py -- metrikler, sağlık uyarıları, grafikler, PyVista kesit + 3B veri  |
 |  core/view3d.py -- plotly sahneleri (önizleme / sonuç), çevrimdışı HTML             |
 +-------------------------------------|----------------------------------------------+
                                       v
              /workspace/runs/<vaka>/report.html + summary.json   results.csv
```

## Ön gereksinimler

- Windows 10/11, macOS veya Linux
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (WSL2 arka ucu önerilir)
- 4+ çekirdekli CPU, 8 GB+ RAM, ~6 GB disk (imaj). **GPU gerekmez.**

## 3 adımda hızlı kurulum (internet olan bilgisayar)

```bash
git clone <bu-depo> cfd_engine
```
```bash
cd cfd_engine
```
```bash
docker compose up -d --build
```

Ardından:
- **Masaüstü arayüzü:** `baslat.bat`'a çift tıklayın (Edge/Chrome sekmesiz pencerede `http://localhost:8501`).
- **Terminal:** `cfd.bat run geometries\test_pipe_internal.step --vel 2`

OpenFOAM şablonu (`master_template/`) depoda hazırdır. 4 doğrulama geometrisi (`.step` dosyaları git'e girmez)
motor ilk açıldığında otomatik üretilir. Elle yeniden kurmak için:
`docker compose exec cfd python setup_tool.py`

## Şirket ağına çevrimdışı taşıma

| Adım | Nerede | Komut |
|------|--------|-------|
| 1 | Evde / açık ağda | `export_offline.bat` → `cfd_engine_2406.tar.gz` (~1,5 GB) |
| 2 | USB / ağ paylaşımı | Proje klasörü + `cfd_engine_2406.tar.gz` |
| 3 | Şirket bilgisayarı (internetsiz) | `import_offline.bat` → imaj yüklenir, motor başlar |

- `.tar.gz` için harici `gzip.exe` gerekmez; sıkıştırma imajın kendi içinde yapılır.
- Şirket ağında **SSL denetimi (TLS proxy)** varsa ve imajı orada derlemeniz gerekiyorsa, kurumun kök sertifikasını
  `docker/certs/kurum.crt` olarak koyup `docker compose build` çalıştırın.
- Kod (`cfd_tool.py`, `core/`) imajın içinde değil, klasörden canlı bağlanır. Güncelleme için yalnızca klasörü kopyalamanız yeterli.

## Örnek CLI komutları

```bash
cfd.bat ask "borudan dakikada 30 litre su geçiyor, basınç kaybı ne kadar?" -g geometries/test_pipe_internal.step
```
```bash
cfd.bat run geometries/test_pipe_internal.step --vel 2 --dry-run
```
```bash
cfd.bat run geometries/test_pipe_internal.step --vel 2
```
```bash
cfd.bat run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
```
```bash
cfd.bat run geometries/test_body_external.step --vel 10 --flow external --quality medium
```
```bash
cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y --evals 12
```
```bash
cfd.bat sweep --script geometries/parametric_elbow.py --values "15,20;30,20;60,20" --vel 2 --inlet-dir -x --outlet-dir +y
```
```bash
cfd.bat compare test_pipe_internal elbow_opt_e001
```
```bash
cfd.bat run geometries/test_manifold_hollow.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
```
```bash
cfd.bat export3d test_manifold_hollow
```
```bash
cfd.bat clean --days 7
```

Linux/macOS'ta `cfd.bat ...` yerine: `docker compose exec -T cfd python cfd_tool.py ...`

## Klasör mimarisi

```text
cfd_engine/
├── CLAUDE.md, README.md, USAGE.md, ROUTER.md   # yasalar, vitrin, kilavuz, AI yönlendirici
├── Dockerfile, entrypoint.sh, docker-compose.yml, requirements.txt
├── baslat.bat, cfd.bat, export_offline.bat, import_offline.bat
├── setup_tool.py        # master_template/, test geometrileri, ROUTER.md ve docs/ kurar
├── cfd_tool.py          # CLI: run, opt, sweep, compare, export3d, clean
├── app.py               # Streamlit arayüzü (sayfa düzeni)
├── ui/                  # theme.css + components.py (koyu tema, HTML bileşenleri)
├── static/fonts/        # Inter + JetBrains Mono (OFL, çevrimdışı)
├── core/                # cad.py, cfd.py, report.py, view3d.py (tek sorumluluklu modüller)
├── docs/                # 01_CAD_BUILDER, 02_CFD_RUNNER, 03_REPORT_READER (AI rehberleri)
├── master_template/     # Sabit OpenFOAM v2406 sözlükleri
├── geometries/          # STEP/STL ve parametrik betikler
├── runs/                # Her vakanın hafifletilmis sonuç klasörü (git'e girmez)
├── tests/               # OpenFOAM gerektirmeyen birim testleri
└── results.csv          # Tüm koşumların arşivi (git'e girmez)
```

## Yapay zekâ ile birlikte çalışma

Araç kurulduktan sonra hiçbir yapay zekâ modelinin OpenFOAM sözlüğü yazmasına gerek kalmaz. Küçük ve ucuz bir model bile:
1. `ROUTER.md`'yi okur (~30 satır).
2. İhtiyaca göre yalnızca ilgili rehberi açar: `docs/01_CAD_BUILDER.md` (parametrik geometri),
   `docs/02_CFD_RUNNER.md` (komut) veya `docs/03_REPORT_READER.md` (sonuç yorumu).
3. Çıktı olarak ya 20 satırlık bir `build123d` betiği ya da tek satırlık bir `cfd.bat` komutu üretir.

Örnek istem: *"geometries/parametric_elbow.py için dirsek yarıçapını 15–60 mm arasında optimize et, hız 3 m/s."*
→ `cfd.bat opt --script geometries/parametric_elbow.py --min 15,20 --max 60,20 --vel 3 --inlet-dir -x --outlet-dir +y`

## Doğrulama

```bash
python -m unittest discover -s tests -v
```

Uçtan uca doğrulama (Docker içinde): `test_pipe_internal` için ağ yakınsaması fast/medium/fine →
ΔP<sub>total</sub> = 1,34 / 1,22 / 1,21 Pa. `test_manifold_2outlet` için debi dağılımı %50,0 / %50,0, kütle hatası < %0,001.
Cidarlı `test_manifold_hollow` → çıkarılan akışkan hacmi 55,97 cm³ (analitik ≈ 55,8 cm³), aynı yüzey ağı ve %49,8 / %50,2 dağılım.

Çözücü doğrulama paketi (Docker içinde): `cfd.bat validate --quick` (~3 dk) / `cfd.bat validate` (tam). Analitik ve
deneysel referanslarla sapma raporu `runs/validation_report.html`; vakalar ve toleranslar: [docs/04_VALIDATION.md](docs/04_VALIDATION.md).
Son tam paket: **14/14 PASS** — laminer boru ΔP +4,6 %, debi/basınç sınır koşulları ≤ %0,01, enerji dengesi −0,1 %,
türbülanslı boru −3,7 %, küre C<sub>d</sub> (Re 100) −0,1 %, Mach 2 koni +0,5 %, silindir St +1,8 %, MRF dönen küre torku −3,4 %.

Ayrıntılı kullanım için: **[USAGE.md](USAGE.md)**
