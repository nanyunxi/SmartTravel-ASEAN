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
