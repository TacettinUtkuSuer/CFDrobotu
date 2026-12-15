@echo off
setlocal
cd /d "%~dp0"
echo [CFD_ENGINE] Motor baslatiliyor...
docker compose up -d
if errorlevel 1 (
  echo [HATA] Docker baslatilamadi. Docker Desktop acik mi?
  pause
  exit /b 1
)
echo [CFD_ENGINE] Arayuz hazirlaniyor...
set /a TRIES=0
:WAIT
set /a TRIES+=1
powershell -NoProfile -Command "try{(Invoke-WebRequest -UseBasicParsing http://localhost:8501/_stcore/health -TimeoutSec 2) | Out-Null; exit 0}catch{exit 1}"
if not errorlevel 1 goto OPEN
if %TRIES% GEQ 40 goto OPEN
timeout /t 1 /nobreak >nul
goto WAIT
:OPEN
set "URL=http://localhost:8501"
where msedge >nul 2>nul && (start "" msedge --app=%URL% & goto END)
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" (start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" --app=%URL% & goto END)
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" (start "" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" --app=%URL% & goto END)
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" (start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" --app=%URL% & goto END)
if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" (start "" "%LocalAppData%\Google\Chrome\Application\chrome.exe" --app=%URL% & goto END)
start "" %URL%
:END
endlocal
