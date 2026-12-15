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
