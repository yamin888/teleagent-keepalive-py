# TeleAgent Python 保活服务启动脚本（开机自启用）
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
& "C:\Python312\python.exe" -X utf8 (Join-Path $dir "main.py") run
