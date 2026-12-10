@echo off
chcp 65001 >nul
setlocal
set "HOME_DIR=%~dp0"
set "ENGINE=%HOME_DIR%engine\basalt-v0.7.2-windows-x64"
set "CUDA_LIB=D:\conda_env\d2l\Lib\site-packages\torch\lib"
set "PATH=%CUDA_LIB%;%PATH%"
set "CFG=%HOME_DIR%basalt_config.abliterated-256k.json"
set "PY=%HOME_DIR%.venv\Scripts\python.exe"
cd /d "%ENGINE%"
echo [basalt] engine: v0.7.2
echo [basalt] model : Qwen4-35B-A3B-abliterated-NVFP4  (256K)
echo [basalt] config: %CFG%
echo [basalt] python: %PY%
echo [basalt] url   : http://127.0.0.1:8090/v1   model name: qwen4-35b-a3b-abliterated
echo.
bin\basalt.exe serve --config "%CFG%" --python "%PY%" %*
