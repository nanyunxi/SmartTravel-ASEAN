# Task 5 真实 LLM 评测 runbook 入口（PowerShell）
#
# 用法（在 server/ 下）：
#   .\.venv\Scripts\python.exe scripts\run_real_llm_eval.py
#
# 前置：在 $env 里设置
#   APP_SECRET, DATABASE_URL, REDIS_URL（必填）
#   DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL（真实 LLM）
#   HF_HUB_OFFLINE=1（可选，fastembed 离线）
#
# 无真实 key 时脚本会明确打印 [UNAVAILABLE] 并退出，不伪造结果。

param(
    [switch]$SkipReal
)

$root = $PSScriptRoot
if (-not $root) { $root = (Split-Path -Parent $MyInvocation.MyCommand.Definition) }
$serverRoot = Split-Path -Parent $root

$env:PYTHONPATH = $serverRoot
$env:PYTHONIOENCODING = "utf-8"
if (-not $env:APP_SECRET) { $env:APP_SECRET = "dev-only-secret-change-me-1234567890" }
if (-not $env:DATABASE_URL) { $env:DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou" }
if (-not $env:REDIS_URL) { $env:REDIS_URL = "redis://localhost:6379/0" }
$env:HF_HUB_OFFLINE = "1"

if ($SkipReal) {
    Write-Output "[skip] 仅探测环境（不跑真实评测）"
    & "$serverRoot\.venv\Scripts\python.exe" "$root\run_real_llm_eval.py" --probe-only 2>$null
    if ($LASTEXITCODE -eq 3) { Write-Output "真实 LLM key 未配置" }
    return
}

& "$serverRoot\.venv\Scripts\python.exe" "$root\run_real_llm_eval.py"
exit $LASTEXITCODE
