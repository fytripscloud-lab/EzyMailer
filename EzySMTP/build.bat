@echo off
setlocal enabledelayedexpansion
if not exist ".venv" (
    python -m venv .venv || exit /b 1
)

call .venv\Scripts\activate.bat || exit /b 1
set EZYM_MAILER_API_BASE_URL=http://15.206.161.73:8765
set EZYM_MAILER_BOOTSTRAP_API=0
python -m pip install --upgrade pip || exit /b 1
python -m pip install --requirement requirements.txt || exit /b 1
python -m pip install pyinstaller || exit /b 1

python -m PyInstaller --noconfirm --clean --onefile --windowed --name EzySMTP --icon packaging\assets\EazyMailer.ico --add-data "packaging\assets\dictionary.txt.gz;assets" --add-data "packaging\assets\names.json.gz;assets" --add-data "packaging\assets\cities.json.gz;assets" --collect-all PIL --collect-all greenlet --collect-all playwright --hidden-import PIL.Image --hidden-import greenlet._greenlet --hidden-import eval_type_backport main.py || exit /b 1

if not exist "dist\EzySMTP.exe" (
    echo ERROR: dist\EzySMTP.exe was not generated.
    exit /b 1
)

REM Chromium is only used for headless HTML-to-image attachment rendering
REM here (no interactive browser automation in EzySMTP); it downloads on
REM first use and is cached under %USERPROFILE%\.ezymailer.
powershell -NoProfile -Command "$hash=(Get-FileHash 'dist\EzySMTP.exe' -Algorithm SHA256).Hash.ToLower(); Set-Content -Encoding ascii 'dist\EzySMTP.exe.sha256' ($hash + '  EzySMTP.exe')" || exit /b 1

echo.
echo Build complete. Check dist for EzySMTP.exe and EzySMTP.exe.sha256.
