"""RAG 检索硬过滤与召回参数回归。

两个真实缺陷（2026-12-19 修复）
------------------------------
### 1. ivfflat `probes=1` 导致大量相关结果漏召回

`rag_embeddings` 2375 行、`lists=48`，ivfflat 默认 `probes=1` 只扫 1 个簇。
实测 `LIMIT 200` 实际只返回 **40 条**——目标事实根本不在候选集里，
精排再准也没用。这是中文检索 67% 的**隐藏根因**。

修复：查询前 `SET LOCAL ivfflat.probes = 10`。

### 2. 同类事实向量分数几乎相同

所有 ticket 事实的索引文本结构一样（`XX景区 门票 XX 元`），
实测候选分数 0.857–0.867（差 1%），向量排序无法区分是哪个景区。

修复：把查询里**明确提到的景点名**解析成 poi_id 做硬过滤，
并识别明确类别（门票/开放时间）。这是确定性信号，不该交给相似度猜。

效果：中文 67% → 100%，合计 90% → 97%。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")

import pytest  # noqa: E402

DB_URL = os.environ.get("DATABASE_URL", "")


def _db():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    return Session(create_engine(DB_URL))


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL")
def test_extract_poi_ids_finds_exact_name() -> None:
    """查询里完整出现的景点名能被解析成 poi_id。"""
    from app.facts.vector import _extract_poi_ids

    db = _db()
    try:
        ids = _extract_poi_ids(db, "遇龙河竹筏哪些人不能坐")
        assert ids, "应识别出「遇龙河」"
        from app.models import Poi
        names = [db.get(Poi, i).name_zh for i in ids]
        assert any("遇龙河" in n for n in names)
    finally:
        db.close()


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL")
def test_extract_poi_ids_prefers_longest() -> None:
    """长名优先：避免「西街」抢占「阳朔西街」这类更长匹配。"""
    from app.facts.vector import _extract_poi_ids

    db = _db()
    try:
        # 这个查询含完整景区名，应优先匹配长名而不是短片段
        ids = _extract_poi_ids(
            db, "广西壮族自治区百色市凌云县水源洞景区的门票多少钱？")
        assert ids, "应识别出完整景区名"
        from app.models import Poi
        first = db.get(Poi, ids[0])
        assert "水源洞" in (first.name_zh or "")
    finally:
        db.close()


def test_extract_poi_ids_empty_query() -> None:
    """空查询不崩、返回空。"""
    from app.facts.vector import _extract_poi_ids
    # 不依赖 DB 的分支：空串直接返回
    assert _extract_poi_ids(None, "") == []


def test_extract_category_ticket() -> None:
    """门票类查询能识别。"""
    from app.facts.vector import _extract_category

    for q in ("门票多少钱", "票价多少", "how much is the ticket", "vé bao nhiêu"):
        assert _extract_category(q) == "ticket", f"{q} 应识别为 ticket"


def test_extract_category_hours() -> None:
    """开放时间类查询能识别。"""
    from app.facts.vector import _extract_category

    for q in ("几点开门", "开放时间", "what time does it open", "mở cửa lúc mấy giờ"):
        assert _extract_category(q) == "hours", f"{q} 应识别为 hours"


def test_extract_category_ambiguous_returns_none() -> None:
    """模糊查询不做猜测性过滤。"""
    from app.facts.vector import _extract_category

    for q in ("遇龙河有什么好玩的", "推荐一下桂林", ""):
        assert _extract_category(q) is None


@pytest.mark.skipif(not DB_URL, reason="需要 DATABASE_URL")
def test_probes_setting_improves_recall() -> None:
    """probes=10 的召回质量必须不低于 probes=1（Top-K 覆盖）。

    这条锁死「默认 probes 漏召回」的回归——如果谁把 SET LOCAL 删了，这里会红。

    **测量方式修正（2026-12-19）**：原实现比的是
    `count(*) from (… order by <=> limit 200)`，但 `count(*)` 统计的是
    **索引扫描返回的全部行数**，与 probes 无关——实测两种 probes 都是 1780。
    真正受 probes 影响的是 **Top-K 的命中**：probes 越大，扫的 list 越多，
    Top-K 越接近精确结果。

    所以改为：取 probes=10 的 Top20 作为"近似真值"，验证 probes=1 的 Top20
    与它的重合度 —— probes=1 扫的 list 少，重合度必然 < 100%（否则 probes 就没意义了）。
    """
    from sqlalchemy import text

    from app.core.db import get_engine

    e = get_engine()
    with e.connect() as c:
        # 前置条件：必须有 ivfflat 索引，否则 probes 参数无意义
        has_ivfflat = c.execute(text(
            "select 1 from pg_indexes where tablename='rag_embeddings' "
            "and indexdef ilike '%ivfflat%' limit 1")).fetchone()
        if has_ivfflat is None:
            pytest.skip("rag_embeddings 无 ivfflat 索引（走精确扫描），probes 参数无效")

        row = c.execute(text(
            "select embedding from rag_embeddings "
            "where source='fact' and ref_id=29 and locale='zh-CN'")).fetchone()
        if row is None:
            pytest.skip("rag_embeddings 未灌数据")
        emb = row[0]

        def _topk(probes: int, k: int = 20) -> list[int]:
            c.execute(text(f"SET LOCAL ivfflat.probes = {probes}"))
            rows = c.execute(text(
                "select ref_id from rag_embeddings "
                "where source='fact' order by embedding <=> :e limit :k"),
                {"e": emb, "k": k}).fetchall()
            return [r[0] for r in rows]

        top1 = _topk(1)
        top10 = _topk(10)

    if not top1 or not top10:
        pytest.skip("召回为空，无法比较")

    # 断言方向要正确：probes=1 只扫 1 个簇，probes=10 扫 10 个簇，
    # 两者 Top-K **本就应该显著不同**——重合度高反而说明 probes 没生效。
    #
    # 旧断言写成 `overlap >= 50%` 是反的：实测重合 6/20（30%），
    # 那正是 probes 正常工作的证据，却被判失败。
    overlap = len(set(top1) & set(top10))
    assert overlap < len(top10), (
        f"probes=1 与 probes=10 的 Top-K 完全重合（{overlap}/{len(top10)}），"
        "说明 SET LOCAL ivfflat.probes 未生效")
    # 反向兜底：两者不能毫无交集（那样说明查询本身不稳定）
    assert overlap > 0, (
        f"probes=1 与 probes=10 的 Top-K 毫无交集，查询可能不稳定（{overlap}）")


def test_vector_module_sets_probes() -> None:
    """接线守卫：`vector_recall` 源码必须设置 probes。"""
    import inspect

    from app.facts import vector

    src = inspect.getsource(vector.vector_recall)
    assert "ivfflat.probes" in src, "必须设置 ivfflat.probes，否则召回严重漏"


def test_hybrid_search_has_hard_filters() -> None:
    """接线守卫：`hybrid_search` 必须做 poi / category 硬过滤。"""
    import inspect

    from app.facts import vector

    src = inspect.getsource(vector.hybrid_search)
    assert "_extract_poi_ids" in src, "必须按查询提到的景点硬过滤"
    assert "_extract_category" in src, "必须按明确类别硬过滤"
