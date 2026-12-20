"""多语名音译规则回归。

背景
----
机翻景点名会**错**：`遇龙河` → `Sông Yulong`（用拼音），而越南人实际说
`Sông Ngọc Long`；`象山` → `Núi Voi`（意译），官方景点名是 `Núi Vòi Voi`。

音译不同：专名走拼音、类型词走词典，这是 GB/T 30240 对中国地名罗马化的
标准做法，跨语种一致且可逆。本测试锁死这套规则的关键行为。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")

import pytest  # noqa: E402


def test_scenic_strips_admin_prefix() -> None:
    """行政区前缀必须剥离——用户不会说全称。"""
    from app.facts.name_translit import translate_scenic

    r = translate_scenic("广西壮族自治区南宁市宾阳县古辣稻花香里旅游区")
    assert r is not None
    assert "Guangxi" not in r["en"], "不应保留行政区拼音"
    assert "Nanning" not in r["en"], "不应保留市级拼音"
    assert "Guladaohuaxiangli" in r["en"], "应保留核心专名"


def test_scenic_translates_type_word() -> None:
    """类型词必须翻译，不能音译。"""
    from app.facts.name_translit import translate_scenic

    r = translate_scenic("九龙瀑布群景区")
    assert r is not None
    assert r["en"].endswith("Scenic Area"), f"景区应译为 Scenic Area，实际 {r['en']}"
    assert "Jiulongpubuqun" in r["en"], "专名应音译"


def test_scenic_compound_suffix() -> None:
    """复合后缀要整体识别：森林公园景区 = Forest Park + Scenic Area。"""
    from app.facts.name_translit import translate_scenic

    r = translate_scenic("隆林县后龙山森林公园景区")
    assert r is not None
    assert "Forest Park" in r["en"], f"森林公园应译为 Forest Park，实际 {r['en']}"
    assert "Scenic Area" in r["en"]


def test_scenic_vietnamese_puts_type_first() -> None:
    """越南语/泰语习惯「类型词 + 专名」，英文是「专名 + 类型词」。"""
    from app.facts.name_translit import translate_scenic

    r = translate_scenic("九龙瀑布群景区")
    assert r is not None
    assert r["en"].startswith("Jiulong"), f"英文应专名在前，实际 {r['en']}"
    assert r["vi"].startswith("Khu"), f"越南语应类型词在前，实际 {r['vi']}"


def test_food_translates_type_and_branch() -> None:
    """餐厅：品牌音译 + 类型词翻译 + 分店名。"""
    from app.facts.name_translit import translate_food

    r = translate_food("大师傅金奖啤酒鱼(优享店)")
    assert r is not None
    assert "Beer Fish" in r["en"], f"啤酒鱼应译为 Beer Fish，实际 {r['en']}"
    assert "Branch" in r["en"], "分店应译为 Branch"


def test_food_tail_branch() -> None:
    """末尾直接跟分店词（无括号）也要识别。"""
    from app.facts.name_translit import translate_food

    r = translate_food("61号餐吧总店")
    assert r is not None
    assert "Restaurant" in r["en"] or "Bar" in r["en"], f"餐吧应译出，实际 {r['en']}"
    assert "Main Branch" in r["en"], "总店应译为 Main Branch"


def test_translit_never_returns_empty() -> None:
    """空名/纯符号不崩。"""
    from app.facts.name_translit import translate_food, translate_scenic

    assert translate_scenic("") is None
    assert translate_food("") is None


@pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"), reason="需要 DATABASE_URL")
def test_all_active_pois_have_names() -> None:
    """595 条 active POI 必须全部有 en/vi/th 译名。

    这是 2026-12-19 补齐后的基线：官方表 9 + 机翻 381 + 音译 205 = 595。
    """
    from sqlalchemy import create_engine, text

    e = create_engine(os.environ["DATABASE_URL"])
    with e.connect() as c:
        missing = c.execute(text(
            "select count(*) from pois where status='active' "
            "and (name_en is null or name_en='' "
            "     or name_vi is null or name_vi='' "
            "     or name_th is null or name_th='')")).scalar()
    assert missing == 0, f"仍有 {missing} 条 active POI 缺译名"
