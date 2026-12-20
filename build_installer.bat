@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo [1/4] Generating Windows version metadata...
for /f "usebackq delims=" %%v in (`python scripts\generate_version_info.py --print-version`) do set "APP_VERSION=%%v"
if "%APP_VERSION%"=="" (
  echo Failed to resolve application version from poe2_companion\__init__.py
  exit /b 1
)
echo Building PoE 2 Price Companion v%APP_VERSION% installer...

echo [2/4] Building PyInstaller onedir bundle...
python -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --onedir ^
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
  echo PyInstaller build failed! Make sure PyInstaller is installed: pip install pyinstaller
  exit /b %errorlevel%
)

echo [3/4] Locating Inno Setup Compiler (ISCC.exe)...
set "ISCC_EXE="
for %%P in (
  "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
  "%ProgramFiles%\Inno Setup 6\ISCC.exe"
  "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
) do (
  if exist %%~P set "ISCC_EXE=%%~P"
)
if "%ISCC_EXE%"=="" (
  where iscc >nul 2>&1
  if !errorlevel! equ 0 (
    for /f "delims=" %%W in ('where iscc') do set "ISCC_EXE=%%W"
  )
)
if "%ISCC_EXE%"=="" (
  echo Inno Setup 6 ^(ISCC.exe^) was not found!
  echo Install it via: winget install JRSoftware.InnoSetup
  exit /b 1
)

echo Compiling installer with "%ISCC_EXE%"...
"%ISCC_EXE%" /DMyAppVersion=%APP_VERSION% "installer\PoE2PriceCompanion.iss"
if %errorlevel% neq 0 (
  echo Inno Setup compilation failed!
  exit /b %errorlevel%
)

set "SETUP_EXE=dist\installer\PoE2PriceCompanion-Setup-%APP_VERSION%.exe"
echo [4/4] Generating SHA-256 checksum...
python scripts\generate_version_info.py --sha256 "%SETUP_EXE%"
if %errorlevel% neq 0 (
  echo Failed to compute SHA-256 checksum!
  exit /b %errorlevel%
)

echo.
echo Built Windows Installer: %SETUP_EXE%
echo Checksum file:           %SETUP_EXE%.sha256
