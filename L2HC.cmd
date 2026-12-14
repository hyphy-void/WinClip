@echo off
setlocal
cd /d "%~dp0"
if not exist "build\venv\Scripts\python.exe" (
  echo Run setup.cmd first.
  pause
  exit /b 1
)
"build\venv\Scripts\python.exe" -u player\launch.py %*
if errorlevel 1 (
  echo Check the error above. If the driver was not restored, run L2HC.cmd --restore
  pause
  exit /b 1
)
