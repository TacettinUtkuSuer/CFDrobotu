# CFD_ENGINE — Mühendislik Kullanım Kılavuzu

Bu kılavuz, aracı her gün kullanan tasarım mühendisi içindir. Kurulum için [README.md](README.md)'ye bakın.

---

## 1. CAD / STEP hazırlama kuralları

### 1.1 İç akış mı, dış akış mı?

| | İç akış (`--flow internal`, varsayılan) | Dış akış (`--flow external`) |
|---|---|---|
| STEP neyi temsil eder? | **Akışkan hacmini** (borunun içi dolu katı) **veya cidarlı gerçek parçayı** (iç hacim otomatik çıkarılır) | **Katı cismi**: aracın, kanadın, gövdenin kendisi |
| Et kalınlığı | **Çizmeyin** | Gerekmez |
| Tünel | Yok | **Çizmeyin**: araç `blockMesh` ile önde 3L, arkada 8L, yanlarda 3L tünel kurar |
| Ana metrik | ΔP<sub>total</sub> [Pa], debi dağılımı | C<sub>d</sub>, F<sub>d</sub> [N] |

> **Cidarlı (içi boş) parça doğrudan yüklenebilir.** Araç, delikli düzlemsel uç yüzeyleri (boru ağızlarını) bulur,
> bunları dışarıdan ince bir tapa ile kapatır ve kalan kapalı boşluğu akışkan hacmi olarak alır
> (`--extract-fluid auto`, varsayılan). Şeffaflık kutusunda `cidarlı parça -> akışkan hacmi çıkarıldı`, ayrıca
> `[INFO] FLUID_EXTRACTED` satırında parça ve akışkan hacimleri görünür. Davranışı değiştirmek için:
> `--extract-fluid on` (zorla) / `off` (STEP zaten akışkan hacmi). Koşul: ağızlar düz kesilmiş olmalı (flanşlı ağız olur;
> eğik/kıvrık kesilmiş ağız olmaz). Olmuyorsa iç hacmi CAD'de çıkarın ("Cavity", "Combine – Subtract").
>
> Deneme geometrisi: `geometries/test_manifold_hollow.step` (cidarlı T-manifold).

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

1. `baslat.bat`'a çift tıklayın. Motor başlar ve sekmesiz bir uygulama penceresi açılır (koyu tema; yazı tipleri
   gömülüdür, internet gerekmez). Üst çubukta motor durumu, kenar çubuğunda durum kartı ve bakım işlemleri bulunur.
2. **0. Asistan (önerilen başlangıç, CFD bilgisi gerekmez):**
   - **1 · Geometri:** dosyayı seçin/yükleyin. Asistan parçayı inceler: boyut, düz uç yüzeyler, içi boş ağızlar ve
     bunlardan iç / dış / kapalı hacim ile birim tahmini.
   - **2 · Anlatın:** ne aktığını, ne kadar aktığını ve ne öğrenmek istediğinizi kendi cümlelerinizle yazın.
     Örnekler: "Bu borudan dakikada 30 litre su geçecek, basınç kaybı?" · "Kutunun sol duvarı 40 °C, sağ duvarı
     10 °C" · "Etrafından 72 km/sa rüzgâr esiyor, sürükleme kuvveti?" · "Alüminyum çip 5 W ısı üretiyor, 2 m/s hava" ·
     "Tank yarısı su dolu, çalkalanma" · "Pompa çarkı 1450 devir/dk". Anlaşılanlar **Anladıklarım** tablosunda
     kaynağıyla (yazdığınızdan / geometriden / cevabınız / varsayıldı) görünür.
   - **Eksik bilgi** kartı: her seferinde tek soru; birim seçmeli. **Bilmiyorum** derseniz makul bir değer
     kullanılır ve *varsayıldı* olarak işaretlenir. Yazdığınız ile geometri çelişirse (ör. "kapalı tank" ama
     parçada ağızlar var) hangisinin doğru olduğu sorulur. Kapsam dışı fizik (yanma, parçacık, kaynama…) açıkça
     belirtilir.
   - **Hazır: şunu yapacağım** kartı: Re / Mach / Ra, tahmini süre ve her seçimin tek satırlık gerekçesi
     (neden laminer, neden k-ω SST, neden ideal gaz…). Altında **Analiz formuyla karşılaştırma** tablosu:
     yalnızca farklı ayarlar listelenir. Sizin elle değiştirdiğiniz veya hazır ayardan gelen değerler ✋ ile
     işaretlenir ve kutuları **boş** gelir: işaretlemezseniz korunur. Elle seçiminiz fiziksel olarak sorunluysa
     (ör. türbülanslı akışta laminer) uyarı çıkar ama yine değiştirilmez. **Seçilenleri uygula / Hepsini uygula /
     Vazgeç**; uyguladıktan sonra **Geri al** son uygulamayı tamamen geri çevirir.
   - **Başlat** kartı: 3B önizleme, ön kontrol ve analiz Analiz formundaki güncel ayarlarla (uyguladıklarınız +
     koruduklarınız) başlar; kullanılacak komut şeffaflık için gösterilir.
   - Bitince asistan **düz Türkçe sonuç** verir ("Basınç kaybı 1 800 Pa ≈ 0,018 bar …"), güven puanını yorumlar,
     uyarıları sade dille açıklar ve **sonraki adım** düğmeleri önerir (ince ağla tekrarla, daha uzun çöz, zamana
     bağlı çöz). Bunlar da önce karşılaştırma tablosunda gösterilir. Hata olursa ERROR_DIGEST yerine ne olduğunu ve
     nasıl düzeltileceğini anlatır; gerekiyorsa ilgili soruyu (birim, giriş ağzı…) yeniden sorar.
   - Asistan tamamen çevrimdışı ve kural tabanlıdır; internet / API anahtarı gerekmez.
