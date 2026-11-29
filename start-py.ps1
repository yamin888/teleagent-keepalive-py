# TeleAgent Python 保活服务启动脚本（开机自启用，自动探测 Python）
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $dir ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
& $py -X utf8 (Join-Path $dir "main.py") run
