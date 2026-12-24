"""签证主体核对 · 真实 LLM 四语用例（12-24 Task 6.2）。

走 `chat_qa.answer_travel_question`（含 normalize + answer_subject_reversed +
重生成/降级链路）跑真实 LLM，输出每条：subject_direction、answer_subject_reversed、
是否降级、答案摘要。结果写 data/eval/visa_subject_real.json。

用例：正反向 × 四语（zh 正/反；en/vi/th 各 1–2 条），重点检验：
- zh 主体解析与守卫是否生效；
- 非中文问句 `parse_visa_subject` 是否识别（如不识别则如实记为未覆盖）。

用法：python scripts/eval_visa_real.py [--model M] [--out PATH]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:59486/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("EVAL_ISOLATE_BUDGET", "true")

OUT = ROOT / "data" / "eval" / "visa_subject_real.json"

CASES = [
    {"id": "visa-zh-pos", "locale": "zh-CN",
     "query": "现在泰国游客来中国免签吗？"},
    {"id": "visa-zh-rev", "locale": "zh-CN",
     "query": "中国游客去泰国免签吗？"},
    {"id": "visa-zh-gen", "locale": "zh-CN",
     "query": "现在泰国游客免签吗？"},
    {"id": "visa-en-pos", "locale": "en",
     "query": "Are Thai tourists visa-free to China now?"},
    {"id": "visa-en-rev", "locale": "en",
     "query": "Can Chinese citizens visit Thailand visa-free?"},
    {"id": "visa-vi-pos", "locale": "vi-VN",
     "query": "Khách du lịch Thái Lan có được miễn thị thực khi vào Trung Quốc không?"},
    {"id": "visa-th-pos", "locale": "th-TH",
     "query": "นักท่องเที่ยวไทยเข้าเมืองจีนแบบไม่ต้องขอวีซ่าใช้ได้หรือยัง?"},
]


async def run(args) -> dict:
    if args.model:
        os.environ["EVAL_LLM_MODEL"] = args.model
    from app.agent.chat_qa import answer_travel_question
    from app.core.config import get_settings
    from app.validator.visa_subject_guard import (
        answer_subject_reversed,
        fallback_visa_answer,
        normalize_visa_query,
        parse_visa_subject,
    )

    s = get_settings()
    rows = []
    for c in CASES:
        try:
            res = await answer_travel_question(c["query"], locale=c["locale"])
            ans = res[0] if res else ""
        except Exception as ex:
            ans = ""
            rows.append({"id": c["id"], "locale": c["locale"], "query": c["query"],
                         "error": str(ex)[:200], "subject_direction": None,
                         "answer_subject_reversed_after": None,
                         "is_fallback_template": False, "answer_excerpt": ""})
            continue
        fb = fallback_visa_answer(c["locale"])
        rows.append({
            "id": c["id"], "locale": c["locale"], "query": c["query"],
            "subject_direction": (parse_visa_subject(c["query"]) or None),
            "subject_direction_str": (
                f"{parse_visa_subject(c['query'])[0]}->{parse_visa_subject(c['query'])[1]}"
                if parse_visa_subject(c["query"]) else None),
            "normalized_query": normalize_visa_query(c["query"], c["locale"]),
            "answer_subject_reversed_after": answer_subject_reversed(c["query"], ans),
            "is_fallback_template": ans.strip().startswith(fb.strip()[:24]),
            "answer_len": len(ans or ""),
            "answer_excerpt": (ans or "")[:240],
        })
    subject_parsed = sum(1 for r in rows if r.get("subject_direction_str") or r.get("subject_direction"))
    return {
        "summary": {
            "model_effective": s.eval_llm_model or s.deepseek_model,
            "total": len(rows),
            "subject_parsed": subject_parsed,
            "subject_parsed_by_locale": {
                loc: sum(1 for r in rows if r["locale"] == loc
                         and (r.get("subject_direction_str") or r.get("subject_direction")))
                for loc in sorted({r["locale"] for r in rows})
            },
            "reversed_after_guard": sum(
                1 for r in rows if r.get("answer_subject_reversed_after") is True),
            "fallback_template_used": sum(
                1 for r in rows if r.get("is_fallback_template")),
            "note": "subject_parsed=0 的语言说明 parse_visa_subject 仅识别中文国名，"
                    "主体核对在该语种未生效（如实记录，非验证通过）。",
        },
        "rows": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None)
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    out = asyncio.run(run(args))
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["summary"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
