"""FIX-23：真实 LLM 链路端到端验证（独立脚本，不进 tests/，不进 CI）。

为什么不放进 tests/
-------------------
本脚本需要**真实 API key 与网络**。放进 tests/ 会让 CI 依赖外部服务与付费额度，
违反"CI 必须 0 skipped 且可复现"的约束。

用途
----
验证 `run_extract()`（pydantic-ai Agent + `ExtractOut` 结构化输出）在**真实模型**上
能否产出合法结构。tests/test_llm_agent_pydantic_ai.py 用 TestModel 只验证"框架接线正确"，
不证明"真实模型能产出合法结构"——本脚本补上后者。

配置
----
读取 server/.env.local（由 app.core.config 自动加载）或环境变量：
    DEEPSEEK_BASE_URL   例：https://open.bigmodel.cn/api/paas/v4   （智谱）
    DEEPSEEK_MODEL      例：glm-4-flash
    DEEPSEEK_API_KEY    你的 key（**不要提交到仓库**）

用法
----
    python scripts/verify_extract_llm.py
    python scripts/verify_extract_llm.py --fallback   # 额外验证降级路径

退出码
------
    0  全部用例通过
    1  有失败（脚本会打印完整异常与原始响应）
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 用例：中文 / 越南语 / 泰语 / 英语各一条，外加一条信息不全的（应识别出 missing）
CASES: list[tuple[str, str]] = [
    ("zh-CN", "从桂林出发去阳朔玩两天，2个大人带1个小孩，预算2000元，不想太赶"),
    ("vi-VN", "Tôi muốn đi Dương Thọ 2 ngày từ Quế Lâm, 2 người lớn, ngân sách 2000 tệ"),
    ("th-TH", "อยากไปหยางซัว 2 วัน จากกุ้ยหลิน ผู้ใหญ่ 2 คน งบ 2000 หยวน"),
    ("en", "Two days in Yangshuo from Guilin for 2 adults, budget 2000 CNY, relaxed pace"),
    ("zh-CN", "我想去阳朔"),  # 信息不全：应能在 missing 里体现
]


def _mask(key: str) -> str:
    if not key:
        return "<EMPTY>"
    return f"<len={len(key)}> {key[:4]}...{key[-4:]}"


async def _run_case(idx: int, locale: str, text: str) -> bool:
    from app.llm.agent import run_extract

    print(f"\n--- case {idx} [{locale}] ---")
    print(f"input: {text}")
    t0 = time.time()
    try:
        result = await run_extract(text)
    except Exception as exc:
        elapsed = time.time() - t0
        print(f"FAILED in {elapsed:.2f}s: {type(exc).__name__}: {exc}")
        traceback.print_exc(limit=6)
        return False

    elapsed = time.time() - t0
    output = getattr(result, "output", None)
    print(f"OK in {elapsed:.2f}s")
    print(f"output type: {type(output).__name__}")

    if output is None:
        print("WARN: output is None（run_extract 内部吞掉了失败，回落规则抽取）")
        return False

    if hasattr(output, "slots"):
        slots = output.slots.model_dump()
        print("slots: " + json.dumps(slots, ensure_ascii=False)[:500])
        missing = getattr(output, "missing", None)
        if missing is not None:
            print(f"missing: {missing}")
        detected = getattr(output, "detected_locale", None)
        if detected is not None:
            print(f"detected_locale: {detected}")
    else:
        print("output (raw): " + json.dumps(output, ensure_ascii=False, default=str)[:500])

    usage = getattr(result, "usage", None)
    if usage is not None:
        print(
            "usage: "
            + json.dumps(
                {
                    "input_tokens": getattr(usage, "input_tokens", None),
                    "output_tokens": getattr(usage, "output_tokens", None),
                    "total_tokens": getattr(usage, "total_tokens", None),
                },
                ensure_ascii=False,
            )
        )
    return True


async def _run_fallback() -> bool:
    """验证 extract 失败时 fsm 是否正确回落到规则抽取（FIX-23 要求 3 的降级确认）。"""
    from app.agent.fsm import AgentFSM

    print("\n=== 降级路径验证（LLM 失败 → 规则抽取）===")

    class _Conv:
        id = 1
        user_id = None
        guest_id = "verify"
        title = "新对话"
        ask_round = 0
        slots = {"locale": "zh-CN", "start_date": "2026-12-10"}
        session_generation = 1
        session_state_version = 1
        active_state = "EXTRACT"
        last_active_at = None

    fsm = AgentFSM(None, _Conv(), anon=False, user_id=None, guest_id="verify")
    events: list[str] = []
    slots_ev: dict = {}
    async for ev in fsm.run({"text": "从桂林出发去阳朔玩两天，2个大人带1个小孩，预算2000元，不想太赶"}):
        events.append(ev["event"])
        if ev["event"] == "slots":
            slots_ev = ev["data"]

    print(f"events: {events}")
    if not slots_ev:
        print("FAIL: 没有产出 slots 事件")
        return False
    slots = slots_ev.get("slots") or {}
    print(
        f"days={slots.get('days')} budget_cny={slots.get('budget_cny')} "
        f"party={slots.get('party')} missing={slots_ev.get('missing')}"
    )
    # 规则抽取对这条话术应当抽到 days=2、budget=2000
    ok = slots.get("days") == 2 and slots.get("budget_cny") == 2000.0
    print("降级路径" + ("生效：规则抽取产出了正确槽位" if ok else "异常：规则抽取未产出预期槽位"))
    return ok


async def main() -> int:
    parser = argparse.ArgumentParser(description="真实 LLM 链路验证")
    parser.add_argument("--fallback", action="store_true", help="额外验证降级路径")
    args = parser.parse_args()

    from app.core.config import get_settings

    s = get_settings()
    print("=== 配置 ===")
    print(f"base_url: {s.deepseek_base_url}")
    print(f"model   : {s.deepseek_model}")
    print(f"api_key : {_mask(s.deepseek_api_key)}")
    if not s.deepseek_api_key:
        print("\nFAIL: 未配置 DEEPSEEK_API_KEY（见 server/.env.local.example）")
        return 1

    print("\n=== run_extract 真实模型验证 ===")
    results = [await _run_case(i, loc, txt) for i, (loc, txt) in enumerate(CASES, 1)]

    ok = all(results)
    print(f"\n=== 结果：{sum(results)}/{len(results)} 通过 ===")

    if args.fallback:
        fb_ok = await _run_fallback()
        ok = ok and fb_ok

    if not ok:
        print("\n提示：结构化输出对模型能力敏感。失败时 run_extract 会返回 None，")
        print("fsm 自动回落规则抽取（这是设计的降级路径，不影响功能可用性）。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
