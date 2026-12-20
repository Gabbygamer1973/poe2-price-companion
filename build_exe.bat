@echo off
setlocal
cd /d "%~dp0"

echo [1/3] Generating Windows version metadata...
for /f "usebackq delims=" %%v in (`python scripts\generate_version_info.py --print-version`) do set "APP_VERSION=%%v"
if "%APP_VERSION%"=="" (
  echo Failed to resolve application version from poe2_companion\__init__.py
  exit /b 1
)

echo [2/3] Building standalone portable PoE2PriceCompanion.exe (v%APP_VERSION%)...
python -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --windowed ^
  --name "PoE2PriceCompanion" ^
  --icon "assets\poe2_companion.ico" ^
  --version-file "build\version_info.txt" ^
  --add-data "assets\poe2_companion.ico;assets" ^
  --exclude-module numpy ^
  --exclude-module pandas ^
  --exclude-module openpyxl ^
  --exclude-module xlrd ^
  --exclude-module xlwings ^
  --exclude-module pywin32 ^
  --exclude-module win32clipboard ^
  run.pyw
if %errorlevel% neq 0 (
  echo Build failed! Make sure PyInstaller is installed: pip install pyinstaller
  exit /b %errorlevel%
)

echo [3/3] Generating SHA-256 checksum...
python scripts\generate_version_info.py --sha256 "dist\PoE2PriceCompanion.exe"
if %errorlevel% neq 0 (
  echo Failed to compute SHA-256 checksum!
  exit /b %errorlevel%
)

echo.
echo Built portable Windows app: dist\PoE2PriceCompanion.exe
