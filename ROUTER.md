# ROUTER — CFD_ENGINE AI yönlendirici (önce bunu oku, sonra YALNIZCA ilgili rehberi aç)

Kural: OpenFOAM sözlüğü YAZMA. Yalnızca (a) kısa build123d betiği, (b) tek satır CLI komutu üret.
Komutlar proje kökünden çalışır. Windows: `cfd.bat <komut>` | Docker içi: `python cfd_tool.py <komut>`.

| Kullanıcı isteği                                   | Aç                        | Üret                          |
|----------------------------------------------------|---------------------------|-------------------------------|
| "Parça/boru/dirsek/manifold çiz", parametrik model | docs/01_CAD_BUILDER.md    | geometries/<ad>.py            |
| "Analiz et", "basınç kaybı", "Cd", "tara", "optimize" | docs/02_CFD_RUNNER.md  | tek satır cfd komutu          |
| "Sonuç ne diyor", uyarı/hata yorumu, ERROR_DIGEST  | docs/03_REPORT_READER.md  | kısa mühendislik yorumu       |
| "Doğrula", "güvenilir mi", ağ bağımsızlığı, GCI    | docs/04_VALIDATION.md     | `validate` / `--mesh-study`   |

Kullanıcı CFD bilmiyor / ayar vermeden derdini anlatıyorsa: arayüzde **Asistan** sekmesini önerin veya
`cfd.bat ask "<kullanıcının cümlesi>" -g <dosya>` çalıştırın; eksik bilgiyi o sorar, modeli gerekçeyle seçer
(`--yes`: bilinmeyenlere varsayılan, `--dry-run` / `--run`). Asistanın yazdığı eşdeğer `run` komutu düzenlenebilir.

Hızlı karar:
1. Dosya .step ve içinden akış geçiyorsa  -> `--flow internal` (varsayılan). Cisim etrafından akış -> `--flow external`.
   Cidarlı (içi boş) gerçek parça da olur: iç hacim otomatik çıkarılır (`--extract-fluid auto`, kapatmak: `off`).
2. Birim mm ise hiçbir şey ekleme (`--scale 0.001` varsayılan). Metre: `--scale 1`. İnç: `--scale 0.0254`.
3. Giriş/çıkış otomatik bulunamazsa: `--inlet-dir -x --outlet-dir +x` (çoklu: `+y,-y`).
4. Önce `--dry-run` ile 2 sn ön kontrol; `PREFLIGHT OK` görünce asıl komutu çalıştır.
   Kullanıcı geometriyi görmek isterse: arayüzde "3B Önizleme" ya da `--preview-out x.npz` + `export3d x.npz`.
5. Hedef metrik: iç akış `delta_p_total_pa` (küçük iyi), dış akış `cd` (küçük iyi).
6. Dişli/vidalı, radyuslu, pahlı gerçek CAD: sadeleştirme varsayılan açıktır (`--simplify auto`); küçük delikleri de
   kapatmak için `--simplify full`, hiç dokunmamak için `--simplify off`.
7. Sınır koşulu: kullanıcı debi verdiyse `--flow-rate 12lpm` (kg/s, m3/h da olur), basınç farkı verdiyse
   `--dp 250`, aksi halde `--vel`. Çıkışlar farklı basınçtaysa `--outlet-p outlet_1=300,outlet_2=0`.
8. Fizik: Ma > 0.3, sıcaklık/ısı, gaz yoğunluğu değişiyorsa `--model compressible` (ideal gaz, `--fluid co2|he|...`,
   `--t-in`, `--p-op`, `--wall-t`/`--wall-q`). Transonik/süpersonik (Ma > 0.7, şok): `--model highmach --mach 2`.
   Emin değilsen `--model auto`.
9. Girdap kopması / salınım / başlangıç süreci: `--transient` (uzun silindir/kanat için `--quasi-2d`).
   Fan, pervane, karıştırıcı, dönen mil: `--rpm 3000 --rot-axis x` (MRF; tork ve mil gücü raporlanır).
9b. Kapalı kutu/oda, sıcak-soğuk duvar, doğal taşınım: `--flow closed --gravity -z --wall-t "-x=310,+x=290"`.
   Isıtılan katı (çip, soğutucu) dış akışta: `--solid aluminum --solid-q 15`. Su/hava serbest yüzey: `--vof "box=..."`
   (+ `--gravity -z --transient`). Rotor-stator etkileşimi: `--rot-mode ami`. Fan eğrisi: `--fan-curve "0:300,40:0"`.
   Filtre/ızgara: `--porous "box=...;dp=50@1,180@2"`. Pürüzlü boru: `--roughness 0.045 --turb kEpsilon`.
   Uygulama türü belliyse `--preset <ad>` (`cfd.bat presets`). Çok vaka: `batch vakalar.csv`. Rapor dosyası: `export <vaka>`.
10. Sonuç kritikse: `--mesh-study` (3 ağ + GCI). Kurulum şüphesinde: `validate --quick`.
11. Optimizasyon/tarama paralel çalışır (`--parallel auto`); büyük ağda snappyHexMesh de paraleldir (`--mesh-parallel auto`).

Örnek (iç akış):   cfd.bat run geometries/test_pipe_internal.step --vel 2
Örnek (manifold):  cfd.bat run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
Örnek (dişli):     cfd.bat run geometries/test_pipe_threaded.step --vel 2
Örnek (dış akış):  cfd.bat run geometries/test_body_external.step --vel 10 --flow external
Örnek (debi):      cfd.bat run geometries/test_manifold_2outlet.step --flow-rate 20lpm --outlet-p outlet_1=50,outlet_2=0 --inlet-dir -x --outlet-dir +y,-y
Örnek (ΔP):        cfd.bat run geometries/test_pipe_internal.step --dp 250
Örnek (ısı/gaz):   cfd.bat run parca.step --vel 20 --model compressible --t-in 300 --wall-t 400
Örnek (süpersonik):cfd.bat run geometries/test_body_external.step --mach 2 --flow external --model highmach --turb inviscid
Örnek (transient): cfd.bat run silindir.step --vel 0.15 --flow external --transient --quasi-2d --turb laminar
Örnek (fan, MRF):  cfd.bat run fan.step --vel 5 --rpm 3000 --rot-axis x
Örnek (kavite):    cfd.bat run kutu.step --flow closed --gravity -z --wall-t "-x=310,+x=290" --turb laminar --iter 3000
Örnek (CHT):       cfd.bat run sogutucu.step --flow external --vel 2 --solid aluminum --solid-q 15 --iter 2500
Örnek (VOF):       cfd.bat run tank.step --flow closed --gravity -z --vof "box=-50,-50,-50,50,50,0" --transient --end-time 1
Örnek (Pareto):    cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y --objectives "dp:min,q:max"
Örnek (doğrula):   cfd.bat validate --quick
Örnek (optimize):  cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y

Sonuçlar: runs/<vaka>/report.html (tek dosya), runs/<vaka>/summary.json, results.csv (tüm geçmiş).
3B etkileşimli sonuç: arayüz "3B Sonuç" sekmesi veya `cfd.bat export3d <vaka>` -> runs/<vaka>/view3d_U.html.
Hata olursa terminalde 5 satırlık ERROR_DIGEST çıkar: FIX_HINT satırını uygula, tekrar dene.
