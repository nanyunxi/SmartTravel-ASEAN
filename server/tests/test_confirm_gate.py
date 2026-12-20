"""写操作确认闸门测试（产品化改造 任务4）。

硬验收（产品化提示词 §任务4 第 3 条）：
- 确认卡出现前 `itineraries` 表无新行；点确认后才有；
- 重排 diff 未确认时不覆盖原行程；
- `Idempotency-Key` 语义不变（本模块不碰它）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import confirm_gate as cg  # noqa: E402


class _Conv:
    def __init__(self, slots=None):
        self.slots = slots or {}
        self.id = 1


def _plan(stops_per_day: list[list[int]], cost: float = 100.0) -> dict:
    return {"days": [
        {"day_index": i + 1, "start_time": "09:00", "end_time": "18:00",
         "cost_cny": cost,
         "stops": [{"poi_id": pid, "name_zh": f"点{pid}", "category": "scenic",
                    "arrive": "09:00", "leave": "10:00"} for pid in stops]}
        for i, stops in enumerate(stops_per_day)
    ]}


# ---------------- token 与过期 ----------------

def test_new_token_is_short_and_unique() -> None:
    a, b = cg.new_token(), cg.new_token()
    assert a != b
    assert len(a) == 12


def test_expired_by_ttl() -> None:
    p = cg.PendingChange(token="t", change={}, day_index=1, created_at=1000.0)
    assert cg.is_expired(p, now=1000.0 + cg.PENDING_TTL_S - 1) is False
    assert cg.is_expired(p, now=1000.0 + cg.PENDING_TTL_S + 1) is True


# ---------------- diff ----------------

def test_build_diff_detects_added_stop() -> None:
    before = _plan([[1, 2]])
    after = _plan([[1, 2, 3]])
    diff = cg.build_diff(before, after)
    assert diff["has_changes"] is True
    assert any(s["poi_id"] == 3 for s in diff["stops_added"])
    assert diff["affected_days"] == [1]


def test_build_diff_detects_removed_stop() -> None:
    diff = cg.build_diff(_plan([[1, 2, 3]]), _plan([[1, 2]]))
    assert any(s["poi_id"] == 3 for s in diff["stops_removed"])


def test_build_diff_budget_delta() -> None:
    diff = cg.build_diff(_plan([[1]], cost=100), _plan([[1]], cost=150))
    assert diff["budget_delta"] == pytest.approx(50.0)


def test_build_diff_no_change() -> None:
    same = _plan([[1, 2]])
    diff = cg.build_diff(same, same)
    assert diff["has_changes"] is False
    assert diff["affected_days"] == []


def test_build_diff_ignores_meal_stops() -> None:
    """用餐占位不算"站点增减"（用户不关心午餐块位置微调）。"""
    before = {"days": [{"day_index": 1, "stops": [
        {"poi_id": 1, "category": "scenic"}, {"poi_id": None, "category": "meal"}]}]}
    after = {"days": [{"day_index": 1, "stops": [
        {"poi_id": 1, "category": "scenic"}]}]}
    diff = cg.build_diff(before, after)
    assert diff["stops_removed"] == []


def test_plan_fingerprint_stable() -> None:
    p = _plan([[1, 2]])
    assert cg.plan_fingerprint(p) == cg.plan_fingerprint(p)
    assert cg.plan_fingerprint(p) != cg.plan_fingerprint(_plan([[2, 1]]))


# ---------------- 暂存与解析 ----------------

def test_save_load_clear_pending() -> None:
    conv = _Conv()
    p = cg.PendingChange(token="abc", change={"type": "add_poi", "poi_id": 3},
                         day_index=1, created_at=1000.0,
                         summary={"diff": cg.build_diff(_plan([[1]]), _plan([[1, 3]]))})
    cg.save_pending(conv, p)
    got = cg.load_pending(conv)
    assert got is not None and got.token == "abc"
    assert cg.PENDING_KEY in conv.slots
    cg.clear_pending(conv)
    assert cg.load_pending(conv) is None
    assert cg.PENDING_KEY not in conv.slots


def test_resolve_confirm() -> None:
    conv = _Conv()
    cg.save_pending(conv, cg.PendingChange(token="tok1", change={"type": "add_poi"},
                                           day_index=1, created_at=__import__("time").time()))
    action, pending = cg.resolve_choice(
        {"slot": cg.CONFIRM_REPLAN_SLOT, "value": {cg.CONFIRM_FLAG: "tok1"}}, conv)
    assert action == "confirm"
    assert pending is not None and pending.token == "tok1"


def test_resolve_cancel() -> None:
    conv = _Conv()
    cg.save_pending(conv, cg.PendingChange(token="tok2", change={}, day_index=1,
                                           created_at=__import__("time").time()))
    action, _ = cg.resolve_choice({"value": {cg.CANCEL_FLAG: "tok2"}}, conv)
    assert action == "cancel"


def test_resolve_token_mismatch_rejected() -> None:
    """点了旧卡（token 不匹配）→ mismatch，**不执行**。"""
    conv = _Conv()
    cg.save_pending(conv, cg.PendingChange(token="new_token", change={}, day_index=1,
                                           created_at=__import__("time").time()))
    action, _ = cg.resolve_choice({"value": {cg.CONFIRM_FLAG: "old_token"}}, conv)
    assert action == "mismatch"


def test_resolve_expired_rejected() -> None:
    conv = _Conv()
    cg.save_pending(conv, cg.PendingChange(token="tok3", change={}, day_index=1,
                                           created_at=0.0))
    action, _ = cg.resolve_choice({"value": {cg.CONFIRM_FLAG: "tok3"}}, conv)
    assert action == "expired"


def test_resolve_no_pending_is_expired() -> None:
    action, _ = cg.resolve_choice({"value": {cg.CONFIRM_FLAG: "x"}}, _Conv())
    assert action == "expired"


def test_resolve_non_confirm_choice_returns_none() -> None:
    """普通选项卡（不是 diff 卡）→ none，交给既有分支。"""
    action, pending = cg.resolve_choice({"slot": "days", "value": 2}, _Conv())
    assert action == "none" and pending is None


# ---------------- 确认卡 payload ----------------

def test_confirm_payload_shape() -> None:
    """复用 `ask` 事件：slot/options/question_key 齐备，不新增事件类型。"""
    p = cg.PendingChange(
        token="tok", change={"type": "add_poi", "poi_id": 3}, day_index=1,
        created_at=1000.0,
        summary={"diff": cg.build_diff(_plan([[1, 2]]), _plan([[1, 2, 3]]))})
    payload = cg.build_confirm_payload(p)
    assert payload["slot"] == cg.CONFIRM_REPLAN_SLOT
    assert payload["question_key"] == "ask.confirmReplan"
    assert len(payload["options"]) == 2
    flags = [list(o["value"].keys())[0] for o in payload["options"]]
    assert cg.CONFIRM_FLAG in flags and cg.CANCEL_FLAG in flags
    # 两个按钮都带 token
    for o in payload["options"]:
        assert list(o["value"].values())[0] == "tok"


def test_confirm_payload_preview_mentions_added_stop() -> None:
    p = cg.PendingChange(
        token="tok", change={"type": "add_poi", "poi_id": 3}, day_index=1,
        created_at=1000.0,
        summary={"diff": cg.build_diff(_plan([[1]]), _plan([[1, 3]]))})
    preview = cg.build_confirm_payload(p)["summary"]["preview"]
    assert "点3" in preview
    assert "第1天" in preview


def test_describe_change_labels() -> None:
    assert "加一个点" in cg.describe_change({"type": "add_poi", "poi_id": 3})
    assert "改天数" in cg.describe_change({"type": "change_days", "days": 2})


# ---------------- 关键契约：未确认不写 ----------------

def test_pending_does_not_touch_itinerary() -> None:
    """**核心断言**：暂存变更只写会话保留键，不碰任何行程数据。

    真正的写库发生在 `_run_confirmed_replan`（只有 confirm 才走到）。
    """
    conv = _Conv()
    before = dict(conv.slots)
    cg.save_pending(conv, cg.PendingChange(token="t", change={"type": "add_poi"},
                                           day_index=1, created_at=1.0))
    # 只有保留键被写，业务槽位一个没动
    changed_keys = set(conv.slots) - set(before)
    assert changed_keys == {cg.PENDING_KEY}
