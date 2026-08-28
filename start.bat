@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo JaiTTS is not installed. Run setup.bat first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe run.py
pause
