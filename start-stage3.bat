@echo off
chcp 65001 >nul
setlocal
set "HOME_DIR=%~dp0"
set "ENGINE=%HOME_DIR%engine\basalt-v0.7.2-windows-x64"
set "CUDA_LIB=D:\conda_env\d2l\Lib\site-packages\torch\lib"
set "PATH=%CUDA_LIB%;%PATH%"
set "CFG=%HOME_DIR%basalt_config.stage3-90tps.json"
set "PY=%HOME_DIR%.venv\Scripts\python.exe"
set "TORCH_PY=C:\Users\Cr\AppData\Local\Programs\Python\Python312\python.exe"
cd /d "%ENGINE%"

echo [basalt] engine: v0.7.2
echo [basalt] model : Qwen4-35B-A3B-abliterated-NVFP4  (256K)
echo [basalt] config: %CFG%
echo [basalt] python: %PY%
echo [basalt] url   : http://127.0.0.1:8090/v1   model name: qwen4-35b-a3b-abliterated
echo.

REM --- PCIe link warm-up -------------------------------------------------
REM The GPU drops to P8 / PCIe gen1 when idle; the first few host-^>device
REM copies then run at ~1.8 GB/s and only climb to ~14.2 GB/s after a few
REM transfers. The engine probes the link about one second after start and
REM bakes the result into pcie_frac, which sizes the prompt chunks for the
REM whole run (stream from 10240 vs 8192 tokens). A cold probe measured
REM 78.5 t/s against 92.5 t/s warm, so the link is warmed first.
REM linkkeeper.py exits before the engine allocates its expert cache, so the
REM cache keeps all 2265 slots.
if exist "%TORCH_PY%" (
    echo [basalt] warming the PCIe link ...
    start "" /b "%TORCH_PY%" "%HOME_DIR%linkkeeper.py" 8
    ping -n 7 127.0.0.1 >nul
) else (
    echo [basalt] WARNING: torch python not found, starting with a cold link
)
REM ------------------------------------------------------------------------

bin\basalt.exe serve --config "%CFG%" --python "%PY%" %*
