"""幻觉地名护栏测试（2026-12-19 实测发现）。

缺陷：问「西街门票多少钱」，台账**没有**西街的 ticket 事实（只有 taboo），
模型查不到票务，却答出「您可以到达**大理**后咨询」——大理不在广西，
是纯幻觉，且用户很难察觉（句子通顺、看着像真的）。

修法（两层）：
1. 提示词明确"不要提工具没给过的地名"；
2. **确定性护栏** `scrub_foreign_places`：命中外省地名就清掉那句话。
   提示词已经写了，但实测模型仍会犯，所以必须有代码兜底。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.prep_check import FOREIGN_PLACES, find_foreign_place, scrub_foreign_places  # noqa: E402

# ---------------- 检测 ----------------

@pytest.mark.parametrize("text,expected", [
    ("您可以到达大理后咨询", "大理"),
    ("去丽江玩也不错", "丽江"),
    ("桂林和阳朔都很好", ""),
    ("从南宁到北海", ""),
    ("Dali is nice", "Dali"),
    ("", ""),
])
def test_find_foreign_place(text, expected) -> None:
    assert find_foreign_place(text) == expected


def test_guangxi_cities_not_flagged() -> None:
    """广西 14 城不能被误判（误伤正常回答比漏判更糟）。"""
    guangxi = "桂林 阳朔 南宁 柳州 北海 河池 百色 贵港 崇左 梧州 玉林 钦州 贺州 来宾 防城港"
    assert find_foreign_place(guangxi) == ""


# ---------------- 清洗 ----------------

def test_scrub_drops_only_bad_sentence() -> None:
    """只丢含幻觉的那句，保留其余合法内容。"""
    text = "很抱歉查不到门票价格。您可以到达大理后咨询。建议出发前再确认。"
    cleaned, hit = scrub_foreign_places(text)
    assert hit == "大理"
    assert "大理" not in cleaned
    assert "查不到门票" in cleaned
    assert "出发前再确认" in cleaned


def test_scrub_all_bad_returns_honest_fallback() -> None:
    """全部句子都含幻觉 → 返回诚实的"查不到"，不给半截乱码。"""
    cleaned, hit = scrub_foreign_places("去大理吧。丽江也行。")
    assert hit == "大理"
    assert "大理" not in cleaned and "丽江" not in cleaned
    assert "可靠信息" in cleaned or "确认" in cleaned


def test_scrub_noop_for_clean_text() -> None:
    text = "西街是开放式街区，全天开放。"
    cleaned, hit = scrub_foreign_places(text)
    assert cleaned == text
    assert hit == ""


def test_scrub_empty_text() -> None:
    assert scrub_foreign_places("") == ("", "")


def test_scrub_fallback_per_locale() -> None:
    """四语兜底文案都要能说清"查不到"。"""
    for loc in ("zh-CN", "en", "vi-VN", "th-TH"):
        cleaned, hit = scrub_foreign_places("Dali only.", locale=loc)
        assert hit == "Dali"
        assert cleaned.strip()


def test_foreign_places_covers_common_confusions() -> None:
    """黑名单要覆盖最容易被模型串到的旅游城市。"""
    for place in ("大理", "丽江", "三亚", "张家界", "厦门"):
        assert place in FOREIGN_PLACES
