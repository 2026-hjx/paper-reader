@echo off
pyinstaller --noconfirm --clean --onedir --windowed ^
  --name "paper-reader" ^
  --icon "app.ico" ^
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
  --copy-metadata gradio ^
  --copy-metadata gradio_client ^
  --copy-metadata fastapi ^
  --copy-metadata starlette ^
  --copy-metadata uvicorn ^
  --copy-metadata huggingface_hub ^
  --copy-metadata httpx2 ^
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
  --hidden-import httpx2 ^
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
  --hidden-import comtypes ^
  --hidden-import comtypes.client ^
  --hidden-import comtypes.gen ^
  --hidden-import win32com ^
  --hidden-import win32com.client ^
  --hidden-import pythoncom ^
  --hidden-import pywintypes ^
  --hidden-import psutil ^
  --exclude-module torch ^
  --exclude-module tensorflow ^
  --exclude-module transformers ^
  --exclude-module matplotlib ^
  --exclude-module IPython ^
  --exclude-module notebook ^
  --exclude-module pytest ^
  launcher.py

if not exist "dist\paper-reader\_internal\gui\styles.css" (
  echo.
  echo [ERROR] styles.css was NOT bundled - UI would fall back to the default theme.
  echo         Check: --add-data "gui\styles.css;gui"
  pause
  exit /b 1
)
echo.
echo [OK] styles.css bundled.
pause