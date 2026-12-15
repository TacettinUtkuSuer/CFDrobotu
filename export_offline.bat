@echo off
REM Acik agda: imaji derler ve harici gzip gerektirmeden cfd_engine_2406.tar.gz olarak paketler.
setlocal
cd /d "%~dp0"
echo [1/3] Imaj derleniyor (ilk seferde 10-20 dk surebilir)...
docker compose build
if errorlevel 1 (echo [HATA] Derleme basarisiz. & pause & exit /b 1)
echo [2/3] Imaj disa aktariliyor: cfd_engine_2406.tar
docker save -o cfd_engine_2406.tar cfd_engine:2406
if errorlevel 1 (echo [HATA] docker save basarisiz. & pause & exit /b 1)
echo [3/3] Sikistiriliyor: cfd_engine_2406.tar.gz
docker run --rm -v "%cd%":/out --entrypoint gzip cfd_engine:2406 -f /out/cfd_engine_2406.tar
if errorlevel 1 (
  echo [UYARI] Sikistirma yapilamadi; sikistirilmamis cfd_engine_2406.tar dosyasini tasiyin.
) else (
  echo [OK] cfd_engine_2406.tar.gz hazir. Bu dosyayi ve proje klasorunu sirket bilgisayarina tasiyin.
)
pause
endlocal
