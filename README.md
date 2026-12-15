# CFD_ENGINE — Yerel, hata toleranslı, yapay zekâ destekli akış analiz ve optimizasyon platformu

**CFD_ENGINE (`cfd_tool`)**, tasarım mühendisinin kendi bilgisayarında, internete ve GPU'ya ihtiyaç duymadan çalışan bir
**sanal rüzgâr tüneli ve akış test masasıdır**. Bir `.step` katı modelini veya `build123d` ile yazılmış parametrik bir
geometriyi tek komutla OpenFOAM (ESI v2406) analizine sokar. Sonuçta basınç kaybı (ΔP<sub>total</sub>), sürükleme
katsayısı (C<sub>d</sub>) ve manifold debi dağılımı gibi metrikleri tek dosyalık, taşınabilir bir HTML raporla verir.

```
cfd.bat run geometries\test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y

+-- SONUC -------------------------------------------------------------
| dP_total = 3.5949 Pa | dP_static = 1.7014 Pa | Q = 24.0214 L/dk | kutle hatasi %8.3e-05
| Cikislar: outlet_1 %50.0, outlet_2 %50.0
| 31,560 hucre | 300 iter | 23 sn | runs/manifold/report.html
+----------------------------------------------------------------------
```

## Öne çıkan mühendislik özellikleri

| Alan | Ne yapar |
|------|----------|
| **Birim sigortası** | Ölçek sonrası parça 1 mm'den küçük veya 50 m'den büyükse yanlış Reynolds sayısıyla koşmaz; doğru `--scale` önerir. |
| **Sızdırmaz STL** | STEP katısı tek seferde, ortak kenar düğümleri korunarak üçgenlenir; giriş/çıkış/duvar bölgeleri aynı kapalı yüzeyden ayrılır (T-junction sızıntısı olmaz). |
| **Cidarlı parça desteği** | İçi boş gerçek parça (metal gövde) yüklenebilir: düz ağızlar otomatik tapalanır, iç boşluk akışkan hacmi olur (`--extract-fluid`). |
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
| **5 sağlık uyarısı** | Yakınsama, kütle korunumu, Mach sınırı, geri akış, y⁺ (türbülans modeline göre). |
| **Hibrit optimizasyon** | Latin Hypercube keşfi + sınırlı Brent/Powell yerel arama; ağ gürültüsüne karşı parametre kuantizasyonu, plato erken bitişi, 1e12 hata cezası. |
| **SHA256 önbellek** | Aynı geometri ve parametreler bir daha çözülmez (STEP zaman damgası imzadan çıkarılır). |
| **Excel kilidi koruması** | `results.csv` Excel'de açıkken araç çökmez; kayıt `results_pending.csv`'ye düşer, sonra birleştirilir. |
| **Çevrimdışı** | Motor bir kez internette paketlenir, şirket bilgisayarında `.tar.gz` ile internetsiz kurulur. |

## Sistem mimarisi

```
 Kullanici / AI asistan
   |  cfd.bat (terminal)          baslat.bat -> tarayici --app penceresi
   v                                          v
 +----------------------------- Docker: cfd_engine:2406 ------------------------------+
 |  cfd_tool.py  (run | opt | sweep | compare | export3d | clean, PID kilidi, kutu)    |
 |     |                         ^                                                     |
 |     |                    app.py (Streamlit, 5 sekme, 3B onizleme/sonuc, Durdur)     |
 |     v                                                                               |
 |  core/cad.py  --[izole alt surec, 30 sn]-->  build123d / OpenCASCADE / trimesh       |
 |     |  akiskan hacmi cikarma, birim sigortasi, sizdirmaz STL, coklu cikis, Aref      |
 |     v                                                                               |
 |  core/cfd.py  -- /tmp/cfd_work/<vaka> (hizli Linux diski) --------------------------|
 |     |  master_template/ -> blockMesh -> surfaceFeatureExtract -> snappyHexMesh      |
 |     |  -> checkMesh -> decomposePar -> potentialFoam -> simpleFoam (bekci) ->        |
 |     |  reconstructPar   [sert timeout + surec grubu temizligi + MPI yedegi]          |
 |     v                                                                               |
 |  core/report.py -- metrikler, 5 saglik uyarisi, grafikler, PyVista kesit + 3B veri  |
 |  core/view3d.py -- plotly sahneleri (onizleme / sonuc), cevrimdisi HTML             |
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
├── CLAUDE.md, README.md, USAGE.md, ROUTER.md   # yasalar, vitrin, kilavuz, AI yonlendirici
├── Dockerfile, entrypoint.sh, docker-compose.yml, requirements.txt
├── baslat.bat, cfd.bat, export_offline.bat, import_offline.bat
├── setup_tool.py        # master_template/, test geometrileri, ROUTER.md ve docs/ kurar
├── cfd_tool.py          # CLI: run, opt, sweep, compare, export3d, clean
├── app.py               # Streamlit arayuzu (sayfa duzeni)
├── ui/                  # theme.css + components.py (koyu tema, HTML bilesenleri)
├── static/fonts/        # Inter + JetBrains Mono (OFL, cevrimdisi)
├── core/                # cad.py, cfd.py, report.py, view3d.py (tek sorumluluklu moduller)
├── docs/                # 01_CAD_BUILDER, 02_CFD_RUNNER, 03_REPORT_READER (AI rehberleri)
├── master_template/     # Sabit OpenFOAM v2406 sozlukleri
├── geometries/          # STEP/STL ve parametrik betikler
├── runs/                # Her vakanin hafifletilmis sonuc klasoru (git'e girmez)
├── tests/               # OpenFOAM gerektirmeyen birim testleri
└── results.csv          # Tum kosumlarin arsivi (git'e girmez)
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

Ayrıntılı kullanım için: **[USAGE.md](USAGE.md)**
