"""写操作发起路径测试（任务4 补全：从「用户说要改」到「出 diff 卡」）。

此前 `confirm_gate.save_pending` / `build_confirm_payload` 只有定义、**没有调用方**，
diff 卡永远不会出现。本测试锁住发起路径：
- `_looks_like_replan` 只认明确调整句式（不误拦正常排程）；
- `_parse_replan_change` 只解析确定性可解析的变更（解析不出返回 None）；
- `change_days` 在 `replan_structural` 里被支持。
"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.fsm import AgentFSM  # noqa: E402


def _fsm(db=None, conv=None) -> AgentFSM:
    return AgentFSM(db, conv or SimpleNamespace(id=1, slots={"locale": "zh-CN"}),
                    anon=False, user_id=None, guest_id="g")


# ---------------- 意图判定 ----------------

@pytest.mark.parametrize("text", [
    "改成两天",
    "改三天吧",
    "加个芦笛景区",
    "去掉西街",
    "删掉遇龙河",
    "换个景点",
    "不要兴坪了",
])
def test_looks_like_replan_true(text) -> None:
    assert _fsm()._looks_like_replan(text) is True, text


@pytest.mark.parametrize("text", [
    "帮我排个桂林三天行程",
    "西街几点开门",
    "去桂林玩",
    "你好",
    "",
    "带老人去阳朔两天",
])
def test_looks_like_replan_false(text) -> None:
    """正常排程/问答不能被误判成"要改行程"。"""
    assert _fsm()._looks_like_replan(text) is False, text


# ---------------- 变更解析 ----------------

def test_parse_change_days_cn_numerals() -> None:
    fsm = _fsm()
    change, day = fsm._parse_replan_change("改成两天", None)
    assert change == {"type": "change_days", "days": 2}
    assert day == 1


def test_parse_change_days_arabic() -> None:
    change, _ = _fsm()._parse_replan_change("改 3 天", None)
    assert change == {"type": "change_days", "days": 3}


def test_parse_change_days_out_of_range_returns_none() -> None:
    """超出 1–5 天范围不解析（交给正常流程，不猜）。"""
    change, _ = _fsm()._parse_replan_change("改成 9 天", None)
    assert change is None


def test_parse_change_unknown_returns_none() -> None:
    change, _ = _fsm()._parse_replan_change("随便改改", None)
    assert change is None


# ---------------- 无行程时不拦截 ----------------

@pytest.mark.asyncio
async def test_propose_replan_without_itinerary_passes_through() -> None:
    """还没有行程时 `_propose_replan` 不产出任何事件（调用方会继续正常排程）。"""
    from app.agent import confirm_gate

    conv = SimpleNamespace(id=1, slots={"locale": "zh-CN"})
    fsm = _fsm(db=None, conv=conv)
    events = [ev async for ev in fsm._propose_replan("改成两天")]
    assert events == []
    assert confirm_gate.load_pending(conv) is None


# ---------------- 暂存不写库 ----------------

def test_pending_only_touches_reserved_key() -> None:
    """发起阶段只写保留键，业务槽位一个不动（写库发生在确认之后）。"""
    from app.agent import confirm_gate

    conv = SimpleNamespace(id=1, slots={"locale": "zh-CN", "days": 3})
    pending = confirm_gate.PendingChange(
        token="t1", change={"type": "change_days", "days": 2}, day_index=1,
        created_at=1.0, summary={"diff": {"has_changes": True, "affected_days": [1]}})
    confirm_gate.save_pending(conv, pending)
    assert conv.slots["days"] == 3, "业务槽位不应被改动"
    assert confirm_gate.load_pending(conv) is not None


# ---------------- change_days 被求解链路支持 ----------------

def test_replan_structural_accepts_change_days() -> None:
    """`change_days` 不再是 INVALID_CHANGE_TYPE（走 generate_itinerary 复用求解）。"""
    import inspect

    from app.services import itinerary as svc

    src = inspect.getsource(svc.replan_structural)
    assert 'ctype == "change_days"' in src
    assert "generate_itinerary" in src
