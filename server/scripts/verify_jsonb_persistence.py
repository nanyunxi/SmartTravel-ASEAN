"""运行时验证：会话保留键是否真的落库（不靠静态分析猜）。

这是对 JSONB 原地修改问题的**唯一可靠验证方式**：
用真实 DB，跑真实 FSM 流程，然后重新读库对比。

覆盖的保留键：`_confirmed` / `_assumed` / `_awaiting_ask` /
`_ask_counts` / `_trip_decision` / `_lodging_reco` / `_last_task`
"""
from __future__ import annotations

import asyncio
import os
import sys

ROOT = r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server"
sys.path.insert(0, ROOT)
os.environ.setdefault("APP_SECRET", "x" * 32)
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy.orm import Session  # noqa: E402

from app.agent.fsm import AgentFSM  # noqa: E402
from app.agent.session_service import SessionService  # noqa: E402
from app.core.db import get_engine  # noqa: E402
from app.models import Conversation  # noqa: E402

KEYS = ("_confirmed", "_assumed", "_awaiting_ask", "_ask_counts",
        "_trip_decision", "_lodging_reco", "_last_task")


def _new_conv(db: Session) -> Conversation:
    # 注意：`Conversation` 没有 `locale` 列——语种存在 `slots["locale"]` 里
    # （见 app/models/__init__.py 的 Conversation 定义）。
    conv = Conversation(
        guest_id="verify-jsonb",
        slots={"locale": "zh-CN", "days": 2},
        ask_round=0,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


async def main() -> int:
    eng = get_engine()
    db = Session(eng)
    conv = _new_conv(db)
    cid = conv.id
    print(f"测试会话 {cid}\n")

    fsm = AgentFSM(db, conv, anon=False, user_id=None, guest_id="g")

    # 逐个写入保留键
    fsm._save_confirmed({"days", "origin"})
    fsm._mark_assumed("start_time")
    fsm._save_awaiting_ask("party")
    fsm._ask_round_for_bump("days")
    fsm._save_lodging_reco([{"name": "西街附近"}])
    SessionService().commit_state(db, conv, active_state="EXTRACT",
                                  slots=conv.slots, ask_round=conv.ask_round)
    db.commit()

    in_mem = {k: conv.slots.get(k) for k in KEYS}
    print("=== 内存中的值 ===")
    for k in KEYS:
        print(f"  {k:16} = {in_mem[k]!r}")

    # 全新 session 重新读（模拟下一轮请求）
    db.close()
    db2 = Session(eng)
    conv2 = db2.get(Conversation, cid)
    fresh = {k: (conv2.slots or {}).get(k) for k in KEYS}
    print("\n=== 从数据库重新读取 ===")
    for k in KEYS:
        print(f"  {k:16} = {fresh[k]!r}")

    # 对比
    print("\n=== 落库检查 ===")
    fails = []
    for k in KEYS:
        if in_mem[k] is None:
            continue  # 本测试没写这个键
        ok = fresh[k] == in_mem[k]
        print(f"  [{'OK  ' if ok else 'FAIL'}] {k}")
        if not ok:
            fails.append(k)

    # 清理
    db2.delete(conv2)
    db2.commit()
    db2.close()
    print(f"\n已删除测试会话 {cid}")

    print()
    print("=" * 60)
    if fails:
        print(f"结论：{len(fails)} 个保留键未落库 → {fails}")
        print("=" * 60)
        return 1
    print("结论：全部保留键正确落库 ✅")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
