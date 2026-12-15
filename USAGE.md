# CFD_ENGINE — Mühendislik Kullanım Kılavuzu

Bu kılavuz, aracı her gün kullanan tasarım mühendisi içindir. Kurulum için [README.md](README.md)'ye bakın.

---

## 1. CAD / STEP hazırlama kuralları

### 1.1 İç akış mı, dış akış mı?

| | İç akış (`--flow internal`, varsayılan) | Dış akış (`--flow external`) |
|---|---|---|
| STEP neyi temsil eder? | **Akışkan hacmini**: borunun/kanalın *içi* dolu katı | **Katı cismi**: aracın, kanadın, gövdenin kendisi |
| Et kalınlığı | **Çizmeyin** | Gerekmez |
| Tünel | Yok | **Çizmeyin**: araç `blockMesh` ile önde 3L, arkada 8L, yanlarda 3L tünel kurar |
| Ana metrik | ΔP<sub>total</sub> [Pa], debi dağılımı | C<sub>d</sub>, F<sub>d</sub> [N] |

> **Akışkan hacmi nasıl çıkarılır?** SolidWorks/Inventor/Fusion'da boru içini dolduran bir katı oluşturun
> (ör. "Cavity", "Combine – Subtract" veya iç yüzeylerden "Knit + Solid"). Ağızları düz bir yüzeyle kapatın.

### 1.2 Ağızlar (giriş / çıkış)

- Her ağız **düzlemsel** olmalı ve bir eksene (x, y veya z) **dik** durmalıdır.
- Ağız, modelin o yöndeki **en uç** noktasında olmalıdır.
- Araç ağızları üç kademede bulur:
  1. Klasör verirseniz içindeki hazır `inlet.stl`, `outlet.stl` (veya `outlet_1.stl`…) ve `wall.stl` dosyalarını kullanır.
  2. `--inlet-dir -x --outlet-dir +y,-y` verirseniz o yönlerdeki uç düzlemsel yüzeyleri seçer.
  3. Hiçbiri verilmezse en uzun eksenin eksi ucunu giriş, artı ucunu çıkış yapar.
- Aynı düzlemde birden fazla kopuk ağız varsa otomatik olarak `outlet_1`, `outlet_2`… diye numaralanır.
- Çıkış kanalını en az **3–5 çap** uzun tutun. Kısa çıkış geri akışa (BACKFLOW uyarısı) yol açar.

### 1.3 Birim sigortası

OpenFOAM metre ile çalışır. Varsayılan `--scale 0.001`, yani CAD'in **mm** olduğu varsayılır.

| CAD birimi | Bayrak |
|---|---|
| mm | (bir şey eklemeyin) |
| m | `--scale 1` |
| inç | `--scale 0.0254` |

Ölçek sonrası en uzun kenar **1 mm – 50 m** dışında kalırsa araç koşmaz; `UNIT_SANITY_CHECK` hatasıyla doğru
`--scale` değerini önerir. Bilinçli mikro/makro analiz için `--force-scale` ekleyin.

### 1.4 Kontrol listesi

- [ ] Tek kapalı katı (birden fazla gövde varsa birleştirin)
- [ ] Ağızlar düz ve eksene dik
- [ ] Yüzeyde açık kenar/boşluk yok (STEP "solid" olarak dışa aktarıldı)
- [ ] `--dry-run` sonucu `PREFLIGHT OK`

---

## 2. Masaüstü arayüzü (`baslat.bat`)

1. `baslat.bat`'a çift tıklayın. Motor başlar ve sekmesiz bir uygulama penceresi açılır.
2. **1. Analiz (Run):** `geometries/` içinden dosya seçin veya STEP yükleyin; hız, akış tipi ve kaliteyi seçin.
   - **On kontrol (dry-run)** yaklaşık 2 saniye sürer ve hataları ağ kurmadan bulur.
   - **Analizi Baslat** ile koşum başlar. Alttaki **Canlı çıktı** panelinde son 80 satır akar; tarayıcı donmaz.
   - **Analizi Durdur** ile çalışan analiz, `mpirun`/`snappyHexMesh` dahil tüm alt süreçleriyle anında kesilir.
3. **2. Optimizasyon & Tarama:** `geometries/*.py` betiğini seçip `opt` (min/max/bütçe) veya `sweep` (değer listesi) çalıştırın.
4. **3. Kıyaslama:** İki veya daha fazla vakayı seçip yan yana metrik ve kesit görselleri alın.
5. **4. Arşiv:** `results.csv` tablosunu filtreleyin; herhangi bir vakanın raporunu açın.
6. Kenar çubuğundaki **Geçici Dosyaları Temizle** sahipsiz `/tmp` kalıntılarını siler.
   **Eski ağı sil** ise belirtilen günden eski ağır klasörleri siler; raporlar korunur.

---

## 3. CLI senaryoları

Windows'ta `cfd.bat`, Linux/macOS'ta `docker compose exec -T cfd python cfd_tool.py` kullanın.

### 3.1 İlk analiz

```bash
cfd.bat run geometries/test_pipe_internal.step --vel 2 --dry-run
```
```bash
cfd.bat run geometries/test_pipe_internal.step --vel 2
```

