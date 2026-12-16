# CLAUDE.md — CFD_ENGINE kalici yasalari

## 1. `CODE` tetikleyici kilidi (KESIN)
- Kullanici mesaji (bastaki bosluklar haric) buyuk harfle `CODE` ile BASLAMIYORSA: dosya olusturma/duzenleme/silme,
  diski degistiren Bash ve git commit/merge YASAK. Yalnizca salt-okunur inceleme, soru yanitlama, plan.
  Yanitin sonunda uygulamak icin yazilmasi gereken `CODE ...` komutunu tek satirla belirt.

## 2. Otomatik `main` merge kurali
Her `CODE` gorevinde:
1. `.gitignore` aktif olmali (runs/, results*.csv, *.tar*, geometries/*.step|*.stl, __pycache__/ izlenmez).
2. Degisiklikler `task/<kisa-ad>` dalinda yapilir; dogrulama testleri terminalde bizzat kosulur.
3. Testler gecince commit -> `git checkout main` -> `git merge --no-ff --no-edit task/<kisa-ad>` -> `git branch -d task/<kisa-ad>`.
   `origin` erisilebilirse `git push origin main` (bulut oturumunda ayrica oturum dalina da push edilir).
4. Gorev sonunda aktif dal `main`, `git status` temiz.

## 3. Kalici hafiza ve dogrudan disk modu
- Bu dosya her fazda guncellenir (faz tablosu asagida). Kod sohbete dokulmez; dosya araclariyla diske yazilir.
- Sohbette yalnizca dosya listesi, test ozeti ve main merge commit bilgisi raporlanir.

## 5 temel muhendislik felsefesi
1. **Sifir tekrar / minimum token:** OpenFOAM sozlukleri `master_template/` icinde sabittir (setup_tool.py uretir);
   regex yama gruplari (`"inlet.*"`, `"outlet.*"`, `"(wall|body).*"`, `"tunnel.*"`) ve `{{PLACEHOLDER}}` ile doldurulur.
   AI bir daha OpenFOAM sozlugu yazmaz; yalnizca build123d betigi veya tek satir CLI uretir.
2. **Akilli varsayilanlar + tam seffaflik:** dosya + hiz yeterli; 5 satirlik ozet kutusu; her ayar bayrakla ezilir.
3. **Sifir bas agrisi:** sert timeout, fallback, iraksama bekcisi, 5 satirlik `ERROR_DIGEST`; arac asla cokmez.
4. **Sismeyen, izole, moduler mimari:** `core/` tek sorumluluklu; OCC/VTK isleri kisa omurlu alt sureclerde.
5. **Kisitli sirket agina uyum:** GPU yok, CPU; Docker motoru + canli kod; cevrimdisi .tar.gz tasima.

## Mimari notlar (ogrenilenler)
- OpenFOAM `etc/bashrc` konumsal argumanlari yorumlar/calistirir: daima `set --` ile ARGUMANSIZ source et
  (entrypoint.sh ve core/cfd.py:ensure_openfoam_env). `docker compose exec` entrypoint'i calistirmaz; cfd_tool
  ortami kendisi yukler.
- `checkMesh` cikis kodu guvenilmez: tam log metni taranir (Failed / skewness > 8 / non-ortho > 85).
- trapFpe satiri ("Floating point exception trapping enabled") iraksama degildir.
- STEP basligindaki FILE_NAME zaman damgasi SHA256 onbellek imzasindan cikarilir.
- Kurumsal TLS proxy: kok sertifika `docker/certs/*.crt` -> imaj derlemesinde guvenilir yapilir.
- Cidarli parca -> akiskan hacmi (core/cad.py:_extract_fluid): delikli duzlemsel uc yuzeyler dis teli boyunca
  disari tapalanir; (buyuk kutu - tapali parca) icinde kutuya degmeyen en buyuk parca = akiskan. auto modda
  delikli uc yuzey yoksa parcaya dokunulmaz; `extract_fluid=auto` onbellek imzasina girmez (eski imzalar gecerli).
- Akim cizgisi izleyicisi alan disina adim atabilir: noktalar `find_containing_cell` ile suzulur, sicramalar kesilir.
- 3B gorunum plotly ile (Streamlit plotly.js'i gomulu tasir; HTML disa aktarimi JS'i dosyaya katar -> cevrimdisi).
  Onizleme/on kontrol kilitsizdir (`<vaka>__dry` calisma klasoru), calisan analizi beklemez.
- Arayuz temasi: .streamlit/config.toml (renk, static/fonts gomulu yazi tipi) + ui/theme.css + ui/components.py.
  Palet notr grafit + tek vurgu petrol (#1fa198); mavi/mor isilti ve gradyan KULLANILMAZ (kullanici istegi).
  Kenarlikli kartlar `st.container(border=True, key="card_*")` -> CSS `[class*="st-key-card_"]`.
  fileWatcherType=none: ui/ ve core/ degisiklikleri icin Streamlit yeniden baslatilmali (docker compose restart).
- Sadelestirme (core/simplify.py, cad alt sureci, extract'ten ONCE): dis = serbest-bicim yuzey kumesi + eksen adayi
  (silindir/koni eksenleri, PCA, XYZ) + cember uydurma, 360 derece kapsama ve iki yanak normali. Dolgu yaricapi dis
  tepesine/dibine TAM esitlenmez (cakisik Boolean OCC'de kirik serit birakir; fuzzy de cozmez): eps kaydirilir, kalan
  ince basamak halkalari defeaturing ile silinir (yoksa extract onlari sahte agiz sanar). BRepAlgoAPI_Defeaturing
  dakikalarca takilabilir -> catallanmis alt surec + 12 sn sert sinir. Bu OCP surumunde TopTools liste/harita
  siniflari yok: komsuluk kenar hash'i ile, AddFaceToRemove tek tek.
- Paralel: opt LHS / sweep vakalari ThreadPoolExecutor ile (her vaka kendi alt sureclerinde); echo is parcacigi
  etiketli + kilitli, results.csv _CSV_LOCK, RunLock "cases" listesi (sweep_orphans hepsini korur), STOP_EVENT
  durdurmada yeni asama baslatmaz. snappy paralel: decomposePar -> mpirun -parallel -> reconstructParMesh -constant.
  --cores auto ~20k hucre/cekirdek; mesh_parallel / cores hash'e girmez, simplify=auto ve simplify_size=None da girmez.
- Turkce karakter: tum kullaniciya donuk metin UTF-8 Turkce; ui.parse_progress Turkce karakteri ASCII'ye katlayip
  karsilastirir (eski loglar da calisir). compose: PYTHONIOENCODING/PYTHONUTF8; cfd.bat chcp 65001.

- Fizik katmani (core/physics.py, Faz 8): model -> cozucu: incompressible simpleFoam/pimpleFoam, compressible
  rhoSimpleFoam/rhoPimpleFoam (heRhoThermo, perfectGas; su rhoConst), highmach rhoCentralFoam (hePsiThermo, daima
  transient). Sablon katmanlari: master_template -> variants/compressible -> variants/<app> -> extras/ (MRF:
  MRFProperties, topoSetDict, createPatchDict). compressible'da transportProperties silinir; incompressible'da T/alphat/
  thermophysicalProperties silinir. Sinir kosulu {{U_INLET_BC}}/{{P_OUTLET_BC}} vb. ile; cikis basinci tam yama adiyla
  yazilir (regex'ten oncelikli). compressible p MUTLAK, raporda gosterge = p - p_op; phi kg/s.
- rhoCentralFoam keskin kosede negatif T/FPE verir: gradSchemes `cellLimited Gauss linear 1` sart. highmach dis tunel
  kisa (1L/4L/2L) -> locationInMesh plan'da hesaplanir (CAD noktasi tunel disina dusebilir).
- wallHeatFlux FO: executeControl timeStep + writeControl writeTime (timeStep yazimi her adimda klasor acar).
- Zamana bagli: degerler fieldAverage ile son yarinin ortalamasi (highmach son %10); Strouhal = Cl FFT (Hann +
  parabolik tepe). quasi-2D: aciklik 0.5 D, kayma tunel duvarlari, Aref = D x aciklik.
- MRF: bolge snappyHexMesh'te searchableCylinder 'rotorZone' (faceZone+cellZone rotor, cellZoneInside) ile UYUMLU
  uretilir. topoSet cylinderToCell KULLANILMAZ: merdiven sinir MRF bagil akisinda sahte kaynak -> dönen küre torku
  -%10 (medium) / -%55 (fine); uyumlu bolgeyle -%3. topoSet yalnizca zoneToCell + rotor icindeki duvar yuzleri ->
  createPatch body_rotor/wall_rotor. Tork = forces_rotor moment'inin eksene izdusumu, mil gucu = -T w.
  highmach + MRF yasak (BAD_OPTION).
- forces moment.dat/force.dat (v2406) sutunlari BOSLUKLA ayrilir (baslik sekme gruplari icinde): parse_dat boler.
- Halka biçimli agiz (es eksenli boru): alan merkezi katinin disinda -> giris yonu testi agiz yuzeyindeki medyan
  uzaklikli ucgen merkeziyle yapilir. Halka uclu parca extract_fluid=auto'da cidarli sanilabilir (FLUID_EXTRACTED
  notu) -> akiskan halka ise --extract-fluid off.
- Zamana bagli GAZ akisi (rhoPimpleFoam) cikisi waveTransmissive olmali: sabit p cikis + sabit U giris sonumsuz akustik
  rezonator -> p pMin'e, T 4 K'e, FPE. Siviya (psi=0) uygulanmaz. Kararli rhoSimpleFoam ilk ~30 iterasyonda 'sum
  local' > 1 verip toparlanir: bekci sureklilik esigi ilk 90 satirda 1e3, sonra 1.
- Alt-kritik kure (Re ~1e4-1e5) RANS ile dogrulanmaz (kOmegaSST Cd 0.22 / deney 0.47): validate kuresi Re 100 laminer.
- Hash uyumu: yeni RunConfig alanlari varsayilan degerdeyse imzadan atilir (HASH_DEFAULTS) -> eski onbellek gecerli.
  run_one cfg.model'i (auto -> gercek model) hash HESAPLANDIKTAN sonra yazar.
- mesh-study: mesh_scale taban hucreyi 1.96/1.4/1.0 kat olcekler (seviyeler sabit); GCI Celik 2008, r hucre
  sayisindan (dim parametresi). validate: geometriler geometries/_validation/ (alt surec build123d, gitignore).
- ui/components.py kart ikon sinifi `ic` (Turkce ceviride `iç` olmustu -> CSS kirilmisti; ASCII kalmali).

- Faz 9 sablon katmanlari: extras/ dosyalari tek tek render edilir (topoSetDict, fvOptions, createPatchDict,
  createBafflesDict, dynamicMeshDict); extras/cht/ alt agaci bolgeler ayrildiktan sonra _render_tree ile yazilir.
  setup_tool tum 0.orig boundaryField'lara `#includeEtc "caseDicts/setConstraintTypes"` ekler (cyclicAMI vb. icin).
  Kararli writeInterval = max(iter/5, 1) (devam/kismi kayit icin ara zaman klasoru).
- Gozenekli bolge: topoSet boxToCell -> cellZone porous + fvOptions explicitPorositySource DarcyForchheimer; dp@U
  olcumunden d/f en kucuk kareler; yanal yon x1000. Fan: fanPressure (giris totalPressure + tablo). inlet-table:
  uniformFixedValue/ tableFile carpani. Puruz: nutkRoughWallFunction (kOmegaSST puruzlu duvarda -%15; kEpsilon -%8.6).
- Transient T kararlilik penceresi: highmach son %10, digerleri son %50 (frac). Lule dogrulamasi: giris toplam basinci
  ile baslatma (p_init = dp) sart; cikis basinciyla baslatma FPE.
- Dogal tasinim: --flow closed -> cad tum duzlemsel duvarlari normaline gore wall_px/mx/... boler (STEP B-rep yuz
  normali, STL ucgen normali); bc none. buoyantSimpleFoam p_rgh kapali hacimde tekil: GAMG+GaussSeidel, tol 1e-7,
  relTol 0.01, maxIter 200, nNonOrth 0, pRefPoint/pRefValue (DIC/GAMG 1000 iter takiliyordu). Nu = Q L/(A k dT),
  L sicak-soguk duvar mesafesi; enerji dengesi Nu_soguk/Nu_sicak. Kavite Ra1e5: Nu 4.317 / ref 4.337 (-%0.46).
- Kavitasyon: su icin fieldMinMax min(p) (mutlak = p*rho + p_op), Antoine buhar basinci; VOF'ta eklenmez.
- AMI: snappy rotorZone faceZone -> createBaffles (AMI1/AMI2 cyclicAMI) -> dynamicMeshDict solidBody rotatingMotion;
  rotor duvari movingWallVelocity; pimple fvSolution'da pcorr + correctPhi; daima zamana bagli; buoyant ile yasak.
  Zaman adimi hiz olcegi = max(U, omega R) ve maxDeltaT <= maxCo dmin/(omega R), maxCo 0.5 (aksi halde serbest
  akis hizi kucukken Co 0.3 -> 2 firlar, pcorr GAMG FPE). Dogrulama: tork -%4.08.
- VOF: interFoam (variants/interFoam), p_rgh + alpha.water, setFields (resume'da atlanir), maxAlphaCo = maxCo 0.5;
  p [Pa] pRefValue 0 -> rapor pfac 1 poff 0. Kapali hacimde son zaman = 20 L/U (U = sqrt(gL)).
- CHT (yalniz dis akis, kararli): ana yuzeye faceZone/cellZone solid (cellZoneInside inside) -> topoSet invert ile
  cellZone fluid -> splitMeshRegions -cellZonesOnly -overwrite (arayuz fluid_to_solid / solid_to_fluid). Akiskan
  sozlukleri buoyant katmanindan (g = 0) gelir ve setup_case ikinci cagrisinda (constant/solid/polyMesh varsa)
  0.orig|constant|system/fluid/ altina tasinir; regex gruplarina fluid_to_solid eklenir, T arayuzu
  turbulentTemperatureCoupledBaffleMixed; FO'lara `region fluid;` enjekte edilir. Cozum seri (bolge basina
  decompose yok). parse_dat postProcessing/<bolge>/<fo> yolunu da okur; pyvista okuyuculari report.foam_view ile
  /tmp'de akiskan bolgesini tek bolgeli vaka gibi gosteren symlink klasoru kullanir.
- Guven puani: CONF_PENALTY (uyari kodu basina) + kalite cezasi + dogrulanmamis fizik sinifi (-5) + GCI;
  validation_report.json birikimlidir (tek vaka kosmak digerlerini silmez).
- Devam/kismi kayit: hata/zaman asiminda save_failure_logs case'i runs/<vaka>/case'e yazar; --resume oradan polyMesh +
  mesh_info.json + son zamanla devam eder (RESUMED uyari degil not). --init-from: mapFields -consistent latestTime.
- DIKKAT: `docker compose exec ... bash -lc "... pkill -f cfd_tool.py ..."` kendi kabugunu da oldurur (exit 143);
  PID ile durdurun. Calisan dogrulama varken `docker compose restart` yapmayin: arayuz denemesi icin ikinci
  Streamlit ornegi (`streamlit run app.py --server.port 8502`) acilir, konteyner IP'sinden Playwright ile test edilir.
- Arayuz hazir ayar secimi: alan anahtarlari preset adiyla sonlanir (`{prefix}_{preset}_...`), boylece preset
  degisince alanlar yeni varsayilanla kurulur (Session State API uyarisi olmadan).
- Asistan (Faz 10, core/assistant.py, cevrimdisi kural tabanli): fold() Turkce->ASCII, parse_text regex+anahtar kelime
  tablolari -> facts[k]={v, src: metin|geometri|cevap|varsayildi}; PARSERS listesi ileride LLM ayristirici takma noktasi
  (simdilik API yok). Geometri: cad.py `probe` komutu (izole alt surec) duzlemsel uc yuzleri yon/alan/delikli olarak
  verir; geometri kesinse olgu yazilir, degilse soru sorulur. decide() Re/Ma/Ra ile model/turbulans/iter secer, her
  secime gerekce yazar; to_args() formla ayni CLI'yi uretir. `cfd_tool ask`: TTY'de soru sorar, -a id=deger, --yes,
  aksi halde soru listesi + cikis 2.
- Arayuz asistan koprusu: FORM_KEYS alan -> Analiz form widget anahtari; koken elle/hazir ayar/asistan/varsayilan.
  Elle ve hazir ayar alanlari onay tablosunda ISARETSIZ gelir (overwrite yok). Uygula/geri al on_click geri
  cagrilariyla (widget kurulmadan once session_state yazilir); config.toml [global]
  disableWidgetStateDuplicationWarning=true. Asistan sekmesi ilk gosterilir ama tab_run ONCE render edilir (run_base
  guncel olsun). Sonuc karti @st.fragment(run_every=2) (is bitince kendini yeniler, rerun scope="app").

## Faz ilerleme tablosu
| Faz | Icerik | Durum |
|-----|--------|-------|
| 1A | Docker altyapisi, master_template, test geometrileri | TAMAM |
| 1B | core/cad.py, core/cfd.py, cfd_tool run/clean | TAMAM |
| 2  | core/report.py, 5 saglik uyarisi, SHA256 onbellek | TAMAM |
| 3  | opt (LHS + bounded/Powell), sweep, compare, parametric_elbow.py | TAMAM |
| 4  | app.py, baslat.bat, ROUTER.md + docs/, README.md, USAGE.md | TAMAM |
| 5  | 3B onizleme, --extract-fluid (cidarli parca), 3B sonuc goruntuleyici, export3d | TAMAM |
| 6  | Koyu profesyonel arayuz (grafit + petrol, Inter/JetBrains Mono gomulu, ui/) | TAMAM |
| 7  | --simplify (dis/radyus/pah/delik), paralel opt/sweep, paralel snappy, uyarlanir cekirdek, tam Turkce | TAMAM |
| 8  | Sinir kosullari (debi/dP/cikis p), sikistirilabilir ideal gaz + isi, yuksek Mach, zamana bagli, MRF, --mesh-study GCI, validate | TAMAM |
| 9  | Gozenekli/fan/puruz/zamanla giris, dogal tasinim (kapali hacim), kavitasyon, AMI, VOF, CHT, guven puani + danisman, preset, batch, PDF/Excel, resume/mapFields, Pareto/tornado/hedef, arayuz + E2E | TAMAM |
| 10 | Asistan: cevrimdisi Turkce anlatim, geometri cikarimi, eksik bilgi diyalogu, gerekceli karar, elle ayar koruyan onay + geri al, sade sonuc yorumu, cfd_tool ask | TAMAM |
