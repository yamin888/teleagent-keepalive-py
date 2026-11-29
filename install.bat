@echo off
chcp 65001 >nul
title TeleAgent 保活 一键安装
cd /d "%~dp0"

echo ==============================================
echo   TeleAgent 多账号保活面板  一键安装
echo ==============================================
echo.

rem ---------- [1/4] 检测/安装 Python ----------
set "PYEXE="
if exist ".venv\Scripts\python.exe" set "PYEXE=.venv\Scripts\python.exe"
if not defined PYEXE (
    python --version >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE if exist "%LOCALAPPDATA%\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Python312\python.exe"
if defined PYEXE (
    "%PYEXE%" -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul || set "PYEXE="
)

if not defined PYEXE (
    echo [1/4] 未检测到 Python 3.10+，自动安装中（用户级安装，无需管理员）...
    set "PYINSTALLER=%TEMP%\python-3.12.8-amd64.exe"
    if not exist "%PYINSTALLER%" (
        powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest 'https://mirrors.huaweicloud.com/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $env:PYINSTALLER -UseBasicParsing }catch{ try{ Invoke-WebRequest 'https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $env:PYINSTALLER -UseBasicParsing }catch{ Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $env:PYINSTALLER -UseBasicParsing } }"
    )
    if not exist "%PYINSTALLER%" (
        echo     下载失败，请手动安装 Python 3.12 后重试：https://www.python.org/downloads/
        pause
        exit /b 1
    )
    "%PYINSTALLER%" /quiet InstallAllUsers=0 PrependPath=1 TargetDir="%LOCALAPPDATA%\Python312" Include_test=0
    set "PYEXE=%LOCALAPPDATA%\Python312\python.exe"
    if not exist "%PYEXE%" (
        echo     Python 安装失败，请手动安装后重试。
        pause
        exit /b 1
    )
    echo     Python 安装完成。
) else (
    echo [1/4] 已检测到 Python。
)

rem ---------- [2/4] 虚拟环境 + 依赖 ----------
echo [2/4] 安装依赖（国内镜像优先，首次约 1-3 分钟）...
if not exist ".venv\Scripts\python.exe" "%PYEXE%" -m venv .venv
set "PYEXE=.venv\Scripts\python.exe"
"%PYEXE%" -m pip install -q --upgrade pip --timeout 15 -i https://pypi.tuna.tsinghua.edu.cn/simple >nul 2>nul
"%PYEXE%" -m pip install -q -r requirements.txt --timeout 15 -i https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 (
    echo     清华镜像失败，改用阿里云镜像重试...
    "%PYEXE%" -m pip install -q -r requirements.txt --timeout 15 -i https://mirrors.aliyun.com/pypi/simple/
)
if errorlevel 1 (
    echo     阿里云镜像失败，改用官方源重试...
    "%PYEXE%" -m pip install -q -r requirements.txt --timeout 20
)
if errorlevel 1 (
    echo     依赖安装失败，请检查网络后重试。
    pause
    exit /b 1
)
echo     依赖安装完成。

rem ---------- [3/4] 初始化配置 ----------
echo [3/4] 初始化配置...
if exist "data\config.yaml" (
    echo     已存在 data\config.yaml，跳过（账号可在面板里加）。
    goto config_done
)
:ask_login
set "TA_LOGIN="
set /p TA_LOGIN=  请输入登录用户名（官网登录的用户名）:
if "%TA_LOGIN%"=="" goto ask_login
:ask_pwd
set "TA_PASSWORD="
set /p TA_PASSWORD=  请输入登录密码:
if "%TA_PASSWORD%"=="" goto ask_pwd
set "TA_PHONE="
set /p TA_PHONE=  手机号（可回车跳过）:
set "TA_NAME="
set /p TA_NAME=  备注名（可回车跳过）:
"%PYEXE%" tools\make_config.py
if errorlevel 1 (
    echo     配置生成失败，请重试。
    pause
    exit /b 1
)
echo.
echo     ★ 面板地址  http://127.0.0.1:8591
echo     ★ 面板账号  admin
echo     ★ 面板密码  admin（登录后建议在「⚙ 全局配置」里修改）
echo.
:config_done

rem ---------- [3.5/4] 开机自启（保活必须持续运行，云电脑重启后自动拉起） ----------
echo     设置开机自启（Windows 计划任务，可在面板全局配置里关闭）...
schtasks /create /tn "TeleAgentKeepalive" /sc onlogon /tr "powershell -WindowStyle Hidden -ExecutionPolicy Bypass -File \"%~dp0start-py.ps1\"" /f >nul 2>nul
if errorlevel 1 (
    echo     注意：开机自启注册失败（权限不足或非 Windows），可稍后在面板全局配置里开启。
) else (
    echo     开机自启已启用。
)
echo.

rem ---------- [4/4] 启动 ----------
echo [4/4] 安装完成，启动服务...
call "%~dp0start.bat"
