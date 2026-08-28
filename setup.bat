@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [1/5] Creating Python virtual environment...
  py -3.12 -m venv .venv
  if errorlevel 1 goto :error
)

echo [2/5] Updating pip...
.venv\Scripts\python.exe -m pip install --upgrade pip
if errorlevel 1 goto :error

echo [3/5] Installing PyTorch CUDA 12.6 for GTX 1070 Ti...
.venv\Scripts\python.exe -m pip install torch==2.11.0+cu126 torchvision==0.26.0+cu126 torchaudio==2.11.0+cu126 --index-url https://download.pytorch.org/whl/cu126
if errorlevel 1 goto :error

echo [4/5] Installing JaiCue Studio and inference dependencies...
.venv\Scripts\python.exe -m pip install -e ".[inference]"
if errorlevel 1 goto :error

echo [5/5] Installing pinned FlowTTS inference source...
if not exist "vendor\thonburian-tts\.git" (
  git clone https://github.com/biodatlab/thonburian-tts.git vendor\thonburian-tts
  if errorlevel 1 goto :error
)
git -C vendor\thonburian-tts fetch --quiet origin
if errorlevel 1 goto :error
git -C vendor\thonburian-tts checkout --quiet 032fe7e51674afe066a98e6d3cf47fc96d04b290
if errorlevel 1 goto :error

echo.
echo Setup complete. Run start.bat to open JaiCue Studio.
pause
exit /b 0

:error
echo.
echo Setup failed. Review the error above and run setup.bat again.
pause
exit /b 1
