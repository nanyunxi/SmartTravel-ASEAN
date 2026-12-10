"""首页五入口改造 · 验收测试（对应提示词 §7 验收标准）。

这里用真实 DB（devpg）验证「推荐卡带门票与营业时间」这条最难假造的断言；
其余（事件序列、不新增 SSE 名）在 test_home_entries_recommend.py 用桩件覆盖。
无 DB 时 skip，不静默通过。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")

import pytest  # noqa: E402

DB_URL = os.environ.get("DATABASE_URL", "")


def _db():
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    engine = create_engine(DB_URL)
    with engine.connect() as c:
        n = c.execute(text("select count(*) from pois")).scalar()
    if not n:
        pytest.skip("pois 为空：先跑 scripts/import_scenic_cities.py")
    return Session(engine)


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL（devpg）")
def test_sights_recommendation_carries_real_facts() -> None:
    """验收 #2：推荐内容带门票与营业时间，且与 fact_records 对得上。"""
    from app.services import recommend as rec

    db = _db()
    try:
        out = rec.recommend(db, scope="sights", city=None, limit=6, locale="zh-CN")
    finally:
        db.close()

    items = out["items"]
    assert items, "sights 不应为空（已导入 688 条 A 级景区）"
    with_facts = [i for i in items if i["open_hours"] or i["ticket"]]
    assert with_facts, "推荐项必须至少有一条带出门票或营业时间（否则入口等于没有数据）"
    # 出处必须真实：不能是「内部待核清单」占位
    for i in with_facts:
        assert i["citations"], f"{i['name']} 有事实但没带出处"
        assert i["citations"][0]["source_title"] != "内部待核清单", (
            f"{i['name']} 的出处退化成占位文案，说明 fact_sources 关联断了"
        )


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL（devpg）")
def test_recommendation_facts_match_fact_records() -> None:
    """验收 #2 的强断言：卡片上的文字确实来自 fact_records，不是编的。"""
    from sqlalchemy import text

    from app.services import recommend as rec

    db = _db()
    try:
        out = rec.recommend(db, scope="sights", city=None, limit=6, locale="zh-CN")
        for i in out["items"]:
            for field in ("open_hours", "ticket"):
                value = i.get(field)
                if not value:
                    continue
                n = db.execute(
                    text("select count(*) from fact_records where poi_id=:p and answer_text=:v"),
                    {"p": i["poi_id"], "v": value},
                ).scalar()
                assert n and n > 0, f"{i['name']} 的 {field}={value!r} 在 fact_records 里找不到"
    finally:
        db.close()


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL（devpg）")
def test_culture_scope_filters_history_theme() -> None:
    """「文化」入口只推历史人文 / 红色主题。"""
    from app.services import recommend as rec

    db = _db()
    try:
        out = rec.recommend(db, scope="culture", city=None, limit=6, locale="zh-CN")
    finally:
        db.close()
    themes = {i["theme"] for i in out["items"] if i["theme"]}
    assert themes, "culture 入口应至少命中一个带主题的景区"
    assert themes <= {"历史人文", "红色"}, f"culture 混入了非文化类主题: {themes}"


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL（devpg）")
def test_lodging_does_not_fake_scenic() -> None:
    """验收 #3：住宿没有 POI 数据时必须明说，不能拿景区冒充酒店。

    餐饮不再在此列：`import_food_pois.py` 已导入专门 food POI，改由
    test_food_scope_returns_food_pois 覆盖。
    """
    from app.services import recommend as rec

    db = _db()
    try:
        out = rec.recommend(db, scope="lodging", city=None, limit=5, locale="zh-CN")
    finally:
        db.close()
    assert out["items"] == [], "lodging 不该返回条目（库里没有 hotel POI）"
    assert out.get("unavailable_reason"), "lodging 必须给出不可用原因"


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL（devpg）")
def test_food_scope_returns_food_pois_only() -> None:
    """餐饮入口只推 food 类 POI，不能混进景区。"""
    from app.services import recommend as rec

    db = _db()
    try:
        out = rec.recommend(db, scope="food", city=None, limit=6, locale="zh-CN")
    finally:
        db.close()
    items = out["items"]
    if not items:
        # 库里确实没有 food POI 时也要如实给原因，而不是静默空卡
        assert out.get("unavailable_reason") == "NO_FOOD_DATA"
        return
    assert all(i["category"] == "food" for i in items), (
        f"food 入口混入了非餐饮 POI: {[(i['name'], i['category']) for i in items]}"
    )


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL（devpg）")
def test_pois_have_scenic_id_theme_level() -> None:
    """任务 2 的落地证据：台账维度真的进了库（否则 culture 过滤无从谈起）。"""
    from sqlalchemy import text

    db = _db()
    try:
        n_sid = db.execute(text("select count(*) from pois where scenic_id is not null")).scalar()
        n_theme = db.execute(text("select count(*) from pois where theme is not null")).scalar()
        n_level = db.execute(text("select count(*) from pois where level is not null")).scalar()
        n_hours = db.execute(text("select count(*) from fact_records where category='hours'")).scalar()
        n_ticket = db.execute(text("select count(*) from fact_records where category='ticket'")).scalar()
    finally:
        db.close()
    assert n_sid >= 600, f"scenic_id 只写了 {n_sid} 条"
    assert n_theme >= 600, f"theme 只写了 {n_theme} 条"
    assert n_level >= 600, f"level 只写了 {n_level} 条"
    assert n_hours > 0 and n_ticket > 0, f"门票/营业时间事实没进库: hours={n_hours} ticket={n_ticket}"
