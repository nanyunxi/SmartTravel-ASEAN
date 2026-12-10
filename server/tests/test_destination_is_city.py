"""destination 必须是城市名（不能是县级地名）。

用户报告「卡在这里不再回复」，实际查出两个独立问题：

1. **429 日限流**（不是 UI bug）：`rl:user:2:day = 108 > 限额 100`，
   用户每条消息都被拒，前端只弹一个 toast，看起来像"卡住"。
   已把开发期限额提高到 500/天（`server/.env.local`）。

2. **destination 被写成县级地名**：用户在住宿步骤说「阳朔县」，
   对象决策把 `destination=['阳朔']` 写进去；而 `destination` 存的是**城市名**
   （`pois.city` 的口径），`load_candidates` 按城市过滤时一条都匹配不到
   → 2 天只排出 1 个站点（实测）。

本文件守第 2 条：`city_of_place` 必须把县级/片区名映射回所属城市。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import slot_policy  # noqa: E402
from app.agent.trip_object_decision import city_of_place  # noqa: E402


@pytest.mark.parametrize("name,expect", [
    # 城市本身
    ("桂林", "桂林市"),
    ("桂林市", "桂林市"),
    ("南宁", "南宁市"),
    ("北海", "北海市"),
    # 县级地名 → 所属城市
    ("阳朔", "桂林市"),
    ("阳朔县", "桂林市"),
    ("兴坪", "桂林市"),
    ("兴坪镇", "桂林市"),
    ("涠洲岛", "北海市"),
    # 住宿区域名 → 所属城市
    ("桂林市区", "桂林市"),
    ("南宁市区", "南宁市"),
    ("北海市区", "北海市"),
])
def test_city_of_place_maps_to_city(name, expect) -> None:
    assert city_of_place(name) == expect


def test_city_of_place_result_is_a_real_city() -> None:
    """映射结果必须是 `CITY_CHOICES` 里真实存在的城市。

    这是 `load_candidates` 按城市过滤的前提：如果映射出一个不在表里的值，
    候选集会直接为空，行程只剩兜底站点。
    """
    cities = {cn for _code, cn in slot_policy.CITY_CHOICES}
    for name in ("阳朔", "兴坪", "涠洲岛", "桂林", "南宁", "北海"):
        assert city_of_place(name) in cities, f"{name} 映射出了非城市值"


def test_city_of_place_unknown_passthrough() -> None:
    """解析不出来时原样返回（不静默改成别的城市）。"""
    assert city_of_place("某个没听过的地方") == "某个没听过的地方"
    assert city_of_place("") == ""


def test_destination_written_as_city_in_apply_trip_target() -> None:
    """`_apply_trip_target` 写 destination 时必须过 city_of_place。

    多目的地改造（任务 2.2）后，destination 变成列表：每个对象都要先
    `city_of_place` 归一再去重，不能把「阳朔」原话写进去。
    """
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "app" / "agent" / "fsm.py").read_text(
        encoding="utf-8"
    )
    start = src.index("def _apply_trip_target(")
    body = src[start:start + 3200]
    assert "city_of_place(" in body, "_apply_trip_target 未把地名映射成城市"
    assert 'update["destination"] = dests[:3]' in body, "destination 未使用映射后的城市名"
