"""测试辅助：把「附加追问」全部跳过，直达确认卡。

背景：`ASKABLE_EXTRA` 现在有 4 项（start_time / destination / lodging_area / meal_pref），
一轮问一个。任何验证「主链路」的用例都必须先把它们用 `__assume__` 跳过，
否则会停在第一项追问上。

这个模块集中处理，避免每个测试各写一遍、各写错一遍。
"""
from __future__ import annotations

from typing import Any

from app.agent import slot_policy
from app.agent.fsm import AgentFSM

#: 跳过附加追问时用的默认 choice 值
ASSUME = {"__assume__": True}


async def drain_extra_asks(fsm: AgentFSM, events: list[dict],
                           *, max_rounds: int = 8) -> tuple[list[dict], list[dict]]:
    """反复跳过「可跳过」的追问，直到出现非附加项（通常是 confirm）。

    返回 `(最后一轮的 events, 所有经过的 ask 事件)`。
    调用方据此断言「确认卡出现了」。

    **2026-12-20 扩展**：除 `ASKABLE_EXTRA` 外，`start_date` 也要能跳过。
    原因：依赖追问闸门会在「用户给了时间但没说哪天」时追问日期
    （真实缺陷修复，见 `tests/test_clarify_default_date.py`）。
    测试里的输入形如「阳朔一天，9点出发」正好命中该场景。
    日期虽是真实需求，但**测试关注的是求解链路**，所以这里统一按「用默认」
    跳过——真实用户当然会回答日期。
    """
    seen: list[dict] = [e for e in events if e["event"] == "ask"]
    extra = set(slot_policy.ASKABLE_EXTRA) | {"start_date"}
    rounds = 0
    while rounds < max_rounds:
        ask = next((e for e in events if e["event"] == "ask"), None)
        if ask is None or ask["data"].get("slot") not in extra:
            break
        slot = ask["data"]["slot"]
        events = [ev async for ev in fsm.run({"choice": {"slot": slot, "value": ASSUME}})]
        seen.extend(e for e in events if e["event"] == "ask")
        rounds += 1
    return events, seen


async def run_to_confirm(fsm: AgentFSM, text: str) -> tuple[list[dict], list[dict]]:
    """跑一轮输入并跳过所有附加追问，停在确认卡。"""
    events = [ev async for ev in fsm.run({"text": text})]
    return await drain_extra_asks(fsm, events)


async def confirm_and_run(fsm: AgentFSM) -> list[dict]:
    """点「就按这个生成」，返回求解阶段的事件。"""
    return [ev async for ev in fsm.run(
        {"choice": {"slot": "confirm", "value": {"__confirm__": True}}}
    )]


def find_ask(events: list[dict], slot: str) -> dict | None:
    return next((e for e in events
                 if e["event"] == "ask" and e["data"].get("slot") == slot), None)


def codes_of(events: list[dict], event: str = "warning") -> list[Any]:
    return [e["data"].get("code") for e in events if e["event"] == event]
