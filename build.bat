@echo off
REM ===========================================================================
REM  paper-reader - PyInstaller build (folder / --onedir mode)
REM
REM  Usage:
REM      cd /d D:\Projects\paper-reader
REM      build.bat
REM
REM  Output: dist\paper-reader\paper-reader.exe
REM  Distribute the WHOLE dist\paper-reader folder (the exe needs _internal\).
REM ===========================================================================
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

REM ---------------------------------------------------------------- settings
set "APP_NAME=paper-reader"
set "ENTRY=launcher.py"
set "ICON=D:\jmduw-bsfjy\p3r68-cdx67\jmduw-bsfjy-001.ico"

REM 0 = folder mode (recommended: no unpacking at startup, antivirus-friendly)
REM 1 = single-file exe (unpacks to %TEMP% on every start)
set "ONEFILE=0"

echo === paper-reader build ===
echo Project: %CD%

REM ---------------------------------------------------------------- step 0
set "PY="
for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do if not defined PY set "PY=%%i"
if not defined PY for /f "delims=" %%i in ('python -c "import sys;print(sys.executable)" 2^>nul') do if not defined PY set "PY=%%i"
if not defined PY (
  echo [ERROR] Python not found. Install Python 3.9+ and tick "Add python.exe to PATH".
  goto :fail
)
echo [0/4] Python: %PY%
"%PY%" -c "import sys;print('      version ' + sys.version.split()[0])"

if not exist "%ICON%" (
  echo [ERROR] Icon not found: %ICON%
  goto :fail
)
if not exist "%ENTRY%" (
  echo [ERROR] Entry script not found: %ENTRY%
  goto :fail
)

REM ---------------------------------------------------------------- step 1
echo.
echo [1/4] Checking PyInstaller ...
"%PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
  echo       installing pyinstaller + pyinstaller-hooks-contrib ...
  "%PY%" -m pip install --upgrade "pyinstaller>=6.16" pyinstaller-hooks-contrib
  if errorlevel 1 goto :fail
)
"%PY%" -c "import PyInstaller;print('      PyInstaller ' + getattr(PyInstaller,'__version__','?'))"

REM ---------------------------------------------------------------- step 2
echo.
echo [2/4] Cleaning build\, dist\ and old spec ...
if exist "build" rmdir /s /q "build" 2>nul
if exist "dist"  rmdir /s /q "dist"  2>nul
if exist "%APP_NAME%.spec" del /q "%APP_NAME%.spec" 2>nul
if exist "build" (
  echo [ERROR] Could not delete build\ - close any running paper-reader.exe first.
  goto :fail
)
if exist "dist" (
  echo [ERROR] Could not delete dist\ - close any running paper-reader.exe first.
  goto :fail
)

REM stable, portable filename for the bundled favicon
copy /y "%ICON%" "app.ico" >nul
if not exist "app.ico" (
  echo [ERROR] Could not copy icon to app.ico
  goto :fail
)

REM ---------------------------------------------------------------- step 3
set "MODE=--onedir"
if "%ONEFILE%"=="1" set "MODE=--onefile"

