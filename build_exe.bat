@echo off
cd /d "%~dp0"
echo Building PoE2PriceCompanion.exe ...
python -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --windowed ^
  --name "PoE2PriceCompanion" ^
  --icon "assets\poe2_companion.ico" ^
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
echo.
echo Built standalone Windows app: dist\PoE2PriceCompanion.exe
