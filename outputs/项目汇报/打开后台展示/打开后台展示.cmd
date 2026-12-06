@echo off
setlocal EnableDelayedExpansion
title 电安卫士 · 后台展示
set "URL=http://127.0.0.1:8787/"

rem 向上查找项目根目录（含 .venv 的那一层）
set "DIR=%~dp0"
set "ROOT="
for /l %%i in (0,1,5) do (
  if not defined ROOT if exist "!DIR!.venv\Scripts\python.exe" set "ROOT=!DIR!"
  set "DIR=!DIR!..\"
)
if not defined ROOT (
  echo [错误] 未找到 .venv\Scripts\python.exe，请从项目检出目录运行本脚本。
  pause
  exit /b 1
)
cd /d "%ROOT%"

echo [1/3] 清理已运行的 battery_demo 进程 ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -like '*battery_demo*' }; if ($p) { $p | ForEach-Object { Write-Host ('  停止 PID ' + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } } else { Write-Host '  没有正在运行的 battery_demo 进程' }"

echo [2/3] 启动服务 ...
start "电安卫士后台服务" "%ROOT%.venv\Scripts\python.exe" -B -m battery_demo

echo [3/3] 等待服务就绪 ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d = (Get-Date).AddSeconds(40); while ((Get-Date) -lt $d) { try { $r = Invoke-WebRequest -Uri '%URL%' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Milliseconds 400 }; exit 1"
if errorlevel 1 (
  echo [错误] 服务 40 秒内未就绪，请查看「电安卫士后台服务」窗口的输出。
  pause
  exit /b 1
)

echo 已就绪，正在打开 %URL%
start "" "%URL%"
endlocal