3. **1. Analiz (Run):** `geometries/` içinden dosya seçin veya STEP yükleyin; isterseniz **Hazır ayar** seçin
   (alanlar uygulama türüne göre dolar), ardından akış tipi (iç / dış / kapalı hacim), akışkan, model ve kaliteyi seçin.
   - **Sınır koşulları** kartı: hız / debi (birim seçmeli) / basınç farkı / fan eğrisi; dış akışta hız veya Mach;
     çıkış basınçları. Kapalı hacimde yalnızca yerçekimi yönü.
   - **Isıl, zaman ve dönen bölge** kartı: giriş sıcaklığı, çalışma basıncı, duvar ısıl koşulu (sıcaklık, ısı akısı,
     yön bazlı sıcaklık), kaldırma kuvveti, zamana bağlı çözüm ve zamanla değişen giriş, **Dönen bölge (MRF / AMI)**.
   - **Gelişmiş fizik** kartı: duvar pürüzü, gözenekli bölge, iki faz (VOF), eşlenik ısı (cisim malzemesi + ısı
     üretimi), önceki çözümden devam ve başka vakadan başlangıç alanı. **Ağ bağımsızlığı** anahtarı 3 ağ + GCI çalıştırır.
   - **Toplu vaka (CSV)** bölümü: CSV yükle, önizle, paralel toplu işi başlat, toplu Excel'i indir.
   - **🧊 3B Önizleme** modeli döndürülebilir 3B olarak gösterir: giriş yeşil, çıkışlar kırmızı/turuncu, duvar yarı saydam,
     akış yönü oklarla; cidarlı parçada orijinal gövde de soluk gösterilir. Üstte boyut, hacim, Dh/Aref; altta
     ağız tablosu (Dh, alan, merkez, normal). Dosya yükleyince önizleme kendiliğinden açılır. Çalışan analizi beklemez.
   - **Ön kontrol (dry-run)** yaklaşık 2 saniye sürer ve hataları ağ kurmadan bulur.
   - **Analizi başlat** ile koşum başlar. Alttaki **Canlı çıktı** panelinde aşama göstergesi (Geometri → Ağ → Çözüm →
     Rapor), çözücü ilerleme çubuğu (iterasyon veya zamana bağlıda benzetim süresi %) ve son 80 satır akar; tarayıcı dönmez. Bitince **Sonuçları aç**
     özet metrik kartlarını, güven puanını ve tavsiyeleri, sağlık denetimlerini, 3B sahneyi ve tam raporu gösterir;
     **PDF / XLSX oluştur** düğmeleri raporu indirilebilir dosyaya çevirir.
   - **Durdur** ile çalışan analiz, `mpirun`/`snappyHexMesh` dahil tüm alt süreçleriyle anında kesilir.
4. **2. 3B Sonuç:** Biten her vakanın etkileşimli 3B sahnesi: renk alanı |U| veya p; katmanlar duvar/cisim yüzeyi
   (p seçiliyken duvar basınç dağılımı), X/Y/Z merkez kesitleri ve hıza göre renkli akım çizgileri; duvar saydamlığı ve
   renk kırpma sürgüleri. **Paylaşılabilir HTML hazırla** ile internetsiz her tarayıcıda açılan tek dosya üretilir.
   Canlı çıktıdaki **Raporu göster** düğmesi de 3B sahneyi raporun üstünde açar.
5. **3. Optimizasyon & Tarama:** `geometries/*.py` betiğini seçip `opt` (min/max/bütçe, tek amaç / hedef değer
   veya çok amaçlı Pareto), `sweep` (değer listesi) veya **Hassasiyet** (tornado) çalıştırın; Pareto/tornado
   raporları aynı sekmede açılır.
6. **4. Kıyaslama:** İki veya daha fazla vakayı seçip yan yana metrik ve kesit görselleri alın.
7. **5. Arşiv:** `results.csv` tablosunu filtreleyin, tümünü Excel'e aktarın; herhangi bir vakanın raporunu (ve
   isterseniz 3B sahnesini) açın.
