"""闭馆日修复回归（交付包发现 #9）。

缺陷
----
`_reschedule_or_replace` 早已实现「闭馆日挪天/删除」逻辑，但调用链断了：

    repair() -> _apply_hint() -> _reschedule_or_replace(plan)   # 没传 closed_of

函数开头 `if not days or closed_of is None: return False` 直接返回，
于是「周一闭馆的博物馆排在周一」这种行程**修不掉**——交付包 40 条标注里
SY-013/016/017/018/033 五条都是这个问题。

本测试锁死这条链路：`_reschedule_or_replace` 收到 closed_of 时必须真的挪站。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")



def _plan_with_monday_closed_stop() -> dict:
    """两天行程：D1（周一）排了一个周一闭馆的馆，D2 空。"""
    return {
        "days": [
            {
                "day_index": 1,
                "date": "2026-12-21",   # 周一
                "stops": [
                    {"poi_id": 101, "category": "scenic", "name": "广西民族博物馆"},
                    {"poi_id": 102, "category": "food", "name": "午餐"},
                ],
            },
            {"day_index": 2, "date": "2026-12-22", "stops": []},  # 周二
        ]
    }


def test_closed_weekday_detects_monday() -> None:
    """`_closed_weekday` 能识别 mon / mon,sun / 空值。"""
    from app.validator.repair import _closed_weekday

    assert _closed_weekday("mon", 1, "2026-12-21") is True
    assert _closed_weekday("mon", 2, "2026-12-22") is False
    assert _closed_weekday("mon,sun", 1, "2026-12-21") is True
    assert _closed_weekday("", 1, "2026-12-21") is False
    assert _closed_weekday("none", 1, "2026-12-21") is False
    assert _closed_weekday("unknown", 1, "2026-12-21") is False


def test_reschedule_moves_stop_when_closed_of_provided() -> None:
    """提供 closed_of 时，周一闭馆的馆必须被挪到周二。"""
    from app.validator.repair import _reschedule_or_replace

    plan = _plan_with_monday_closed_stop()
    closed = {101: "mon", 102: ""}
    changed = _reschedule_or_replace(
        plan, closed_of=lambda pid: closed.get(pid, ""), start_date="2026-12-21")

    assert changed is True, "闭馆日修复必须真的改动 plan"
    d1 = [s["poi_id"] for s in plan["days"][0]["stops"]]
    d2 = [s["poi_id"] for s in plan["days"][1]["stops"]]
    assert 101 not in d1, "周一闭馆的馆不应留在周一"
    assert 101 in d2, "应被挪到不闭馆的周二"


def test_reschedule_noop_without_closed_of() -> None:
    """不传 closed_of 时函数原样返回 False——这正是修复前的真实行为。"""
    from app.validator.repair import _reschedule_or_replace

    plan = _plan_with_monday_closed_stop()
    assert _reschedule_or_replace(plan, closed_of=None) is False


def test_repair_passes_closed_of_through() -> None:
    """接线守卫：`repair()` 必须把 closed_of 传给 `_apply_hint`。

    纯静态检查，不依赖 DB——防止「实现还在、参数没传」的回归。
    """
    import inspect

    from app.validator import repair as repair_mod

    src = inspect.getsource(repair_mod.repair)
    assert "closed_of" in src, "repair() 必须接收 closed_of"
    assert "_apply_hint(hint, plan, travel_of" in src
    assert "closed_of=closed_of" in src, "repair() 必须把 closed_of 传下去"


def test_itinerary_service_wires_closed_of() -> None:
    """接线守卫：生成链路必须真的提供 closed_of 闭包。

    2026-12-20 代码分类重构：`itinerary` 已从单文件拆成包，
    生成链路搬到 `itinerary/build.py`，因此源码检查要指向该子模块。
    """
    import inspect

    from app.services.itinerary import build as build_mod

    src = inspect.getsource(build_mod)
    assert "closed_of=_closed_of" in src, "生成链路必须传 closed_of=_closed_of"
    assert "def _closed_of" in src, "必须定义 _closed_of 闭包"


def test_all_days_closed_drops_stop() -> None:
    """所有天都闭馆 → 删掉该站（不给用户闭馆行程）。"""
    from app.validator.repair import _reschedule_or_replace

    plan = {
        "days": [
            {"day_index": 1, "date": "2026-12-21", "stops": [{"poi_id": 201, "category": "scenic"}]},
            {"day_index": 2, "date": "2026-12-22", "stops": [{"poi_id": 202, "category": "scenic"}]},
        ]
    }
    changed = _reschedule_or_replace(
        plan, closed_of=lambda pid: "mon,tue" if pid == 201 else "",
        start_date="2026-12-21")
    ids = [s["poi_id"] for d in plan["days"] for s in d["stops"]]
    assert changed is True
    assert 201 not in ids, "全周闭馆的站应被删除"
