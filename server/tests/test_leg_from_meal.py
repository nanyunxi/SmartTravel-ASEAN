"""leg_from_mismatch 校验的 meal 段误报修复（交付包发现 #8）。

缺陷
----
排程器为午餐/晚餐生成**合成站点**（哨兵 id `-1`/`-2`，`travel.from="meal"`），
meal 之后的站点 `from` 直接指向上一个**真实** POI（跳过 meal）。

旧 `verify_leg_from` 把 meal 当普通站点参与链路校验，产生两条必然误报：

    poi=150 from=poi_720
    poi=-2  from=meal        ← 误报「起点 meal 不是上一站 poi_150」
    poi=105 from=poi_150     ← 误报「起点 poi_150 不是上一站 poi_-2」

实测 116 条历史行程里，所有含 meal 的行程都命中这两条。

修复要点
--------
- 合成站点（-1/-2/None）**不校验、不更新锚点**；
- `travel.from` 允许 `origin`（首站）与 `meal`（合成点）两个非 POI 取值；
- **真实错位仍必须被抓到**（不能为了消除误报而放过真 bug）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")



def _verify(stops):
    from app.validator.time_chain import verify_leg_from
    return verify_leg_from(stops)


def test_meal_stop_does_not_trigger_mismatch() -> None:
    """meal 合成站及其后续站不应误报。"""
    stops = [
        {"poi_id": 720, "category": "food", "travel": {"from": "origin"}},
        {"poi_id": 150, "category": "scenic", "travel": {"from": "poi_720"}},
        {"poi_id": -2, "category": "meal", "travel": {"from": "meal"}},
        {"poi_id": 105, "category": "scenic", "travel": {"from": "poi_150"}},
    ]
    assert _verify(stops) == [], "meal 段不应产生 leg_from_mismatch"


def test_lunch_sentinel_minus_one_also_ok() -> None:
    """午餐哨兵 id=-1 同样适用。"""
    stops = [
        {"poi_id": 36, "category": "scenic", "travel": {"from": "origin"}},
        {"poi_id": -1, "category": "meal", "travel": {"from": "meal"}},
        {"poi_id": 9, "category": "scenic", "travel": {"from": "poi_36"}},
    ]
    assert _verify(stops) == []


def test_none_poi_id_treated_as_synthetic() -> None:
    """poi_id=None 的合成站（insert_meal 产物）也不应误报。"""
    stops = [
        {"poi_id": 101, "category": "scenic", "travel": {"from": "origin"}},
        {"poi_id": None, "category": "meal", "travel": {"from": "meal"}},
        {"poi_id": 102, "category": "scenic", "travel": {"from": "poi_101"}},
    ]
    assert _verify(stops) == []


def test_real_mismatch_still_caught() -> None:
    """真实错位必须仍被抓到——不能为消误报放过真 bug。"""
    stops = [
        {"poi_id": 720, "category": "food", "travel": {"from": "origin"}},
        {"poi_id": 150, "category": "scenic", "travel": {"from": "poi_720"}},
        {"poi_id": 85, "category": "scenic", "travel": {"from": "poi_150"}},
        {"poi_id": -2, "category": "meal", "travel": {"from": "meal"}},
        {"poi_id": 105, "category": "scenic", "travel": {"from": "poi_150"}},
    ]
    issues = _verify(stops)
    assert len(issues) == 1, "poi_105 的 from 指向 poi_150 而非 poi_85，应报错"
    assert issues[0]["ruleId"] == "leg_from_mismatch"
    assert issues[0]["target"] == "poi_105"


def test_first_stop_origin_allowed() -> None:
    """首站 from=origin 是合法的。"""
    stops = [{"poi_id": 101, "travel": {"from": "origin"}}]
    assert _verify(stops) == []


def test_empty_and_single_stop() -> None:
    """空站/单站不应崩，也不应报错。"""
    assert _verify([]) == []
    assert _verify([{"poi_id": 1}]) == []
