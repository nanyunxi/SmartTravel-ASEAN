"""口味偏好与菜系排除（实测「喜欢吃辣，不喜欢东北口味」全丢）。

两层缺陷：
1. 「喜欢吃辣」规则能抽出 meal_pref=spicy，但**需求卡上没有用餐偏好这一行**，
   用户看不见 → 以为被跳过；
2. 「不喜欢东北口味」（菜系排除）完全没有映射 → diet 空；且只说排除词时
   不算回答，会被再问一遍 → 第 3 次静默跳过、答案直接丢。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.agent.fsm import extract_slots_rules  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402


def _rules(text: str):
    return extract_slots_rules(text, SlotsIn(locale="zh-CN"), None)


def test_spicy_preference_maps_to_meal_pref() -> None:
    s, u = _rules("喜欢吃辣")
    assert s.meal_pref == ["spicy"] and u


def test_combined_preference_and_cuisine_exclusion() -> None:
    """实测原句：正面偏好落 meal_pref，菜系排除落 diet，两者互不覆盖。"""
    s, u = _rules("喜欢吃辣，不喜欢东北口味")
    assert s.meal_pref == ["spicy"]
    assert "no_dongbei" in s.diet
    assert u


def test_cuisine_exclusion_alone_counts_as_answer() -> None:
    """只说排除词也算回答（understood=True）——否则会被追问到第 3 次静默跳过。"""
    s, u = _rules("不喜欢吃羊肉")
    assert "no_lamb" in s.diet and u


def test_cuisine_exclusion_variants() -> None:
    for text, code in [
        ("别推荐海鲜", "no_seafood"),
        ("避开香菜", "no_cilantro"),
        ("不吃内脏", "no_offal"),
    ]:
        s, u = _rules(text)
        assert code in s.diet and u, (text, s.diet, u)


def test_positive_cuisine_mention_not_excluded() -> None:
    """「想吃东北菜」是正面偏好，不该进忌口。"""
    s, _u = _rules("想吃东北菜")
    assert "no_dongbei" not in s.diet


def test_no_spicy_still_works_with_new_trigger() -> None:
    s, _u = _rules("不喜欢吃辣")
    assert "no_spicy" in s.diet


# ---------------- 话题边界：纯问候（规范 B 补充件） ----------------


def test_greeting_short_circuits() -> None:
    """「你好」是问候，不掉进槽位抽取、不触发「理解可能不准」。"""
    from app.agent.intent_router import IntentRouter

    r = IntentRouter().resolve("你好")
    assert r.intent == "general_chat"
    assert r.payload.get("kind") == "greeting"


def test_greeting_with_plan_request_is_not_greeting() -> None:
    """「你好，帮我规划桂林三天」是规划请求，问候分支不能吃掉它。"""
    from app.agent.intent_router import IntentRouter

    r = IntentRouter().resolve("你好，帮我规划桂林三天")
    assert r.intent != "general_chat" or r.payload.get("kind") != "greeting"


# ---------------- 求解器：晚出发 + 早闭园不再 CP Solver fail ----------------


def _solver_req(**over):
    from app.solver.model import SolveRequest

    base = dict(
        days=1, start_date="2026-12-12", start_time="18:00", rhythm="relaxed",
        budget_cny=None, origin_name="桂林市中心", origin_lat=25.28, origin_lng=110.29,
        origin_city="桂林市", party_adults=1, party_elders=0, party_children=0,
        locked_ids=[], matrix={}, relax_budget=False, relax_walk=False,
    )
    base.update(over)
    return SolveRequest(**base)


def _solver_poi(pid: int, **over):
    from app.solver.model import PoiInput

    base = dict(id=pid, name_zh=f"桂林市景点{pid}", lat=25.28, lng=110.29,
                open_min=510, close_min=1050, entry_cutoff_min=990,
                stay_minutes=60, walk_intensity=2, category="scenic")
    base.update(over)
    return PoiInput(**base)


def test_late_start_drops_unschedulable_pois_instead_of_crash() -> None:
    """实测复现：出发时间 18:00、景区 16:30 停止入场 → 旧代码 CP Solver fail
    整个生成中断；现在普通点进 dropped，行程体面输出。"""
    from app.solver.model import solve

    req = _solver_req()
    pois = [_solver_poi(1), _solver_poi(2), _solver_poi(3, category="food", open_min=600, close_min=1320, entry_cutoff_min=1320)]
    outcome = solve(req, pois)
    assert outcome.feasible, f"不应崩溃：{outcome.reason}"
    assert 1 in outcome.stats.get("dropped", []) and 2 in outcome.stats.get("dropped", [])


def test_late_start_locked_unschedulable_gives_no_fit_not_crash() -> None:
    """锁定的点排不进当天 → infeasible（NO_FIT 冲突方案），绝不 CP Solver fail。"""
    from app.solver.model import solve

    req = _solver_req(locked_ids=[7])
    pois = [_solver_poi(7, locked=True), _solver_poi(8)]
    outcome = solve(req, pois)
    assert not outcome.feasible, "锁定点排不进必须如实不可行"
    assert "CP Solver fail" not in outcome.reason