echo.
echo [3/4] Running PyInstaller ...
"%PY%" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --log-level INFO ^
  %MODE% ^
  --windowed ^
  --name "%APP_NAME%" ^
  --icon "%ICON%" ^
  --paths "gui" ^
  --add-data "gui\*.py;gui" ^
  --add-data "gui\styles.css;gui" ^
  --add-data "plugin\python\omnilector_bridge.py;plugin\python" ^
  --add-data "app.ico;." ^
  --collect-all gradio ^
  --collect-all gradio_client ^
  --collect-all safehttpx ^
  --collect-all groovy ^
  --collect-all pyttsx3 ^
  --recursive-copy-metadata gradio ^
  --copy-metadata gradio ^
  --copy-metadata gradio_client ^
  --copy-metadata fastapi ^
  --copy-metadata starlette ^
  --copy-metadata uvicorn ^
  --copy-metadata python-multipart ^
  --copy-metadata huggingface_hub ^
  --hidden-import uvicorn ^
  --hidden-import uvicorn.logging ^
  --hidden-import uvicorn.loops ^
  --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.loops.asyncio ^
  --hidden-import uvicorn.protocols ^
  --hidden-import uvicorn.protocols.http ^
  --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.http.h11_impl ^
  --hidden-import uvicorn.protocols.websockets ^
  --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.protocols.websockets.websockets_impl ^
  --hidden-import uvicorn.lifespan ^
  --hidden-import uvicorn.lifespan.on ^
  --hidden-import uvicorn.lifespan.off ^
  --hidden-import uvicorn.config ^
  --hidden-import uvicorn.server ^
  --hidden-import uvicorn.main ^
  --hidden-import starlette ^
  --hidden-import starlette.routing ^
  --hidden-import starlette.middleware ^
  --hidden-import starlette.middleware.cors ^
  --hidden-import starlette.staticfiles ^
  --hidden-import fastapi ^
  --hidden-import fastapi.staticfiles ^
  --hidden-import anyio._backends._asyncio ^
  --hidden-import httpx ^
  --hidden-import httpcore ^
  --hidden-import h11 ^
  --hidden-import multipart ^
  --hidden-import python_multipart ^
  --hidden-import websockets ^
  --hidden-import websockets.legacy ^
  --hidden-import websockets.legacy.server ^
  --hidden-import websockets.legacy.client ^
  --hidden-import brotli ^
  --hidden-import orjson ^
  --hidden-import jinja2 ^
  --hidden-import pydantic ^
  --hidden-import pydantic_core ^
  --hidden-import fsspec ^
  --hidden-import pyttsx3.drivers ^
  --hidden-import pyttsx3.drivers.sapi5 ^
  --hidden-import pyttsx3.drivers._espeak ^
  --hidden-import pyttsx3.drivers.dummy ^
  --hidden-import comtypes ^
  --hidden-import comtypes.client ^
  --hidden-import comtypes.gen ^
  --hidden-import win32com ^
  --hidden-import win32com.client ^
  --hidden-import pythoncom ^
  --hidden-import pywintypes ^
  --exclude-module torch ^
  --exclude-module tensorflow ^
  --exclude-module transformers ^
  --exclude-module matplotlib ^
  --exclude-module IPython ^
  --exclude-module notebook ^
  --exclude-module pytest ^
  "%ENTRY%"

if errorlevel 1 goto :fail

REM ---------------------------------------------------------------- step 4
echo.
echo [4/4] Checking output ...
if "%ONEFILE%"=="0" (
  set "EXE=dist\%APP_NAME%\%APP_NAME%.exe"
  set "INT=dist\%APP_NAME%\_internal"
) else (
  set "EXE=dist\%APP_NAME%.exe"
  set "INT=."
)

if not exist "%EXE%" (
  echo [ERROR] Build finished but no exe was produced.
  goto :fail
)
if not exist "%INT%\gui\app.py"                    echo [WARN] gui\app.py missing from bundle
if not exist "%INT%\gui\styles.css"                echo [WARN] gui\styles.css missing from bundle
if not exist "%INT%\plugin\python\omnilector_bridge.py" echo [WARN] omnilector_bridge.py missing from bundle
if not exist "%INT%\app.ico"                       echo [WARN] app.ico missing from bundle

for %%F in ("%EXE%") do echo       %%~fF  (%%~zF bytes)
echo.
echo Done.
echo   - Run: double-click the exe (no black console window)
echo   - Keep the whole dist\%APP_NAME% folder together (exe needs _internal\)
echo   - Logs: %%LOCALAPPDATA%%\paper-reader\logs\paper-reader.log
echo   - PDF parsing uses your system Python (needs omnilector);
echo     override with PAPER_READER_PYTHON if needed.
echo.
if /i not "%DSH_NO_PAUSE%"=="1" pause
exit /b 0

:fail
echo.
echo BUILD FAILED - see the PyInstaller output above.
if /i not "%DSH_NO_PAUSE%"=="1" pause
exit /b 1