Koşum başlamadan önce 5 satırlık **şeffaflık kutusu** basılır: fizik, ölçek, ağ, çözücü ve çıktı. Kutudaki her
ayar bir bayrakla değiştirilebilir.

### 3.2 Manifold (çok çıkış)

```bash
cfd.bat run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
```

### 3.3 Dış akış (sürükleme)

```bash
cfd.bat run geometries/test_body_external.step --vel 10 --flow external --flow-dir +x --quality medium
```

### 3.4 Su, laminer akış, özel akışkan

```bash
cfd.bat run parca.step --vel 0.5 --fluid water
```
```bash
cfd.bat run parca.step --vel 0.05 --turb laminar
```
```bash
cfd.bat run parca.step --vel 1 --rho 870 --nu 4e-5
```

### 3.5 Hibrit optimizasyon

```bash
cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y --evals 12
```

- **Aşama 1 (keşif):** Bütçenin yarısı Latin Hypercube ile tüm tasarım uzayına dengeli dağıtılır.
  Böylece geçersiz CAD bölgesinde (1e12 ceza) körleşilmez.
- **Aşama 2 (yerel):** En iyi noktadan sınırlı yerel arama yapılır (1 parametre: Brent, 2–4 parametre: Powell).
- **Gürültü kalkanı:** Parametreler anlamlı adıma yuvarlanır (aralığın %1'i, en az 0,05). Aynı nokta tekrar
  istenirse sonuç 0 sn'de bellekten gelir.
- **Plato:** Yerel aşamada son 4 geçerli değerlendirmede iyileşme %0,5'in altındaysa erken biter.
- **Çıktılar:** `runs/<seri>_report.html` (geçmiş grafiği + tablo), `runs/<seri>_comparison.html` (en iyi 6 tasarım).

### 3.6 Tarama ve kıyaslama

```bash
cfd.bat sweep --script geometries/parametric_elbow.py --values "15,20;30,20;60,20" --vel 2 --inlet-dir -x --outlet-dir +y
```
```bash
cfd.bat compare elbow_sweep_s01_15_20 elbow_sweep_s03_60_20
```

### 3.7 Temizlik

```bash
cfd.bat clean --temp-only
```
```bash
cfd.bat clean --days 7
```
```bash
cfd.bat clean --purge-failed
```

### 3.8 Kalite ve süre

| `--quality` | Ne zaman | Tipik hücre | Not |
|---|---|---|---|
| `fast` | opt / sweep, ilk fikir | 10k–60k | Göreli sıralama için yeterli |
| `medium` | `run` varsayılanı | 60k–150k | Tasarım kararı |
| `fine` | Son doğrulama | 150k–350k | 3 sınır tabakası; kötü çıkarsa otomatik katmansız. Varsayılan timeout 900 sn |

Aynı geometri ve parametrelerle tekrar `run` çalıştırırsanız sonuç **önbellekten** gelir. Yeniden çözmek için `--force` ekleyin.

---

## 4. Parametrik `build123d` betiği yazma

```python
import os
from build123d import Cylinder, Pos, Rot, export_step

def build_geometry(length: float, diameter: float) -> str:      # parametreler mm
    if diameter >= length:
        raise ValueError("cap boydan kucuk olmali")               # optimizer FAILED + ceza ile atlar
    part = Pos(length / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(diameter / 2, length)
    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"pipe_{length:g}_{diameter:g}.step")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    export_step(part, out)
    return out                                                     # STEP yolunu dondur
```

Kurallar:
- Fonksiyon adı **`build_geometry`**. Parametre sayısı `--min/--max` sayısıyla aynı (1–4) olmalı.
- Her çağrı ayrı ve kısa ömürlü bir süreçte (30 sn sınırıyla) çalışır. OpenCASCADE belleği her seferinde tamamen iade edilir.
- Hazır şablonlar: `docs/01_CAD_BUILDER.md` (difüzör, dirsek, T-manifold).

---

## 5. Raporu yorumlama

### 5.1 ΔP<sub>total</sub> ile ΔP<sub>static</sub> farkı

- **ΔP<sub>total</sub>** (ana metrik), kütle ağırlıklı toplam basınç farkıdır: P₀ = p + ½ρ|U|².
  Bu, akışın kaybettiği **gerçek enerjidir** ve fan/pompa seçiminde kullanılır.
- **ΔP<sub>static</sub>** yalnızca statik basınç farkıdır. Kesit genişlerse (difüzör) hız düşer, statik basınç artar
  ve ΔP<sub>static</sub> **negatif** çıkabilir. Bu bir kazanç değil, kinetik enerjinin basınca dönüşmesidir.
- Düz boruda giriş hız profili düz, çıkışta gelişmiş olduğundan ΔP<sub>static</sub> > ΔP<sub>total</sub> olur. Bu beklenen bir durumdur.

### 5.2 Debi dağılımı

Raporda her çıkış için debi (L/dk), toplam içindeki pay (%Q), P₀, p ve ters akış yüzdesi tablo olarak verilir.
Tüm çıkışlar aynı ortam basıncına (p = 0) açılır. Farklı karşı basınçlı sistemler için sonucu buna göre yorumlayın.

### 5.3 Beş sağlık uyarısı

| Uyarı | Tetik | Öneri |
|---|---|---|
| **CONVERGENCE** | Son 50 iterasyonda hedef metrik %1'den fazla değişiyor veya artıklar 1e-3'ün üstünde | `--iter` değerini artırın. Sürekli salınım varsa akış gerçekten kararsızdır (ayrılma). |
| **MASS_BALANCE** | Giriş/çıkış debi farkı %1'den büyük | Yakınsama yetersiz. `--iter` artırın veya `--quality fine` deneyin. |
| **MACH** | Havada max hız 100 m/s'nin üstünde (Ma > 0,3) | Sıkıştırılamaz varsayım bozulur; sonuç yalnızca kaba fikir verir. |
| **BACKFLOW** | Bir çıkışta %0,5'ten fazla içeri akış | Çıkış kanalını uzatın; sonuç çıkış sınır şartından etkileniyor. |
| **YPLUS** | kOmegaSST: 5 < y⁺ < 30 veya y⁺ > 300; kEpsilon: y⁺ < 30 | Duvar sürtünmesi doğruluğu düşer. `fine` (katmanlı) deneyin. Göreli kıyasta tolere edilebilir. |

Bilgi kodları:
- `FAST_QUALITY`: fast modda C<sub>d</sub> yalnızca göreli kıyas içindir.
- `MESH_RESOLUTION`: hedef hücre çözünürlüğüne bütçe içinde ulaşılamadı.
- `LAYERS_DROPPED`: katmanlı ağ kalite denetiminden geçemedi.
- `MPI_FALLBACK`: paralel koşum tek çekirdeğe düştü.

---

## 6. Sık karşılaşılan `ERROR_DIGEST` kodları

Bir hata olduğunda terminale yalnızca beş satır basılır:

```
=== ERROR_DIGEST ===
STAGE     : MESH
CASE      : manifold_v3
REASON    : MESH_LEAK: Ag sizintisi: dis kutu yuzeyleri agda kaldi (1240 yuz).
LAST_LINES: ...
FIX_HINT  : Geometri kapali degil veya locationInMesh hacim disinda; CAD'i kontrol edin.
```

| Kod | Aşama | Olası neden | Çözüm |
|---|---|---|---|
| `NO_INPUT` | PREFLIGHT/CAD | Dosya yolu yanlış | Yolu proje köküne göre verin (`geometries/...`) |
| `NO_OPENFOAM` | PREFLIGHT | Docker dışında çalıştırıldı | `cfd.bat` kullanın |
| `UNIT_SANITY_CHECK` | CAD | Birim hatası | Önerilen `--scale` değerini kullanın |
| `NOT_WATERTIGHT`, `NOT_SOLID`, `MULTI_SOLID` | CAD | Açık yüzey / ayrık gövdeler | CAD'de kapatın ve birleştirin |
| `PORT_NOT_FOUND` | CAD | Verilen yönde düz ağız yok | FIX_HINT'te listelenen yönlerden seçin |
| `PORT_CONFLICT` | CAD | Giriş ve çıkış aynı yüzey | Farklı yönler verin |
| `INLET_DIR_FAIL`, `LOCATION_FAIL` | CAD | Model akışkan hacmi değil / çok ince | STEP'in iç hacim olduğunu kontrol edin |
| `CAD_EXCEPTION` | CAD | Parametrik betik hatası (`ValueError` dahil) | LAST_LINES'taki Python hatasını düzeltin |
| `MESH_LEAK` | MESH | Yüzey sızdırıyor | CAD'deki boşlukları kapatın |
| `PATCH_MISSING` | MESH | Ağız ağda kayboldu (çok küçük) | `--quality fine` veya ağzı büyütün |
| `BAD_MESH` | MESH | checkMesh başarısız | Küçük/kıvrık yüzeyleri sadeleştirin |
| `DIVERGED` | SOLVER | NaN / FPE / süreklilik patlaması | Hızı düşürün, çıkışı uzatın, `fine` deneyin |
| `TIMEOUT` | MESH/SOLVER | Sert süre sınırı | `--timeout` artırın veya `--quality fast` |
| `BUSY` | LOCK | Başka analiz çalışıyor | Bekleyin, `--wait 600` verin veya arayüzden durdurun |
| `INTERRUPTED` | ABORT | Kullanıcı durdurdu | Yeniden başlatın |

Her başarısız koşumun logları `runs/<vaka>/logs/` altında, özeti `runs/<vaka>/error.json` içinde durur.
`results.csv` dosyasına `FAILED` satırı düşer.

### Excel uyarısı

`results.csv` Excel'de açıkken analiz bitse bile araç çökmez. Şu uyarıyı görürsünüz:

```
[WARN] results.csv kilitli (Excel acik?); kayit results_pending.csv dosyasina yazildi
```

Excel'i kapattıktan sonraki ilk komutta bekleyen kayıtlar otomatik olarak birleştirilir.
