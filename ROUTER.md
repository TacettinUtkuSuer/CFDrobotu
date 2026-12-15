# ROUTER — CFD_ENGINE AI yonlendirici (once bunu oku, sonra YALNIZCA ilgili rehberi ac)

Kural: OpenFOAM sozlugu YAZMA. Yalnizca (a) kisa build123d betigi, (b) tek satir CLI komutu uret.
Komutlar proje kokunden calisir. Windows: `cfd.bat <komut>` | Docker ici: `python cfd_tool.py <komut>`.

| Kullanici istegi                                   | Ac                        | Uret                          |
|----------------------------------------------------|---------------------------|-------------------------------|
| "Parca/boru/dirsek/manifold ciz", parametrik model | docs/01_CAD_BUILDER.md    | geometries/<ad>.py            |
| "Analiz et", "basinc kaybi", "Cd", "tara", "optimize" | docs/02_CFD_RUNNER.md  | tek satir cfd komutu          |
| "Sonuc ne diyor", uyari/hata yorumu, ERROR_DIGEST  | docs/03_REPORT_READER.md  | kisa muhendislik yorumu       |

Hizli karar:
1. Dosya .step ve icinden akis geciyorsa  -> `--flow internal` (varsayilan). Cisim etrafindan akis -> `--flow external`.
   Cidarli (ici bos) gercek parca da olur: ic hacim otomatik cikarilir (`--extract-fluid auto`, kapatmak: `off`).
2. Birim mm ise hicbir sey ekleme (`--scale 0.001` varsayilan). Metre: `--scale 1`. Inc: `--scale 0.0254`.
3. Giris/cikis otomatik bulunamazsa: `--inlet-dir -x --outlet-dir +x` (coklu: `+y,-y`).
4. Once `--dry-run` ile 2 sn on kontrol; `PREFLIGHT OK` gorunce asil komutu calistir.
   Kullanici geometriyi gormek isterse: arayuzde "3B Onizleme" ya da `--preview-out x.npz` + `export3d x.npz`.
5. Hedef metrik: ic akis `delta_p_total_pa` (kucuk iyi), dis akis `cd` (kucuk iyi).

Ornek (ic akis):   cfd.bat run geometries/test_pipe_internal.step --vel 2
Ornek (manifold):  cfd.bat run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
Ornek (dis akis):  cfd.bat run geometries/test_body_external.step --vel 10 --flow external
Ornek (optimize):  cfd.bat opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --inlet-dir -x --outlet-dir +y

Sonuclar: runs/<vaka>/report.html (tek dosya), runs/<vaka>/summary.json, results.csv (tum gecmis).
3B etkilesimli sonuc: arayuz "3B Sonuc" sekmesi veya `cfd.bat export3d <vaka>` -> runs/<vaka>/view3d_U.html.
Hata olursa terminalde 5 satirlik ERROR_DIGEST cikar: FIX_HINT satirini uygula, tekrar dene.
