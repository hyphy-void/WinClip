@echo off
setlocal
cd /d "%~dp0"
"build\venv\Scripts\python.exe" -u -m native %*
exit /b %errorlevel%
