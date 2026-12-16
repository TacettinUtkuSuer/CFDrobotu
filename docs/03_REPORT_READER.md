# 03 — REPORT READER (sonuç yorumlama)

## results.csv sütunları
`timestamp, run_hash, case_name, flow_type, param_value, fluid, quality, turb_model, velocity_ms,
delta_p_total_pa, delta_p_static_pa, cd, fd_n, u_max_ms, flow_lpm, mass_err_pct, reynolds, y_plus_avg,
outlet_splits, mesh_cells, warnings, status, model, bc, mass_flow_kgs, t_out_k, heat_w, mach_max, strouhal,
cl_rms, torque_nm, shaft_power_w, confidence`
- `delta_p_total_pa`: ANA METRIK. Kütle ağırlıklı toplam basınç kaybı (giriş P0 - çıkış P0). Daima >= 0 olmalı.
- `delta_p_static_pa`: yardımcı. Difüzörde negatif olabilir (basınç geri kazanımı) — bu kayıp değildir.
- `outlet_splits`: `outlet_1:49.8%;outlet_2:50.2%` — toplam debideki paylar. Çıkışlar varsayılan olarak aynı ortam basıncına (p=0) açılır (`--outlet-p` ile değişir).
- `cd`, `fd_n`: dış akış sürükleme katsayısı ve kuvveti (Aref = akışa dik izdüşüm alanı).
- `warnings`: sağlık uyarı kodları; `status`: OK | FAILED.
- `model`: incompressible | compressible | highmach; `bc`: velocity (hız/Mach) | flow_rate | pressure.
- `mass_flow_kgs`, `t_out_k`, `heat_w`: kütle debisi, kütle ağırlıklı çıkış sıcaklığı, duvar ısısı (+ akışkana).
- `mach_max`: alandaki en büyük Mach. `strouhal`, `cl_rms`: zamana bağlı dış akışta girdap kopması.
- `torque_nm`, `shaft_power_w`: MRF dönen duvarın eksen etrafındaki torku ve mil gücü (-T·ω; pozitif = milden
  akışkana verilen güç / pompa-fan, negatif = akışkan rotoru döndürür / türbin).
- Sıkıştırılabilirde tüm basınçlar gösterge (p - p_op) Pa'dır; debi (`flow_lpm`) çıkış koşullarında hacimseldir.
- Zamana bağlı koşumda değerler son yarının zaman ortalamasıdır (highmach: son %10).
- `confidence`: 0-100 güven puanı (uyarı, ağ kalitesi, doğrulama, GCI cezaları; Yüksek >= 75, Orta >= 50).
- summary.json ek metrikleri: kapalı hacim `nusselt`, `nusselt_cold`, `wall_heat_w`, `wall_p_avg_pa`; CHT
  `solid_t_max_k`, `solid_t_avg_k`, `solid_surface_t_k`, `heat_interface_w`, `nusselt_body`, `h_body_w_m2k`;
  VOF `liquid_volume_m3`, `liquid_volume_change_pct`; su `p_min_abs_pa`, `p_vapor_pa`, `cavitation_sigma`;
  fan eğrisinde çalışma noktası = (`flow_lpm`, `delta_p_total_pa`); `advice` ([TAVSİYE] satırları).

## Sağlık uyarıları
| kod | anlamı | ne yapmalı |
|-----|--------|------------|
| CONVERGENCE | son 50 iterde hedef > %1 oynuyor veya artık > 1e-3 | `--iter` artır; kaliteyi değiştir |
| MASS_BALANCE | giriş/çıkış debi farkı > %1 | yakınsama yetersiz veya ağ sorunlu; fine dene |
| MACH | sıkıştırılamazda max hız > 100 m/s; compressible'da max Ma > 0.8 | `--model compressible` / `--model highmach` |
| BACKFLOW | bir çıkışta > %0.5 ters akış | çıkış kanalini uzat (en az 3-5 çap) |
| YPLUS | y+ 5-30 (tampon) veya > 300; kEpsilon için < 30 | fine (katman) dene; göreli kıyasta tolere edilebilir |
| STEADY_STATE | zamana bağlıda son %20 sürede metrik hâlâ kayıyor | `--end-time` artır |
| END_TIME | zaman aşımı, bitiş zamanına ulaşılmadı (sonuç kısmi) | `--timeout` artır, `--quality fast` |
| ENERGY_BALANCE | duvar ısısı ile ṁ·cp·ΔT farkı > %5 | yakınsama yetersiz; `--iter` artır |
| LAMINAR_RE | `--turb laminar` ama iç akış Re > 2300 | `--turb kOmegaSST` |
| CAVITATION | su: p_min mutlak < buhar basıncı (veya pay < 0.2 p_op) | `--p-op` artır, köşeleri yumuşat, hızı düşür |
| CHT_BALANCE | arayüz ısısı katı kaynağından > %5 farklı | `--iter` artır / `--resume` |

