# 03 — REPORT READER (sonuc yorumlama)

## results.csv sutunlari
`timestamp, run_hash, case_name, flow_type, param_value, fluid, quality, turb_model, velocity_ms,
delta_p_total_pa, delta_p_static_pa, cd, fd_n, u_max_ms, flow_lpm, mass_err_pct, reynolds, y_plus_avg,
outlet_splits, mesh_cells, warnings, status`
- `delta_p_total_pa`: ANA METRIK. Kutle agirlikli toplam basinc kaybi (giris P0 - cikis P0). Daima >= 0 olmali.
- `delta_p_static_pa`: yardimci. Difuzorde negatif olabilir (basinc geri kazanimi) — bu kayip degildir.
- `outlet_splits`: `outlet_1:49.8%;outlet_2:50.2%` — toplam debideki paylar. Cikislar ayni ortam basincina (p=0) acilir.
- `cd`, `fd_n`: dis akis surukleme katsayisi ve kuvveti (Aref = akisa dik izdusum alani).
- `warnings`: saglik uyari kodlari; `status`: OK | FAILED.

## 5 saglik uyarisi
| kod | anlami | ne yapmali |
|-----|--------|------------|
| CONVERGENCE | son 50 iterde hedef > %1 oynuyor veya artik > 1e-3 | `--iter` artir; kaliteyi degistir |
| MASS_BALANCE | giris/cikis debi farki > %1 | yakinsama yetersiz veya ag sorunlu; fine dene |
| MACH | havada max hiz > 100 m/s | sikistirilamaz varsayim gecersiz; sonuc guvenilmez |
| BACKFLOW | bir cikista > %0.5 ters akis | cikis kanalini uzat (en az 3-5 cap) |
| YPLUS | y+ 5-30 (tampon) veya > 300; kEpsilon icin < 30 | fine (katman) dene; goreli kiyasta tolere edilebilir |
Ek bilgi kodlari: `MESH_RESOLUTION` (hedef cozunurluk tutmadi), `FAST_QUALITY` (Cd goreli), `LAYERS_DROPPED`
(katmanli ag kotu, katmansiz kullanildi), `MPI_FALLBACK` (tek cekirdege dusuldu), `POTENTIAL_SKIPPED`.
`[INFO] FLUID_EXTRACTED`: cidarli parcadan ic hacim cikarildi (hacimler yazilir; hata degildir).

## ERROR_DIGEST (5 satir)
```
STAGE     : PREFLIGHT | CAD | MESH | SOLVER | REPORT | LOCK
CASE      : vaka adi
REASON    : KOD: aciklama
LAST_LINES: en kritik 3 log satiri
FIX_HINT  : onerilen cozum
```
| KOD | neden | cozum |
|-----|-------|-------|
| UNIT_SANITY_CHECK | olcek sonrasi boy < 1 mm veya > 50 m | FIX_HINT'teki `--scale` degerini kullan |
| NOT_WATERTIGHT / NOT_SOLID | kapali kati degil | CAD'de bosluklari kapat, kati olarak disa aktar |
| PORT_NOT_FOUND | verilen yonde duzlemsel agiz yok | FIX_HINT'teki yon listesinden sec |
| INLET_DIR_FAIL / LOCATION_FAIL | hacim ici nokta bulunamadi | cidarli parcaysa `--extract-fluid on`; yoksa STEP'in akiskan hacmi oldugunu kontrol et |
| NO_OPENING / NO_CAVITY / EXTRACT_FAIL | `--extract-fluid on` agiz/bosluk bulamadi | agizlar duz ve delikli olmali; olmuyorsa ic hacmi CAD'de cikar |
| MESH_LEAK | ag disari tasti | geometri sizdiriyor; CAD'i onar |
| PATCH_MISSING | agiz agda kayboldu | `--quality fine` veya agzi buyut |
| BAD_MESH | checkMesh basarisiz | geometriyi sadelestir |
| DIVERGED | NaN / FPE / sureklilik patlamasi | hizi dusur, cikis kanalini uzat, fine dene |
| TIMEOUT | sert sure siniri | `--timeout` artir veya `--quality fast` |
| BUSY | baska analiz calisiyor | bekle, `--wait 600` ya da arayuzden durdur |
| NO_OPENFOAM | Docker disinda calistirildi | `cfd.bat` kullan |

## Yorum sablonu (AI cevabi)
"<vaka>: dP_total = X Pa (Re = Y, Z hucre). Saglik: <uyari yok | uyarilar>. Karsilastirma: <en iyi tasarim>.
Oneri: <tek cumle>."