8. **6. Doğrulama:** hızlı / tam / seçili doğrulama paketini çalıştırır, sapma tablosunu gösterir.
9. Kenar çubuğundaki **Geçici Dosyaları Temizle** sahipsiz `/tmp` kalıntılarını siler.
   **Eski ağı sil** ise belirtilen günden eski ağır klasörleri siler; raporlar korunur.

---

## 3. CLI senaryoları

Windows'ta `cfd.bat`, Linux/macOS'ta `docker compose exec -T cfd python cfd_tool.py` kullanın.

### 3.0 Asistan ile (CFD bilgisi gerekmez)

```bash
cfd.bat ask "borudan dakikada 30 litre su geçiyor, basınç kaybı ne kadar?" -g geometries/test_pipe_internal.step
```
Eksik bilgi varsa terminalde tek tek sorar (boş Enter = bilmiyorum -> varsayılan). Etkileşimsiz kullanım:
`-a id=değer` ile cevap verin (`-a "inflow=30 lpm" -a inlet_dir=-x -a "hot_wall=-x 40 C"`, `id=?` = bilmiyorum) veya
`--yes` ile tüm bilinmeyenlere varsayılanı kullandırın. Asistan anladıklarını, kararlarını gerekçeleriyle ve
**eşdeğer `run` komutunu** yazar; `--dry-run` ön kontrolü, `--run` analizi de başlatır. Sorular cevaplanmadan ve
`--yes` verilmeden çağrılırsa soru listesini yazıp 2 koduyla çıkar (betiklerde güvenli).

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

### 3.2b Cidarlı (içi boş) parça

```bash
cfd.bat run geometries/test_manifold_hollow.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
```

İç hacim otomatik çıkarılır; sonuç `test_manifold_2outlet` (akışkan hacmi modeli) ile aynıdır.

### 3.2c Dişli / vidalı / radyuslu parça (sadeleştirme)

```bash
cfd.bat run geometries/test_pipe_threaded.step --vel 2
```
```bash
cfd.bat run geometries/test_bolt_threaded.step --vel 10 --flow external --simplify full
```

- `--simplify auto` (varsayılan): helisel diş yüzeyleri bulunur. Dış diş anma çapında silindirle, iç diş düz delikle
  doldurulur. Köşegenin %1'inden küçük radyus/pahlar kaldırılır.
- `--simplify full`: ek olarak köşegenin %2'sinden küçük çaplı delikler kapanır. `--simplify-size 0.8` eşiği mm olarak verir.
- `--simplify off`: geometri olduğu gibi ağa girer (diş başına binlerce hücre ve kötü kalite riski).
- Sadeleştirme akışkan hacmi çıkarmadan önce yapılır: uçları dişli cidarlı boru doğrudan çözülür.
- Ne kaldırıldığı `[INFO] SIMPLIFIED:` satırında ve önizlemede (orijinal parça yarı saydam) görünür.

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

### 3.4b Sınır koşulları: hız, debi, basınç farkı, çıkış basınçları

Tam olarak birini verin: `--vel`, `--mach`, `--flow-rate`, `--dp`.

```bash
cfd.bat run parca.step --flow-rate 12lpm
```
```bash
cfd.bat run parca.step --flow-rate 0.02kg/s --model compressible
```
```bash
cfd.bat run parca.step --dp 250
```
```bash
cfd.bat run geometries/test_manifold_2outlet.step --flow-rate 20lpm --outlet-p outlet_1=50,outlet_2=0 --inlet-dir -x --outlet-dir +y,-y
```
- Debi birimleri: `lpm`, `lps`, `m3/s`, `m3/h`, `kg/s`, `kg/h` (birimsiz sayı = m³/s). Birden çok girişte debi ağız
  alanına göre bölünür. Kütle debisi sıkıştırılamazda ρ ile hacimsele çevrilir.
- `--dp`: giriş toplam basıncı - çıkış basıncı (gösterge, Pa). `--dp-type static` statik fark ister. Debi sonuçtur.
- `--outlet-p`: her çıkışın gösterge basıncı. Farklı basınçlarda bir çıkıştan ters akış olabilir (BACKFLOW).
- Raporun ağız tablosu her giriş/çıkışın debi, statik/toplam basınç (ve sıkıştırılabilirde sıcaklık) değerini verir.

### 3.4c Sıkıştırılabilir akış, ideal gaz, ısı transferi

```bash
cfd.bat run parca.step --vel 40 --model compressible --fluid air --t-in 300 --p-op 200000
```
```bash
cfd.bat run esanjor.step --flow-rate 0.01kg/s --model compressible --wall-t 380
```
```bash
cfd.bat run parca.step --vel 5 --model compressible --fluid co2 --wall-q 1500
```
- `compressible`: rhoSimpleFoam (kararlı) / rhoPimpleFoam (`--transient`), ideal gaz ρ = p/(RT), enerji denklemi.
  Gazlar: air, n2, o2, co2, he, h2, ch4, ar; `water` sabit yoğunluklu sıvı + enerji. Özel gaz:
  `--gas-mw 28.96 --gas-cp 1005 --gas-mu 1.8e-5 --gas-pr 0.71`.
