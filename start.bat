@echo off
rem Starts the engine and opens the dashboard. Close this window to stop it.
cd /d "%~dp0backend"
if not exist .env copy .env.example .env >nul
python -c "import fastapi, uvicorn, httpx, pandas, pyarrow, dotenv, lightgbm" 2>nul || python -m pip install -r requirements.txt
if not exist "..\frontend\dist\index.html" (
  pushd ..\frontend
  call npm install --no-audit --no-fund
  call npx vite build
  popd
)
python main.py --open
pause