Bilgi notları: `MODEL_AUTO` (auto modelin seçimi ve gerekçesi), `QUASI_2D` (açıklık ekseni ve kalınlığı),
`ROTOR_NO_WALL` (dönen bölgede duvar yok, tork yok).
Ek bilgi kodları: `MESH_RESOLUTION` (hedef çözünürlük tutmadi), `FAST_QUALITY` (Cd göreli), `LAYERS_DROPPED`
(katmanlı ağ kötü, katmansız kullanıldı), `MPI_FALLBACK` (tek çekirdeğe düşüldü), `MESH_MPI_FALLBACK` (paralel ağ başarısız, seri ağ kullanıldı;
sonuç geçerli), `SIMPLIFY_SKIPPED` (STL girdisi sadeleştirilemez), `POTENTIAL_SKIPPED`.
`[INFO] FLUID_EXTRACTED`: cidarlı parçadan iç hacim çıkarıldı (hacimler yazılır; hata değildir).
  Dikkat: akışkanın kendisi halka biçimliyse (eş eksenli boru arası) uçlar delikli göründüğü için iç boşluk
  akışkan sanılabilir; hacim değerleri beklenenle uyuşmuyorsa `--extract-fluid off` ile tekrar koşun.
`[INFO] SIMPLIFIED`: diş/radyus/pah/delik sadeleştirildi; eşik, yüzey sayısı ve hacim değişimi yazılır. Hacim
değişimi dış dişte (+%10-20, diş boşlukları dolar) beklenir; küçük özelliklerde <%1 olmalı. Akışın o ayrıntıya
duyarlı olduğu düşünülüyorsa (ör. sızdırmazlık boşluğu) `--simplify off` ile tekrar koşup kıyaslayın.

## ERROR_DIGEST (5 satır)
```
STAGE     : PREFLIGHT | CAD | MESH | SOLVER | REPORT | LOCK
CASE      : vaka adı
REASON    : KOD: açıklama
LAST_LINES: en kritik 3 log satırı
FIX_HINT  : önerilen çözüm
```
| KOD | neden | çözüm |
|-----|-------|-------|
| UNIT_SANITY_CHECK | ölçek sonrası boy < 1 mm veya > 50 m | FIX_HINT'teki `--scale` değerini kullan |
| NOT_WATERTIGHT / NOT_SOLID | kapalı katı değil | CAD'de boşlukları kapat, katı olarak dışa aktar |
| PORT_NOT_FOUND | verilen yönde düzlemsel ağız yok | FIX_HINT'teki yön listesinden sec |
| INLET_DIR_FAIL / LOCATION_FAIL | hacim içi nokta bulunamadı | cidarlı parçaysa `--extract-fluid on`; yoksa STEP'in akışkan hacmi olduğunu kontrol et |
| NO_OPENING / NO_CAVITY / EXTRACT_FAIL | `--extract-fluid on` ağız/boşluk bulamadı | ağızlar düz ve delikli olmalı; olmuyorsa iç hacmi CAD'de çıkar |
| MESH_LEAK | ağ dışarı taştı | geometri sızdırıyor; CAD'i onar |
| PATCH_MISSING | ağız ağda kayboldu | `--quality fine` veya ağzı büyüt |
| BAD_MESH | checkMesh başarısız | geometriyi sadeleştir |
| DIVERGED | NaN / FPE / süreklilik patlaması | hızı düşür, çıkış kanalini uzat, fine dene |
| TIMEOUT | sert süre sınırı | `--timeout` artır veya `--quality fast` |
| BUSY | başka analiz çalışıyor | bekle, `--wait 600` ya da arayüzden durdur |
| BAD_OPTION | çelişen / eksik seçenek (ör. iki sınır koşulu, dış akışta --dp, highmach + --rpm) | REASON satırına göre düzelt |
| ROTOR_EMPTY | MRF silindiri hiç hücre içermiyor | `--rot-origin/--rot-radius` kontrol et |
| NO_OPENFOAM | Docker dışında çalıştırıldı | `cfd.bat` kullan |

## Yorum şablonu (AI cevabı)
"<vaka>: dP_total = X Pa (Re = Y, Z hücre). Sağlık: <uyarı yok | uyarılar>. Karşılaştırma: <en iyi tasarım>.
Öneri: <tek cümle>."
