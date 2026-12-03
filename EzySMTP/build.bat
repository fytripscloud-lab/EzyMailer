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

python -m PyInstaller --noconfirm --clean --onefile --windowed --name EzySMTP --icon packaging\assets\EazyMailer.ico --add-data "packaging\assets\dictionary.txt.gz;assets" --add-data "packaging\assets\names.json.gz;assets" --add-data "packaging\assets\cities.json.gz;assets" --collect-all PIL --collect-all pymupdf --hidden-import PIL.Image --hidden-import eval_type_backport --exclude-module fastapi --exclude-module starlette --exclude-module uvicorn --exclude-module pydantic --exclude-module pydantic_core --exclude-module pymysql --exclude-module jwt main.py || exit /b 1

if not exist "dist\EzySMTP.exe" (
    echo ERROR: dist\EzySMTP.exe was not generated.
    exit /b 1
)

REM Attachment HTML-to-image rendering uses PyMuPDF (see
REM _render_html_to_png_via_pymupdf in main.py), a small, dependency-free
REM library, not a bundled/downloaded browser. fastapi/starlette/uvicorn/
REM pydantic/PyMySQL/PyJWT only back the embedded local dev API server
REM (backend/local_api_server.py), imported lazily and only reached when
REM EZYM_MAILER_API_BASE_URL points at localhost, which a shipped build
REM never does; excluding them keeps them out of the bundle entirely.
powershell -NoProfile -Command "$hash=(Get-FileHash 'dist\EzySMTP.exe' -Algorithm SHA256).Hash.ToLower(); Set-Content -Encoding ascii 'dist\EzySMTP.exe.sha256' ($hash + '  EzySMTP.exe')" || exit /b 1

echo.
echo Build complete. Check dist for EzySMTP.exe and EzySMTP.exe.sha256.
