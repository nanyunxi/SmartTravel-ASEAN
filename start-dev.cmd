@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

REM ============================================================
REM  智游东盟 · 本地开发一键启动（Windows cmd）
REM  用法：双击本文件，或在项目根目录 cmd 里执行 start-dev.cmd
REM  会开三个独立窗口：后端 API(8000) / 前端(5173) / 调度器(可选)
REM ============================================================

set "ROOT=%~dp0"
set "SERVER=%ROOT%server"
set "WEB=%ROOT%web"

REM ---- 必填环境变量（本地开发用；生产请改成真实值并通过环境变量注入）----
set "APP_ENV=dev"
set "APP_SECRET=dev-only-secret-change-me-1234567890"
set "DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:53364/zhiyou"
set "REDIS_URL=redis://localhost:6379/0"

echo ============================================================
echo   智游东盟 本地开发启动器
echo ============================================================
echo.
echo  后端目录 : %SERVER%
echo  前端目录 : %WEB%
echo  API 地址 : http://127.0.0.1:8000
echo  前端地址 : http://127.0.0.1:5173
echo.
echo  注意：需本机已装 PostgreSQL(5432) 与 Redis(6379)。
echo        若无 PG，后端能起但落库接口会报错；仅看界面可改用全 mock。
echo.

REM ---- 依赖检查 ----
if not exist "%SERVER%\.venv\Scripts\python.exe" (
    echo [错误] 未找到 server\.venv\Scripts\python.exe，请先创建 venv 并安装依赖：
    echo        cd server ^&^& python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)
if not exist "%WEB%\node_modules" (
    echo [错误] 未找到 web\node_modules，请先执行：cd web ^&^& npm install
    pause
    exit /b 1
)

REM 环境变量已在上面 set，子窗口直接继承，避免 start 引号内重复展开出错
start "SmartTravel-API" cmd /k "cd /d %SERVER% && .venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000"

timeout /t 2 >nul

echo 正在启动前端 ...
start "SmartTravel-Web" cmd /k "cd /d %WEB% && npm run dev"

timeout /t 2 >nul

echo 正在启动调度器（记忆整理 + 7 天清理，不需要可关掉该窗口）...
start "SmartTravel-Scheduler" cmd /k "cd /d %SERVER% && .venv\Scripts\python.exe -m app.scheduler.main"

echo.
echo ============================================================
echo  已打开三个窗口：API / Web / Scheduler
echo  浏览器访问 http://127.0.0.1:5173
echo  API 文档  http://127.0.0.1:8000/docs
echo ============================================================
echo.
pause
