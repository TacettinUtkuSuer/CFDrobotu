# 04 — VALIDATION (çözücü doğrulama paketi)

`cfd.bat validate [--quick] [--cases a,b] [--force] [--cores N]` -> `runs/validation_report.html` + `.json`.
Doğrulama geometrileri ilk çalıştırmada `geometries/_validation/` altına üretilir (build123d alt süreci).
Her satır: CFD değeri, referans, sapma % ve tolerans; |sapma| <= tolerans -> PASS.

## Vakalar
| vaka | paket | kurulum | referans | tolerans |
|------|-------|---------|----------|----------|
| pipe_laminar | hızlı | D10 L200 boru, hava 0.75 m/s (Re 500), laminer | Shah (1978) gelişen laminer akış ΔP | %10 |
| bc_flow_rate | hızlı | aynı boru, `--flow-rate 2.5lpm --outlet-p 50` | verilen debi ve çıkış basıncı | %1 / %0.5 |
| bc_pressure | hızlı | aynı boru, `--dp` (Shah ΔP + ½ρU²) | P0 tam tutmalı; debi ΔP(U) denkleminin kökü | %0.5 / %10 |
| heat_balance | hızlı | compressible hava 2 m/s, `--wall-q 500` | q·A, ṁ·cp·ΔT (1. yasa), ṁ = p/(RT)·U·A | %2 |
| pipe_turbulent | tam | D20 L800 boru 15 m/s (Re 20000), kOmegaSST | Colebrook (pürüzsüz), tam gelişmiş | %15 |
| sphere_cd | tam | D50 küre, Re 100, laminer dış akış | Schiller-Naumann Cd = 1.09 (deneyle uyumlu) | %10 |
| cone_mach2 | tam | 15° yarı açılı koni, Mach 2, highmach, inviscid | Taylor-Maccoll ODE (şok 33.9°, yüzey Ma 1.71) | %5 |
| cylinder_re100 | tam | D10 silindir Re 100, quasi-2D, transient, laminer | Williamson (1989) St = 0.165; Henderson (1995) Cd = 1.33 | %10 / %15 |
| rotating_sphere | tam | D50 küre, ν = 1e-3, z ekseni etrafında MRF ile döner (Re_dönme 0.1) | Stokes torku T = 8πμR³Ω | %8 |

## Son koşum (medium kalite, 4 çekirdek, 14/14 PASS)
| ölçüt | sapma |
|-------|-------|
| laminer boru ΔP / debi BC / çıkış p / P0 / dP debisi | +4.56% / 0.00% / 0.00% / +0.01% / -1.70% |
| ısı q·A / enerji dengesi / ideal gaz ṁ | -0.44% / -0.12% / -0.46% |
| türbülanslı boru ΔP / küre Cd (Re 100) | -3.70% / -0.10% |
| Mach 2 koni p_c/p∞ | +0.51% |
| silindir Re 100 St / Cd | +1.82% / +10.2% (yarı-2B tünel blokajı) |
| dönen küre torku (MRF) | -3.37% |

## Yorum
- Hızlı paket (~3 dk) sınır koşullarının ve enerji denkleminin doğru kurulduğunu kanıtlar; her kurulumdan sonra
  (Docker imajı güncellemesi, yeni bilgisayar) çalıştırın.
- Tam paket (~45 dk, 4 çekirdek) türbülans modeli, dış akış, şok yakalama, zamana bağlı ve MRF zincirini
  test eder. Not: alt-kritik küre (Re ~1e4-1e5) RANS ile ölçülmez; tam türbülanslı modeller ayrılmayı geciktirir
  ve Cd'yi ~yarı tahmin eder (kOmegaSST, Re 33000: 0.22 / deney 0.47). Bu rejimde Cd için deney/LES kullanın.
- FAIL durumunda: önce aynı vakayı `--force` ile tekrar koşun; sürüyorsa ağ bağımsızlığına bakın
  (`run ... --mesh-study`). Sapma ağ inceldikçe azalıyorsa kalite yetersizdir, araç hatası değildir.
- Kendi probleminiz için güven aralığı: doğrulanmış vakaya en yakın fizik + `--mesh-study` GCI değeri.

## Kapsam dışı (bilinçli)
Çok fazlı akış, yanma, radyasyon, katı içi ısı iletimi (CHT), hareketli/deforme ağ (dönen parça yalnızca MRF —
donmuş rotor, kararlı ortalama), LES/DES. Bu durumlarda sonuçlar yalnızca eğilim gösterir.
