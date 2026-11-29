@echo off
title TeleAgent 保活 一键安装
cd /d "%~dp0"

echo ==============================================
echo   TeleAgent 多账号保活面板  一键安装
echo ==============================================
echo.

rem ---------- [0/4] 文件完整性检查 ----------
rem 在压缩包里直接双击时，系统只会临时释放 install.bat 一个文件，其余文件都找不到，必须先解压
for %%F in (main.py requirements.txt start.bat start-py.ps1 tools\make_config.py ta\session.py) do if not exist "%%F" (
    echo [错误] 文件不完整：缺少 %%F
    echo        请先把压缩包完整解压到一个文件夹，再双击其中的 install.bat，不要在压缩包里直接运行。
    pause
    exit /b 1
)

rem ---------- [1/4] 检测/安装 Python ----------
rem 注意：本段刻意不使用「多行括号块内先 set 再读变量」的写法。
rem       批处理的百分号变量是在整个括号块解析时一次性展开的，块内 set 之后读到的仍是旧值，也就是空，
rem       会造成"下载成功却提示下载失败"，所以这里全部拆成单行 if 加 goto。
set "PYEXE="
if exist ".venv\Scripts\python.exe" set "PYEXE=.venv\Scripts\python.exe"
if not defined PYEXE (
    python --version >nul 2>nul && set "PYEXE=python"
)
if defined PYEXE (
    "%PYEXE%" -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul || set "PYEXE="
)
if not defined PYEXE if exist "%LOCALAPPDATA%\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Python312\python.exe"
if defined PYEXE goto py_detected

echo [1/4] 未检测到 Python 3.10+，自动安装中（用户级安装，无需管理员）...
set "PYINSTALLER=%TEMP%\python-3.12.8-amd64.exe"
rem 上次中途关闭留下的残缺安装包，不足 20 MB 的先删掉，避免误运行
if exist "%PYINSTALLER%" for %%F in ("%PYINSTALLER%") do if %%~zF LSS 20000000 del /f /q "%PYINSTALLER%"
if not exist "%PYINSTALLER%" (
    echo     正在下载 Python 3.12.8 安装包，约 26 MB，视网速需要几十秒到几分钟，请勿关闭窗口...
    powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try{ Invoke-WebRequest 'https://mirrors.huaweicloud.com/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $env:PYINSTALLER -UseBasicParsing }catch{ try{ Invoke-WebRequest 'https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $env:PYINSTALLER -UseBasicParsing }catch{ Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $env:PYINSTALLER -UseBasicParsing } }"
)
if not exist "%PYINSTALLER%" goto py_download_failed
for %%F in ("%PYINSTALLER%") do if %%~zF LSS 20000000 goto py_download_failed
echo     下载完成，正在安装，约 1 分钟，请勿关闭窗口...
"%PYINSTALLER%" /quiet InstallAllUsers=0 PrependPath=1 TargetDir="%LOCALAPPDATA%\Python312" Include_test=0
set "PYEXE=%LOCALAPPDATA%\Python312\python.exe"
if not exist "%PYEXE%" goto py_install_failed
echo     Python 安装完成。
goto py_ready

:py_download_failed
del /f /q "%PYINSTALLER%" >nul 2>nul
echo     下载失败，请检查网络后重试；或手动安装 Python 3.12 后再运行本脚本：
echo     https://www.python.org/downloads/
pause
exit /b 1

:py_install_failed
del /f /q "%PYINSTALLER%" >nul 2>nul
echo     Python 安装失败，请手动安装 Python 3.12，安装时勾选 Add python.exe to PATH，然后重试：
echo     https://www.python.org/downloads/
pause
exit /b 1

:py_detected
echo [1/4] 已检测到 Python。

:py_ready
rem ---------- [2/4] 虚拟环境 + 依赖 ----------
echo [2/4] 安装依赖（国内镜像优先，首次约 1-3 分钟，期间没有输出属正常现象）...
if not exist ".venv\Scripts\python.exe" (
    echo     正在创建虚拟环境...
    "%PYEXE%" -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
    echo     虚拟环境创建失败。请检查杀毒软件是否拦截，或在本目录手动执行： "%PYEXE%" -m venv .venv
    pause
    exit /b 1
)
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
rem 这里用 if not defined 判断，不要写 if "%TA_LOGIN%"=="" ：输入内容里带双引号或百分号时那种写法会语法错误闪退
if not defined TA_LOGIN goto ask_login
:ask_pwd
set "TA_PASSWORD="
set /p TA_PASSWORD=  请输入登录密码:
if not defined TA_PASSWORD goto ask_pwd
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
echo     ★ 面板密码  admin（登录后建议在「全局配置」里修改）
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
