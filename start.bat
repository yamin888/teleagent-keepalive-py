@echo off
chcp 65001 >nul
title TeleAgent 保活运行中 —— 关闭此窗口 = 停止保活
cd /d "%~dp0"

set "PYEXE="
if exist ".venv\Scripts\python.exe" set "PYEXE=.venv\Scripts\python.exe"
if not defined PYEXE if exist "%LOCALAPPDATA%\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Python312\python.exe"
if not defined PYEXE (
    python --version >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
    echo 尚未安装，请先双击 install.bat
    pause
    exit /b 1
)

rem 3 秒后自动打开面板
start "" cmd /c "timeout /t 3 /nobreak >nul && start http://127.0.0.1:8591"

echo 服务启动中，浏览器将自动打开 http://127.0.0.1:8591
echo 保活持续运行：保持本窗口开启即可；关闭窗口 = 停止保活。
echo.
"%PYEXE%" -X utf8 main.py run
pause