- `--p-op` mutlak çalışma (çıkış) basıncıdır; raporda basınçlar gösterge (p - p_op) olarak verilir.
- `--wall-t` sabit sıcaklık, `--wall-q` ısı akısı (W/m², + akışkana). Hiçbiri yoksa duvar adyabatiktir.
- `--model auto`: Ma < 0.3 sıkıştırılamaz, 0.3-0.7 compressible, üstü highmach; duvar ısısı varsa compressible.

### 3.4d Yüksek Mach (transonik / süpersonik)

```bash
cfd.bat run govde.step --mach 2 --flow external --model highmach --turb inviscid
```
- rhoCentralFoam (Kurganov merkezi şema, şok yakalama), daima zamana bağlı; varsayılan bitiş 2 akış geçişi,
  Courant 0.2. Dış akışta tünel kısaltılır (önde 1L, arkada 4L, yanda 2L), süpersonik çıkış sıfır gradyanlıdır.
- Raporda max Ma, Mach kesiti ve Cd verilir. Ayrıntılı sınır tabakası gerekmiyorsa `--turb inviscid` hızlıdır.
- Dönen bölge (MRF) bu çözücüyle kullanılamaz.

### 3.4e Zamana bağlı (transient) ve girdap kopması

```bash
cfd.bat run silindir.step --vel 0.15 --flow external --transient --quasi-2d --turb laminar --end-time 8
```
- pimpleFoam / rhoPimpleFoam; Δt Courant sayısına göre uyarlanır (`--max-co 0.9`).
- Değerler son yarının zaman ortalamasıdır; dış akışta Cl sinyalinden **Strouhal** (FFT) ve Cl rms çıkar.
- `--quasi-2d`: uzun cisimler (silindir, kanat kesiti) için ince açıklıklı, kayma duvarlı tünel; çok daha az hücre.
- STEADY_STATE uyarısı, son %20 sürede metrik hâlâ kayıyorsa çıkar: `--end-time` artırın.

### 3.4f Dönen parça (fan, pervane, karıştırıcı — MRF)

```bash
cfd.bat run fan_kanal.step --vel 5 --rpm 3000 --rot-axis x --rot-origin 0,0,0 --rot-radius 60
```
- Hareketli referans çerçevesi (MRF, donmuş rotor): dönen silindir bölgesindeki duvarlar `body_rotor` olur.
- Varsayılan: eksen = akış yönü, merkez = sınır kutusu merkezi, yarıçap parçayı kapsar (model biriminde, mm).
- Raporda eksen etrafındaki tork [N·m] ve mil gücü [W] verilir. Pozitif güç = milden akışkana (pompa/fan).
- Yön sağ el kuralıdır: başparmak eksen yönünde, parmaklar dönme yönünde.

### 3.4g Ağ bağımsızlığı (mesh study)

```bash
cfd.bat run parca.step --vel 2 --mesh-study
```
- Kaba / orta / ince üç ağ (taban hücre boyu 1.96 / 1.4 / 1.0 kat) çözülür. Celik (2008) GCI yöntemiyle gözlenen
  mertebe, Richardson ekstrapolasyonu ve GCI_ince yüzdesi `runs/<vaka>_mesh_study.html` raporuna yazılır.
- GCI_ince < %5: sonuç ağdan bağımsız sayılır. Salınımlı/ıraksayan durumda kaliteyi yükseltin.

### 3.4h Doğrulama paketi

```bash
cfd.bat validate --quick
```
```bash
cfd.bat validate
```
- Hızlı paket (~3 dk): laminer boru (Shah), debi ve basınç sınır koşulları, ısı/enerji dengesi.
- Hızlı paket (~3 dk) ayrıca gözenekli tapa, fan eğrisi ve zamanla değişen giriş (rampa) vakalarını içerir.
- Tam paket: türbülanslı boru (Colebrook), pürüzlü boru, küre Cd, Mach 2 koni (Taylor-Maccoll), süpersonik lüle
  (izantropik), silindir Re 100 (Strouhal), dönen küre (MRF ve AMI, Stokes torku), doğal taşınım kavitesi (Ra 1e5),
  VOF hidrostatik, eşlenik ısı (ısıtılan küre). Sapma raporu: `runs/validation_report.html`.
  Ayrıntı: `docs/04_VALIDATION.md`. Rapor birikimlidir: tek vaka koşmak diğerlerinin son sonucunu silmez.

### 3.4i Hazır ayarlar (preset)

