"""外部行程评测驱动的两条新规则（2026-12-19）。

来源：20 条人工审核攻略的 52 处人工批判，其中 17 处现有体系无覆盖。
本文件覆盖新增的两条（soft）：

1. `return_anchor_missing`（人工提及 4 处）
   「D-last 排完景点就结束，没说怎么回去、赶不赶得上车」——
   用户最容易被卡住的正是这一段。

2. `advance_booking_missing`（人工提及 5 处）
   「遇龙河竹筏要提前抢票」「德天要预约」——
   排进行程但没提示怎么进得去，到现场才发现没票。

两条都定 **soft**：用户看到提示可以自己补，不该因此阻塞交付。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.validator.checker import validate  # noqa: E402
from app.validator.verdict import (  # noqa: E402
    LEGACY_CODE_TO_RULE,
    RULE_LEVELS,
    decide_status,
    normalize_issues,
)


def _stop(pid: int, *, category="scenic", **extra) -> dict:
    s = {
        "poi_id": pid, "name_zh": f"点{pid}", "category": category,
        "arrive": "09:00", "leave": "10:00", "stay_minutes": 60,
        "walk_minutes": 0, "locked": False,
        "travel": {"mode": "walking", "minutes": 0, "distance_m": 0,
                   "from": "origin", "from_zh": "", "to_zh": "",
                   "estimated": False, "buffer_minutes": 0, "wait_minutes": 0},
        "ticket_cny": 0.0, "ticket_known": True, "citations": [], "warnings": [],
    }
    s.update(extra)
    return s


def _plan(days: list[list[dict]], **day_extra) -> dict:
    out = []
    for i, stops in enumerate(days):
        d = {"day_index": i + 1, "start_time": "09:00", "end_time": "18:00", "stops": stops}
        d.update(day_extra)
        out.append(d)
    return {"days": out}


_SLOTS = {"rhythm": "relaxed", "party": {"adults": 1}}


# ---------------- 规则注册 ----------------

def test_new_rules_are_soft() -> None:
    assert RULE_LEVELS["return_anchor_missing"] == "soft"
    assert RULE_LEVELS["advance_booking_missing"] == "soft"


def test_new_codes_map_to_rules() -> None:
    assert LEGACY_CODE_TO_RULE["RETURN_ANCHOR_MISSING"] == "return_anchor_missing"
    assert LEGACY_CODE_TO_RULE["ADVANCE_BOOKING_MISSING"] == "advance_booking_missing"


def test_soft_rules_do_not_block_pass() -> None:
    """soft 不阻塞：有这两条 issue 时 verdict 仍是 pass。"""
    issues = normalize_issues([
        {"code": "RETURN_ANCHOR_MISSING", "refs": ["day:2"]},
        {"code": "ADVANCE_BOOKING_MISSING", "refs": ["poi:7"]},
    ])
    assert all(i.level == "soft" for i in issues)
    assert decide_status(issues) == "pass"


# ---------------- return_anchor_missing ----------------

def test_last_day_without_return_leg_warns() -> None:
    """最后一天有站点但没有返程段 → 提示。"""
    report = validate(_plan([[_stop(1)], [_stop(2)]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "RETURN_ANCHOR_MISSING" in codes


def test_last_day_with_return_leg_no_warn() -> None:
    """有返程段就不提示。"""
    plan = _plan([[_stop(1)], [_stop(2)]])
    plan["days"][-1]["return_leg"] = {"minutes": 20, "to_zh": "桂林站"}
    report = validate(plan, _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "RETURN_ANCHOR_MISSING" not in codes


def test_empty_last_day_no_return_warning() -> None:
    """最后一天没站点 → 不提示（没行程就没有返程可言）。"""
    report = validate(_plan([[_stop(1)], []]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "RETURN_ANCHOR_MISSING" not in codes


def test_return_anchor_is_not_error() -> None:
    """是 warning 不是 error（不阻塞交付）。"""
    report = validate(_plan([[_stop(1)]]), _SLOTS)
    assert "RETURN_ANCHOR_MISSING" not in [e["code"] for e in report["errors"]]


# ---------------- advance_booking_missing ----------------

def test_booking_required_without_note_warns() -> None:
    """站点需预约但没提示 → 警告。"""
    stop = _stop(7, advance_booking=True)
    report = validate(_plan([[stop]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "ADVANCE_BOOKING_MISSING" in codes
    hit = next(w for w in report["warnings"] if w["code"] == "ADVANCE_BOOKING_MISSING")
    assert "poi:7" in hit["refs"]


def test_booking_required_with_note_no_warn() -> None:
    """已提示过预约 → 不警告。"""
    stop = _stop(7, advance_booking=True, booking_noted=True)
    report = validate(_plan([[stop]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "ADVANCE_BOOKING_MISSING" not in codes


def test_no_booking_flag_no_warn() -> None:
    """不需要预约的站点不提示（避免误伤）。"""
    report = validate(_plan([[_stop(1)]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "ADVANCE_BOOKING_MISSING" not in codes


def test_booking_refs_capped_at_five() -> None:
    """refs 最多列 5 个（避免 warning 撑爆）。"""
    stops = [_stop(i, advance_booking=True) for i in range(1, 9)]
    report = validate(_plan([stops]), _SLOTS)
    hit = next(w for w in report["warnings"] if w["code"] == "ADVANCE_BOOKING_MISSING")
    assert len(hit["refs"]) <= 5


# ---------------- poi_type_repeated（人工 3 处） ----------------

def test_same_theme_twice_in_one_day_warns() -> None:
    """同一天连看两个溶洞 → 审美重复提示。"""
    stops = [_stop(1, theme="溶洞"), _stop(2, theme="溶洞")]
    report = validate(_plan([stops]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "POI_TYPE_REPEATED" in codes


def test_different_themes_no_warn() -> None:
    stops = [_stop(1, theme="溶洞"), _stop(2, theme="自然山水")]
    report = validate(_plan([stops]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "POI_TYPE_REPEATED" not in codes


def test_same_theme_across_days_no_warn() -> None:
    """跨天重复不判——多日行程每天看一个溶洞是正常节奏。"""
    report = validate(_plan([[_stop(1, theme="溶洞")], [_stop(2, theme="溶洞")]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "POI_TYPE_REPEATED" not in codes


def test_missing_theme_not_flagged() -> None:
    """没有 theme 数据时不误判（缺字段 ≠ 重复）。"""
    report = validate(_plan([[_stop(1), _stop(2)]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "POI_TYPE_REPEATED" not in codes


# ---------------- daytime_idle（人工 1 处） ----------------

def test_single_stop_short_span_warns() -> None:
    """一天只排 1 个点且跨度 <4 小时 → 白天空置提示。"""
    stop = _stop(1)
    stop["arrive"], stop["leave"] = "09:00", "10:00"
    report = validate(_plan([[stop]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "DAYTIME_IDLE" in codes


def test_single_stop_long_span_no_warn() -> None:
    """只排 1 个点但玩得久（跨度够）→ 不提示。"""
    stop = _stop(1)
    stop["arrive"], stop["leave"] = "09:00", "16:00"
    report = validate(_plan([[stop]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "DAYTIME_IDLE" not in codes


def test_two_stops_no_idle_warn() -> None:
    report = validate(_plan([[_stop(1), _stop(2)]]), _SLOTS)
    codes = [w["code"] for w in report["warnings"]]
    assert "DAYTIME_IDLE" not in codes


# ---------------- walk_cap_exceeded（人工 2 处，hard） ----------------

def test_walk_cap_rule_is_hard() -> None:
    """走不动的行程是真的不可执行 → hard。"""
    assert RULE_LEVELS["walk_cap_exceeded"] == "hard"


def test_walk_cap_code_maps_to_rule() -> None:
    assert LEGACY_CODE_TO_RULE["WALK_CAP_EXCEEDED"] == "walk_cap_exceeded"


def test_walk_cap_exceeded_reported() -> None:
    """单日步行超上限 → error（原有能力，现在有 ruleId 可见）。"""
    stop = _stop(1)
    stop["walk_minutes"] = 400
    report = validate(_plan([[stop]]), _SLOTS)
    assert "WALK_CAP_EXCEEDED" in [e["code"] for e in report["errors"]]
