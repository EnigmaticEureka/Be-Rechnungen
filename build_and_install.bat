@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 release.py --install
) else (
    python release.py --install
)

set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo Der Build wurde nicht erfolgreich abgeschlossen.
)
pause
exit /b %EXIT_CODE%
