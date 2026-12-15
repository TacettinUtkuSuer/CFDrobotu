@echo off
REM Internetsiz sirket bilgisayarinda: cfd_engine_2406.tar.gz (veya .tar) dosyasini yukler.
setlocal
cd /d "%~dp0"
if exist cfd_engine_2406.tar.gz (
  echo [1/2] cfd_engine_2406.tar.gz yukleniyor...
  docker load -i cfd_engine_2406.tar.gz
) else if exist cfd_engine_2406.tar (
  echo [1/2] cfd_engine_2406.tar yukleniyor...
  docker load -i cfd_engine_2406.tar
) else (
  echo [HATA] cfd_engine_2406.tar.gz veya cfd_engine_2406.tar bu klasorde bulunamadi.
  pause
  exit /b 1
)
if errorlevel 1 (echo [HATA] docker load basarisiz. & pause & exit /b 1)
echo [2/2] Motor internetsiz baslatiliyor...
docker compose up -d --no-build
if errorlevel 1 (echo [HATA] docker compose up basarisiz. & pause & exit /b 1)
echo [OK] Kurulum tamam. Arayuz icin baslat.bat, terminal icin cfd.bat kullanin.
pause
endlocal
