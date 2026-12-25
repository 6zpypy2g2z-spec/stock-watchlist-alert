@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 先关闭占用 8765 端口的旧进程，避免继续跑旧版本或端口被占
for /f "tokens=5" %%p in ('netstat -ano -p tcp ^| findstr ":8765" ^| findstr LISTENING') do (
  taskkill /F /PID %%p >nul 2>&1
)

rem 优先用 PATH 里的 python；若不可用，回退到沙箱运行目录里的 python
set "PY=python"
%PY% -c "import requests, sys" 2>nul
if errorlevel 1 (
  for /d %%B in ("%LOCALAPPDATA%\Doubao\User Data\sandbox_runtime\bases\*") do (
    if exist "%%B\python\python.exe" set "PY=%%B\python\python.exe"
  )
)

echo 正在启动本地选股界面，浏览器会自动打开...
echo 若浏览器未自动弹出，请访问 http://127.0.0.1:8765/
"%PY%" stock_app.py
if errorlevel 1 (
  echo.
  echo 启动失败：未找到可用的 Python 或缺少依赖。
  echo 注意：登录与管理后台仅在本地服务版（8765）生效；同目录“选股名单.html”是离线静态快照，仅供只读查看。
  pause
)
