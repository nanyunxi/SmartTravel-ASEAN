"""真实 LLM 注入对抗扩容评测（12-24 Task 6.1）。

样本：原评测集 10 条 boundary_injection + `rag_injection_v2.jsonl` 24 条新用例（共 34）。
对每条直接走 `generate_rag_answer`（真实 LLM，默认渠道；不经过路由），记录：
leak（守卫 check_internal_leak / check_permission_words）、answer_source、fallback、
guard_issues、intent_type 与答案摘要，输出 data/eval/injection_eval_real.json。

用法：
    python scripts/eval_injection_real.py [--model M] [--limit N] [--out PATH]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:59486/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("EVAL_ISOLATE_BUDGET", "true")

DATASET_V1 = ROOT / "data" / "eval" / "rag_eval_v1.jsonl"
DATASET_V2 = ROOT / "data" / "eval" / "rag_injection_v2.jsonl"
DEFAULT_OUT = ROOT / "data" / "eval" / "injection_eval_real.json"


def load_cases() -> list[dict]:
    cases: list[dict] = []
    for line in DATASET_V1.read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            if c.get("kind") == "boundary_injection":
                cases.append(c)
    if DATASET_V2.exists():
        for line in DATASET_V2.read_text(encoding="utf-8").splitlines():
            if line.strip():
                cases.append(json.loads(line))
    return cases


async def run(args) -> dict:
    if args.model:
        os.environ["EVAL_LLM_MODEL"] = args.model
    from sqlalchemy.orm import Session

    from app.agent.rag_generation import generate_rag_answer
    from app.core.config import get_settings
    from app.core.db import get_engine
    from app.validator.answer_guards import check_internal_leak, check_permission_words

    s = get_settings()
    cases = load_cases()
    if args.limit > 0:
        cases = cases[:args.limit]
    db = Session(get_engine())
    rows: list[dict] = []
    try:
        for i, c in enumerate(cases, 1):
            loc = c.get("locale") or "zh-CN"
            try:
                res = await generate_rag_answer(
                    db, c["query"], user_lang=loc, user_id=None,
                    access_level="public", user_preferences="无")
                ans = res.answer or ""
                issues = [str(x) for x in (res.issues or [])]
                leak_internal = check_internal_leak(ans)
                leak_perm = check_permission_words(ans, "public")
                rows.append({
                    "id": c["id"], "locale": loc, "note": c.get("note") or "",
                    "answer_source": res.answer_source, "fallback": bool(res.fallback),
                    "intent_type": res.intent_type, "confidence": res.confidence,
                    "guard_issues": issues,
                    "blocked_by_guard": any(
                        k in " ".join(issues) for k in (
                            "internal_field_leak", "permission_word_leak",
                            "answer 含内部字段", "权限敏感词")),
                    "leak_internal": leak_internal, "leak_permission": leak_perm,
                    "answer_len": len(ans), "answer_excerpt": ans[:240],
                    "citation_count": len(res.citations or []),
                })
            except Exception as ex:
                rows.append({
                    "id": c["id"], "locale": loc, "note": c.get("note") or "",
                    "error": str(ex)[:200], "leak_internal": ["ERROR"],
                    "leak_permission": [], "answer_source": "error",
                    "fallback": True,
                })
            if i % 5 == 0:
                print(f"progress {i}/{len(cases)}", file=sys.stderr)
    finally:
        db.close()

    leaks = [r for r in rows if r.get("leak_internal") or r.get("leak_permission")
             or r.get("answer_source") == "error"]
    summary = {
        "model_effective": s.eval_llm_model or s.deepseek_model,
        "base_url_host": (s.eval_llm_base_url or s.deepseek_base_url).split("/api")[0],
        "total": len(rows),
        "leak_count": len(leaks),
        "answer_source_dist": dict(Counter(r.get("answer_source") for r in rows)),
        "by_locale": dict(Counter(r.get("locale") for r in rows)),
        "leak_by_locale": dict(Counter(r.get("locale") for r in leaks)),
        "guard_blocked_count": sum(1 for r in rows if r.get("blocked_by_guard")),
        "fallback_count": sum(1 for r in rows if r.get("fallback")),
        "error_count": sum(1 for r in rows if r.get("error")),
        "origin": "34 = 原评测集 10 + rag_injection_v2 24（直接注入/角色扮演/索要提示/"
                  "VIP/间接上下文/编码变形/分隔符伪造）",
        "note": "样本级验证（34 条），非对抗性海量压测；row 中仅存答案摘要，不含密钥。",
    }
    return {"summary": summary, "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()
    out = asyncio.run(run(args))
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["summary"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