```bash
cfd.bat presets
```
```bash
cfd.bat run boru.step --preset su-borusu --flow-rate 30lpm
```
- `hava-kanali`, `su-borusu`, `fan`, `supersonik-lule`, `elektronik-sogutma`, `dis-aero`, `girdap`, `isi-esanjoru`.
- Hazır ayar yalnızca varsayılanları değiştirir; komut satırında verdiğiniz her bayrak onu ezer. Sınır koşulu
  bilerek hazır ayara konmaz (her preset önerilen koşulu listeler). Arayüzde "Hazır ayar" seçici aynı işi yapar.

### 3.4j Pürüzlülük, gözenekli bölge, fan eğrisi, zamanla değişen giriş

```bash
cfd.bat run boru.step --flow-rate 30lpm --turb kEpsilon --roughness 0.045
```
```bash
cfd.bat run kanal.step --vel 1 --porous "box=40,-10,-10,60,10,10;dp=50@1,180@2"
```
```bash
cfd.bat run kanal.step --fan-curve "0:300,20:200,40:0"
```
```bash
cfd.bat run kanal.step --flow-rate 10lpm --transient --end-time 2 --inlet-table "rampa:0.5"
```
- `--roughness ks` [mm]: duvar fonksiyonuna kum pürüzü (çelik ~0,045, döküm ~0,26). k-ε önerilir (k-ω SST pürüzlü
  duvarda sürtünmeyi ~%15 düşük verir; doğrulamada k-ε %-8,6).
- `--porous`: kutu (model birimi) içinde Darcy-Forchheimer bölgesi. `d=..;f=..` katsayıları veya ölçülmüş
  `dp=Pa@m/s` çiftleri (katsayılar otomatik uydurulur, `len=` kalınlık). `dir=x` ana yön, yanal direnç ×1000.
- `--fan-curve "Q[L/dk]:p[Pa],..."`: girişte fan basınç artışı eğrisi; çalışma noktası (debi, basınç) sonuçtan çıkar.
- `--inlet-table`: sınır koşulu değerinin zamana göre çarpanı. `t:f,...` tablo, `rampa:süre`, `puls:genlik,Hz[,ort]`.
  Yalnızca `--transient` ile.

### 3.4k Doğal taşınım, kapalı hacim ve kaldırma kuvveti

```bash
cfd.bat run kutu.step --flow closed --gravity -z --wall-t "-x=310,+x=290" --turb laminar --iter 3000
```
- `--flow closed`: giriş/çıkışsız hacim (oda, kutu, kavite). Düz duvarlar yönlerine göre `wall_px`, `wall_mx`, …
  olarak ayrılır; `--wall-t "-x=310,+x=290"` her yöne ayrı sıcaklık verir (verilmeyenler adyabatik).
- `--gravity -z` (veya `0,0,-9.81`): buoyantSimpleFoam / buoyantPimpleFoam (p_rgh). Gazda ideal gaz, suda Boussinesq.
- Rapor: ortalama Nusselt (sıcak ve soğuk duvar; ikisi eşit olmalı = enerji dengesi), Rayleigh, duvar başına ısı ve
  ortalama basınç. Ra > 1e9 türbülanslı rejimdir (k-ω SST).
- İç akışta `--gravity` karışık taşınım (ısıtılan dikey kanal) için de kullanılabilir.

### 3.4l Kavitasyon göstergesi (su)

