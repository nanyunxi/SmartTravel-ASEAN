"""真实 LLM 评测入口（runbook 的一部分）。

做两件事：
1. 探测环境（真实 LLM key / embedding / PG / Redis 是否可用），打印探测结果。
2. 有真实 key 时，用真实 LLM 跑 `eval_rag_vs_react.py --llm real`（RAG 与 ReAct 双跑）。

**不做任何伪造**：key 缺失时打印 UNAVAILABLE 并退出，不拿 stub 结果冒充真实结果。

用法（PowerShell）：
    & .venv\\Scripts\\python.exe scripts\run_real_llm_eval.py

所需 env：
    APP_SECRET / DATABASE_URL / REDIS_URL（必填）
    DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL（真实 LLM，可选：按现有配置）
    HF_HUB_OFFLINE=1（fastembed 离线加载，可选）
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
# Task 2：评测隔离在 app 导入前生效（Settings 单例在 import 时构造，事后设 env 无效）。
os.environ.setdefault("EVAL_ISOLATE_BUDGET", "true")


def _mask(url: str) -> str:
    """端点脱敏：只保留 scheme + host，不暴露完整路径与 key。"""
    from urllib.parse import urlparse

    p = urlparse(url or "")
    return f"{p.scheme}://{p.netloc}" if p.netloc else (url or "")


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--probe-only", action="store_true", help="只探测环境，不跑真实评测")
    ap.add_argument("--model", default=None,
                    help="真实 LLM 模型覆盖（透传 eval_rag_vs_react.py，等价 EVAL_LLM_MODEL）")
    ap.add_argument("--base-url", default=None,
                    help="真实 LLM 端点覆盖（等价 EVAL_LLM_BASE_URL）")
    ap.add_argument("--key", default=None,
                    help="真实 LLM key 覆盖（等价 EVAL_LLM_KEY；仅评测进程内，不入日志）")
    args = ap.parse_args()

    print("=== 环境探测 ===")
    probe: dict[str, str] = {}
    try:
        from app.core.config import get_settings

        s = get_settings()
        probe["deepseek_api_key"] = "SET" if bool(s.deepseek_api_key) else "MISSING"
        probe["deepseek_base_url"] = s.deepseek_base_url
        probe["deepseek_model"] = s.deepseek_model
        # Task 1-4：探测并输出本次实际生效的 model / base_url（脱敏），
        # 避免误以为在跑默认渠道而实际被 EVAL_LLM_* 覆盖。
        eff_model = s.eval_llm_model or args.model or s.deepseek_model
        eff_base = s.eval_llm_base_url or args.base_url or s.deepseek_base_url
        probe["effective_model"] = eff_model
        probe["effective_base_url(masked)"] = _mask(eff_base)
        probe["eval_isolate_budget"] = str(s.eval_isolate_budget)
    except Exception as ex:
        probe["config_error"] = str(ex)[:200]
    try:
        from app.core import kv

        probe["redis_available"] = str(kv.available())
    except Exception as ex:
        probe["redis_error"] = str(ex)[:160]
    try:
        from app.facts import vector

        probe["embed_available"] = str(bool(vector._get_embedder() is not None))
    except Exception as ex:
        probe["embed_error"] = str(ex)[:160]
    for k, v in probe.items():
        print(f"  {k}: {v}")
    if args.probe_only:
        print("\n[probe-only] 未跑真实评测。")
        return 0

    llm_ok = probe.get("deepseek_api_key") == "SET"
    if not llm_ok:
        print("\n[UNAVAILABLE] 真实 LLM key 未配置：未跑真实评测。"
              "请设置 DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL 后重跑；"
              "不得把 stub 结果当作真实结果。")
        return 3


    print("\n=== 用真实 LLM 跑 eval_rag_vs_react.py --llm real ===")
    cmd = [sys.executable, str(ROOT / "scripts" / "eval_rag_vs_react.py"),
           "--fresh", "--llm", "real", "--verbose"]
    if args.model:
        cmd += ["--model", args.model]
    if args.base_url:
        cmd += ["--base-url", args.base_url]
    if args.key:
        cmd += ["--key", args.key]
    print("$", " ".join(cmd[:7]), "(key 不回显)")
    import subprocess

    proc = subprocess.run(cmd)
    if proc.returncode == 0:
        print("\n[OK] 真实评测完成；结果见 server/data/eval/rag_eval_v1_results_real.json")
    else:
        print(f"\n[FAILED] 真实评测退出码 {proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