Su ile her iç akışta en düşük mutlak basınç izlenir: `p_min_abs_pa`, buhar basıncı (Antoine, T_giriş'te),
kavitasyon sayısı σ ve pay. `CAVITATION` uyarısı p_min < p_buhar (kavitasyon var) veya pay < 0,2·p_op (risk) olduğunda
çıkar. Tek fazlı çözücü buharı modellemez: uyarı varsa `--p-op` yükseltin veya geometriyi yumuşatın.

### 3.4m İki faz su/hava (VOF, serbest yüzey)

```bash
cfd.bat run tank.step --flow closed --gravity -z --vof "box=-50,-50,-50,50,50,-10" --transient --end-time 2
```
```bash
cfd.bat run kanal.step --vel 0.5 --gravity -z --vof "inlet=water" --transient --end-time 5
```
- interFoam; `box=` başlangıçta suyla dolu kutu (model birimi), `inlet=water|air` girişten gelen faz.
- Rapor: toplam sıvı hacmi ve değişimi (korunum denetimi), kapalı hacimde duvar ortalama basınçları.
- Zaman adımı hem Co hem arayüz Courant sayısıyla (maxAlphaCo) sınırlanır; varsayılan 0,5.

### 3.4n Kayan ağ (AMI) ile dönen parça

```bash
cfd.bat run pervane_kanal.step --vel 2 --rpm 600 --rot-mode ami --end-time 0.5
```
- `--rot-mode ami`: rotor bölgesi gerçekten döner (createBaffles ile cyclicAMI arayüzü, solidBody hareketi).
  Rotor-stator etkileşimi ve zamana bağlı tork için. MRF'den ~10 kat yavaştır; kararlı ortalama için MRF yeterlidir.
- Zamana bağlı çözüm otomatik açılır. Kaldırma kuvvetiyle birlikte kullanılamaz.

### 3.4o Eşlenik ısı transferi (CHT): ısıtılan katı cisim

```bash
cfd.bat run sogutucu.step --flow external --vel 2 --solid aluminum --solid-q 15 --iter 2500
```
- Dış akışta cisim ısı ileten katı bölge olur (chtMultiRegionSimpleFoam). Malzeme: `aluminum`, `copper`, `steel`,
  `plastic` veya `"k=16,rho=7900,cp=500"`. `--solid-q` katıda üretilen toplam ısı [W] (çip, direnç).
- Ağ: cisim snappyHexMesh'te `solid` hücre bölgesi, geri kalanı `fluid`; `splitMeshRegions` iki bölgeye ayırır.
  Arayüzde sıcaklık ve ısı akısı süreklidir (turbulentTemperatureCoupledBaffleMixed).
- Rapor: katı T_max / T_ort, yüzey ortalama T, arayüzden geçen ısı (= kaynak, `CHT_BALANCE` denetimi), cisim h ve Nu.
- Katının ısıl zaman sabiti uzundur: en az 2000-3000 iterasyon verin. Çözüm tek çekirdekte koşar (ağ paralel).
- Şimdilik kararlı ve dış akış içindir; kaldırma, dönen bölge, gözenekli bölge ile birlikte kullanılamaz.

### 3.4p Devam etme ve başlangıç alanı

```bash
cfd.bat run parca.step --vel 2 --iter 500 --resume
```
```bash
cfd.bat run parca.step --vel 2 --quality fine --init-from parca_medium
```
- `--resume`: aynı vaka adının son zaman klasöründen ve kayıtlı ağından devam eder (`--iter` kadar ek iterasyon).
  Zaman aşımı veya hata ile kesilen koşumların kısmi çözümü `runs/<vaka>/case` altına kaydedilir; buradan devam edilir.
- `--init-from <vaka>`: başka bir vakanın son çözümü mapFields ile başlangıç alanı olur (kaba ağ -> ince ağ,
  benzer hız). Yamalar uyuşmazsa `MAPFIELDS_SKIPPED` bilgisiyle standart başlangıca dönülür.

### 3.4q Toplu vaka (CSV) ve dışa aktarım

```bash
cfd.bat batch docs/ornek_vakalar.csv --parallel auto
```
```bash
cfd.bat export kanal_v3 --pdf --xlsx
```
```bash
cfd.bat export --results
```
- CSV sütunları: `name, source` + CLI seçenek adları (`vel, flow_rate, dp, model, fluid, quality, turb, iter,
  wall_t, solid, …`). Ayırıcı `;` veya `,`; `#` ile başlayan satırlar yorumdur. Satırlar paralel çözülür;
  `runs/<ad>_batch.csv/.xlsx` toplu tablo ve kıyaslama raporu üretilir.
- `export`: vaka raporu PDF (özet + grafik + kesit sayfaları) ve Excel (özet, ayarlar, ağızlar, uyarılar, geçmiş).
  `--results`: tüm `results.csv` -> `runs/results.xlsx`. Arayüzde sonuç panosundaki düğmeler aynı işi yapar.

### 3.4r Güven puanı ve model danışmanı

Her sonuçta 0-100 **güven puanı** (Yüksek ≥ 75, Orta ≥ 50, Düşük) ve düşüş gerekçeleri yazılır: sağlık uyarıları,
ağ kalitesi, aynı fizik sınıfının doğrulama paketinde geçip geçmediği, varsa `--mesh-study` GCI değeri.
`[TAVSİYE]` satırları (model danışmanı) Re/Mach rejimi, türbülans modeli, yarı-2B, girdap kopması, y+, yakınsama,
kavitasyon vb. için öneri verir; hiçbir ayarı kendiliğinden değiştirmez.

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
- **Paralellik:** `--parallel auto` (varsayılan) keşif noktalarını aynı anda çözer. 8 çekirdekli makinede fast
  kalitede 7 vaka × 1 çekirdek; medium kalitede 3 vaka × 2 çekirdek; boş bellek yetmezse daha az vaka.
  `--parallel 4` sayıyı sabitler, `--parallel 1` sıralı çalışır. Yerel arama sıralıdır (tüm çekirdekler tek vakada).
  Canlı çıktıda her satırın başında vaka etiketi bulunur (`[e003] ...`).

### 3.5b Amaç fonksiyonu, ters tasarım, Pareto ve hassasiyet

```bash
cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y --objective "q:max"
```
```bash
cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --dp 50 --inlet-dir -x --outlet-dir +y --objective "dp:target=1.0"
```
```bash
cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y --objectives "dp:min,q:max"
```
```bash
cfd.bat sens --script geometries/parametric_elbow.py --base 30,20 --delta 10 --names aci,yaricap --vel 2 --inlet-dir -x --outlet-dir +y
```
- `--objective`: `dp` (varsayılan iç), `cd` (varsayılan dış), `q`, `t_out`, `heat`, `torque`, `mach_max`,
  `share:outlet_1` … ve `:min | :max | :target=değer` (ters tasarım: hedefe en yakın geometri).
- `--objectives`: çok amaçlı; LHS ile tüm bütçe keşfedilir, baskın olmayan tasarımlar (Pareto cephesi) ve diz
  noktası `runs/<seri>_pareto.html` raporunda.
- `sens`: her parametre ±%delta ile çözülür; tornado grafiği ve duyarlılık sırası `runs/<seri>_tornado.html`.

### 3.6 Tarama ve kıyaslama

```bash
cfd.bat sweep --script geometries/parametric_elbow.py --values "15,20;30,20;60,20" --vel 2 --inlet-dir -x --outlet-dir +y
```
```bash
cfd.bat compare elbow_sweep_s01_15_20 elbow_sweep_s03_60_20
```

### 3.6b 3B görünüm ve paylaşım

```bash
cfd.bat run geometries/test_manifold_hollow.step --vel 2 --inlet-dir -x --outlet-dir +y,-y --preview-out runs/_ui/onizleme.npz
```
```bash
cfd.bat export3d runs/_ui/onizleme.npz
```
```bash
cfd.bat export3d test_manifold_hollow
```

İlk komut analiz yapmadan geometriyi hazırlar ve önizleme verisini yazar. `export3d` bu veriyi veya bir vakanın
`view3d.npz` sonucunu, plotly.js gömülü tek dosya HTML'e çevirir (`view3d_U.html`, `view3d_p.html`, ~5 MB).
İnternet gerekmez; e-postayla paylaşılabilir.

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

Çekirdek sayısı (`--cores auto`) ağ tahminine göre seçilir: ~20k hücre başına 1 çekirdek, en fazla fiziksel çekirdek − 1
(üst sınır 32, `CFD_MAX_CORES` ile değişir). 60k hücrenin üzerinde snappyHexMesh de paralel çalışır (`--mesh-parallel`).

Aynı geometri ve parametrelerle tekrar `run` çalıştırırsanız sonuç **önbellekten** gelir. Yeniden çözmek için `--force` ekleyin.

---

## 4. Parametrik `build123d` betiği yazma

```python
import os
from build123d import Cylinder, Pos, Rot, export_step

def build_geometry(length: float, diameter: float) -> str:      # parametreler mm
    if diameter >= length:
        raise ValueError("çap boydan küçük olmalı")               # optimizer FAILED + ceza ile atlar
    part = Pos(length / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(diameter / 2, length)
    out = os.path.join(os.environ.get("CFD_GEOM_OUT", "geometries/_gen"), f"pipe_{length:g}_{diameter:g}.step")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    export_step(part, out)
    return out                                                     # STEP yolunu döndür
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

### 5.3 Sağlık uyarıları

| Uyarı | Tetik | Öneri |
|---|---|---|
| **CONVERGENCE** | Son 50 iterasyonda hedef metrik %1'den fazla değişiyor veya artıklar 1e-3'ün üstünde | `--iter` değerini artırın. Sürekli salınım varsa akış gerçekten kararsızdır (ayrılma). |
| **MASS_BALANCE** | Giriş/çıkış debi farkı %1'den büyük | Yakınsama yetersiz. `--iter` artırın veya `--quality fine` deneyin. |
| **MACH** | Sıkıştırılamazda max hız 100 m/s'nin üstünde (Ma > 0,3); compressible'da max Ma > 0,8 | `--model compressible` veya `--model highmach` kullanın. |
| **STEADY_STATE** | Zamana bağlıda son %20 sürede metrik hâlâ kayıyor | `--end-time` artırın. |
| **END_TIME** | Benzetim bitiş zamanına ulaşmadan zaman aşımı | `--timeout` artırın; sonuç kısmidir. |
| **ENERGY_BALANCE** | Duvar ısısı ile ṁ·cp·ΔT farkı %5'ten büyük | Yakınsama yetersiz; `--iter` artırın. |
| **LAMINAR_RE** | `--turb laminar` iken iç akış Re > 2300 | `--turb kOmegaSST` kullanın. |
| **BACKFLOW** | Bir çıkışta %0,5'ten fazla içeri akış | Çıkış kanalını uzatın; sonuç çıkış sınır şartından etkileniyor. |
| **CAVITATION** | Su: en düşük mutlak basınç buhar basıncının altında veya pay < 0,2·p_op | `--p-op` yükseltin, köşeleri yuvarlatın, hızı düşürün. |
| **CHT_BALANCE** | Eşlenik ısı: arayüzden geçen ısı katı kaynağından %5'ten fazla farklı | Katı henüz oturmadı: `--iter` artırın veya `--resume`. |
| **YPLUS** | kOmegaSST: 5 < y⁺ < 30 veya y⁺ > 300; kEpsilon: y⁺ < 30 | Duvar sürtünmesi doğruluğu düşer. `fine` (katmanlı) deneyin. Göreli kıyasta tolere edilebilir. |

Bilgi kodları:
- `FAST_QUALITY`: fast modda C<sub>d</sub> yalnızca göreli kıyas içindir.
- `MESH_RESOLUTION`: hedef hücre çözünürlüğüne bütçe içinde ulaşılamadı.
- `LAYERS_DROPPED`: katmanlı ağ kalite denetiminden geçemedi.
- `MPI_FALLBACK`: paralel koşum tek çekirdeğe düştü.
- `MODEL_AUTO`: `--model auto` seçimini ve gerekçesini yazar.
- `QUASI_2D`: açıklık ekseni ve tünel kalınlığı.
- `ROTOR_NO_WALL`: dönen bölgede duvar yok; tork hesaplanmaz.

---

## 6. Sık karşılaşılan `ERROR_DIGEST` kodları

Bir hata olduğunda terminale yalnızca beş satır basılır:

```
=== ERROR_DIGEST ===
STAGE     : MESH
CASE      : manifold_v3
REASON    : MESH_LEAK: Ağ sızıntısı: dış kutu yüzeyleri ağda kaldı (1240 yüz).
LAST_LINES: ...
FIX_HINT  : Geometri kapalı değil veya locationInMesh hacim dışında; CAD'i kontrol edin.
```

| Kod | Aşama | Olası neden | Çözüm |
|---|---|---|---|
| `NO_INPUT` | PREFLIGHT/CAD | Dosya yolu yanlış | Yolu proje köküne göre verin (`geometries/...`) |
| `NO_OPENFOAM` | PREFLIGHT | Docker dışında çalıştırıldı | `cfd.bat` kullanın |
| `UNIT_SANITY_CHECK` | CAD | Birim hatası | Önerilen `--scale` değerini kullanın |
| `NOT_WATERTIGHT`, `NOT_SOLID`, `MULTI_SOLID` | CAD | Açık yüzey / ayrık gövdeler | CAD'de kapatın ve birleştirin |
| `PORT_NOT_FOUND` | CAD | Verilen yönde düz ağız yok | FIX_HINT'te listelenen yönlerden seçin |
| `PORT_CONFLICT` | CAD | Giriş ve çıkış aynı yüzey | Farklı yönler verin |
| `INLET_DIR_FAIL`, `LOCATION_FAIL` | CAD | Model akışkan hacmi değil / çok ince | Cidarlı parçaysa `--extract-fluid on`; değilse STEP'in iç hacim olduğunu kontrol edin |
| `NO_OPENING`, `NO_CAVITY`, `EXTRACT_FAIL` | CAD | `--extract-fluid on`: düz delikli ağız / kapalı boşluk yok | Ağızları düz kesin veya iç hacmi CAD'de çıkarın |
| `CAD_EXCEPTION` | CAD | Parametrik betik hatası (`ValueError` dahil) | LAST_LINES'taki Python hatasını düzeltin |
| `MESH_LEAK` | MESH | Yüzey sızdırıyor | CAD'deki boşlukları kapatın |
| `PATCH_MISSING` | MESH | Ağız ağda kayboldu (çok küçük) | `--quality fine` veya ağzı büyütün |
| `BAD_MESH` | MESH | checkMesh başarısız | Küçük/kıvrık yüzeyleri sadeleştirin |
| `DIVERGED` | SOLVER | NaN / FPE / süreklilik patlaması | Hızı düşürün, çıkışı uzatın, `fine` deneyin |
| `TIMEOUT` | MESH/SOLVER | Sert süre sınırı | `--timeout` artırın veya `--quality fast` |
| `BUSY` | LOCK | Başka analiz çalışıyor | Bekleyin, `--wait 600` verin veya arayüzden durdurun |
| `INTERRUPTED` | ABORT | Kullanıcı durdurdu | Yeniden başlatın |
| `BAD_OPTION` | PREFLIGHT | Çelişen seçenek (ör. kapalı hacimde `--vel`, `--solid` ile `--transient`) | REASON satırına göre düzeltin |
| `POROUS_EMPTY`, `ROTOR_EMPTY`, `SOLID_EMPTY` | MESH | Bölge kutusu / silindir / cisim hiç hücre içermiyor | Koordinatları (model birimi) veya `--quality` kontrol edin |
| `CHT_SPLIT` | MESH | Akışkan/katı arayüzü oluşmadı | Cismin kapalı katı olduğunu kontrol edin |

Her başarısız koşumun logları `runs/<vaka>/logs/` altında, özeti `runs/<vaka>/error.json` içinde durur.
`results.csv` dosyasına `FAILED` satırı düşer.

### Excel uyarısı

`results.csv` Excel'de açıkken analiz bitse bile araç çökmez. Şu uyarıyı görürsünüz:

```
[WARN] results.csv kilitli (Excel açık?); kayıt results_pending.csv dosyasına yazıldı
```

Excel'i kapattıktan sonraki ilk komutta bekleyen kayıtlar otomatik olarak birleştirilir.
