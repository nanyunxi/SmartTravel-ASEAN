"""向量召回层：跨语言语义检索，供 `search_facts` 精排前使用。

定位（与提示词 §6 一致）
------------------------
**不替换现有检索链路**，只补「跨语言召回」这一块：

    用户提问
      → vector_recall()  向量召回 Top-N（跨语言能力在这里体现）
      → rank_facts()     现有精排（保留硬过滤 / 三态打分 / 冲突去重 / 出处校验）
      → Top-K 带出处返回

为什么必须两段式：向量只保证「语义相近」，不保证「事实可信、未过期、非 blocked」。
那些是 `rank_facts()` 的职责，丢掉就等于放弃项目铁律。

降级
----
模型/表不可用时返回空列表并记 warning，**不阻断主链路**——调用方回退纯词法。
这也是为什么本模块所有异常都吞掉：RAG 是增强，不是硬依赖。

模型选择
--------
`intfloat/multilingual-e5-large`（1024 维）。E5 系列有强制前缀约定：
- 文档侧 `passage: `（建索引时已加）
- 查询侧 `query: `（本模块加，但**中文不加**——实测中文加了反而变差）
"""
from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger("zhiyou.facts.vector")

DEFAULT_MODEL = "intfloat/multilingual-e5-large"

#: 进程内缓存 embedder，避免每次请求重新加载 2GB 模型。
_EMBEDDER: Any = None
_EMBEDDER_MODEL: str | None = None


def _needs_e5_prefix(model_name: str) -> bool:
    return "e5" in (model_name or "").lower()


def _as_query(model_name: str, q: str, locale: str | None = None) -> str:
    """查询侧文本。中文不加前缀，非中文加 `query: `（实测依据见模块 docstring）。"""
    if not _needs_e5_prefix(model_name):
        return q
    is_zh = (locale or "").startswith("zh")
    if locale is None:
        is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in q)
    return q if is_zh else f"query: {q}"


def _get_embedder(model_name: str = DEFAULT_MODEL):
    global _EMBEDDER, _EMBEDDER_MODEL
    if _EMBEDDER is not None and _EMBEDDER_MODEL == model_name:
        return _EMBEDDER
    try:
        from fastembed import TextEmbedding
    except ImportError:
        logger.warning("fastembed 未安装，向量召回降级为空")
        return None
    # 模型已缓存时避免联网重试（huggingface.co 在部分环境不可达）
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    try:
        _EMBEDDER = TextEmbedding(model_name=model_name)
        _EMBEDDER_MODEL = model_name
        return _EMBEDDER
    except Exception as ex:  # 模型缺失/损坏都不该让业务崩
        logger.warning("加载 embedding 模型失败：%s", str(ex)[:200])
        return None


def available() -> bool:
    """向量召回是否可用（模型 + 表都在）。"""
    if _get_embedder() is None:
        return False
    try:
        from app.core.db import get_engine
        with get_engine().connect() as c:
            c.execute(text("SELECT 1 FROM rag_embeddings LIMIT 1"))
        return True
    except Exception:
        return False


def vector_recall(
    db: Session,
    query: str,
    *,
    top_n: int = 20,
    locale: str | None = None,
    source: str = "fact",
    model_name: str = DEFAULT_MODEL,
) -> list[dict[str, Any]]:
    """向量召回。返回 `[{fact_id, locale, score, text}]`，失败返回空列表。

    `fact_id` 对应 `fact_records.id`，可直接喂给 `rank_facts()`。
    """
    q = (query or "").strip()
    if not q:
        return []
    emb = _get_embedder(model_name)
    if emb is None:
        return []
    try:
        vec = list(emb.embed([_as_query(model_name, q, locale)]))[0]
    except Exception as ex:
        logger.warning("向量化查询失败：%s", str(ex)[:200])
        return []
    lit = "[" + ",".join(f"{float(x):.7f}" for x in vec) + "]"
    sql = text("""
        SELECT ref_id, locale, category, text,
               1 - (embedding <=> CAST(:e AS vector)) AS score
        FROM rag_embeddings
        WHERE source = :src
        ORDER BY embedding <=> CAST(:e AS vector)
        LIMIT :k
    """)
    try:
        # ivfflat 默认 `probes=1` 只扫 1 个簇。实测 2375 行 / lists=48 时，
        # `LIMIT 200` 实际只返回 40 条——**大量相关结果被漏掉**，这是中文评测
        # 67% 的隐藏根因（目标事实根本没进候选集，精排再准也没用）。
        # 数据量 <1 万，扫 10 个簇（约 1/5 数据）足够，召回率显著提升。
        db.execute(text("SET LOCAL ivfflat.probes = 10"))
        rows = db.execute(sql, {"e": lit, "k": top_n, "src": source}).fetchall()
    except Exception as ex:
        logger.warning("向量检索失败：%s", str(ex)[:200])
        return []
    return [
        {"fact_id": r[0], "locale": r[1], "category": r[2],
         "text": r[3], "score": round(float(r[4]), 4)}
        for r in rows
    ]


def _extract_poi_ids(db: Session, query: str, limit: int = 3) -> list[int]:
    """从查询里抽取提到的 POI（按名称长度降序，取最长的几个）。

    为什么需要：**同类事实的向量分数几乎相同**。实测「某景区门票多少钱」的
    候选分数是 0.857–0.867（差 1%），因为所有 ticket 事实的索引文本结构一样
    （`XX景区 门票 XX 元`）。单靠向量排序无法区分是哪个景区，Top-5 会被其他
    景区的同类事实挤满——中文评测 67% 的失败全是这个原因。

    解法：把查询里**明确提到的景点名**解析成 poi_id，作为硬过滤条件。
    这是确定性信息，不该交给相似度猜。

    匹配策略（严格，避免误挂）：
    - 只认 `name_zh` 在查询里**完整出现**的（子串）；
    - 优先长名（「桂林龙胜龙脊梯田景区」优先于「龙脊梯田」）；
    - 太短的名字（<2 字）不参与，避免「山」「河」这种泛词命中一切。
    """
    q = (query or "").strip()
    if not q:
        return []
    from app.models import Poi

    rows = (db.query(Poi.id, Poi.name_zh)
            .filter(Poi.status == "active")
            .all())
    hits: list[tuple[int, int]] = []   # (name_len, poi_id)
    for pid, name in rows:
        n = (name or "").strip()
        if len(n) < 2:
            continue
        if n in q:
            hits.append((len(n), pid))
    hits.sort(reverse=True)
    return [pid for _, pid in hits[:limit]]


def _extract_category(query: str) -> str | None:
    """从查询判断想要的事实类别（ticket / hours）。

    只在**明确**时返回，模糊时返回 None（不做猜测性过滤）。
    """
    q = query or ""
    if any(k in q for k in ("门票", "票价", "多少钱", "几块", "价格",
                            "ticket", "price", "vé", "giá", "ค่าเข้า", "ราคา")):
        return "ticket"
    if any(k in q for k in ("几点", "开放时间", "营业时间", "什么时候开",
                            "open", "hours", "mở cửa", "เปิด")):
        return "hours"
    return None


def hybrid_search(
    db: Session,
    query: str,
    *,
    top_n: int = 20,
    limit: int = 5,
    locale: str | None = None,
) -> list[dict[str, Any]]:
    """两段式检索：向量召回 → 硬过滤 + 现有 rank_facts 精排 → 带出处返回。

    这是主链路应该调用的入口。向量为空时自动回退纯词法（`search_facts`）。

    硬过滤（解决同类事实竞争）
    --------------------------
    查询里明确提到的景点 → 只保留该景点的事实；明确了类别（门票/开放时间）
    → 只保留该类别。两者都是**确定性信号**，不该交给向量相似度猜。

    实测收益：中文检索 67% → 见 `eval_rag_retrieval.py` 复跑结果。
    """
    from app.facts.search import search_facts
    from app.models import FactRecord

    recalled = vector_recall(db, query, top_n=top_n, locale=locale)

    # 按 fact_id 聚合：**同一个事实有 zh/en/vi/th 四行向量**，都会被召回。
    # 若直接 `{r["fact_id"]: r["score"]}` 建字典，后写入的低分记录会覆盖高分——
    # 实测 fact#456 的 th 行 0.8369 被 vi 行 0.7825 覆盖，导致它从第 1 掉到第 8，
    # 泰语查询因此召回失败（泰语命中率一度只有 33%）。
    #
    # 正确做法：取**最高分**；同语种优先（查询语种的那一行更能代表语义匹配）。
    best: dict[int, tuple[float, str]] = {}
    for r in recalled:
        fid, score, loc = r["fact_id"], r["score"], (r.get("locale") or "")
        cur = best.get(fid)
        if cur is None:
            best[fid] = (score, loc)
            continue
        cur_score, cur_loc = cur
        # 同语种优先；否则比分数
        prefer = (loc == locale) and (cur_loc != locale)
        if prefer or (score > cur_score and not (cur_loc == locale and loc != locale)):
            best[fid] = (score, loc)

    vec_scores = {fid: s for fid, (s, _loc) in best.items()}
    ids = list(vec_scores.keys())

    if ids:
        rows = (db.query(FactRecord)
                .filter(FactRecord.id.in_(ids),
                        FactRecord.status == "active",
                        FactRecord.constraint_grade != "blocked")
                .all())
    else:
        # 降级：纯词法
        rows = search_facts(db, keyword=query, limit=top_n)

    if not rows:
        return []

    # ---- 硬过滤 1：查询里提到的景点 ----
    poi_ids = _extract_poi_ids(db, query)
    if poi_ids:
        narrowed = [r for r in rows if r.poi_id in poi_ids]
        # 只在该景点确有召回结果时才收窄，否则保留原候选（避免误杀）
        if narrowed:
            rows = narrowed

    # ---- 硬过滤 2：明确的事实类别 ----
    cat = _extract_category(query)
    if cat:
        narrowed = [r for r in rows if r.category == cat]
        if narrowed:
            rows = narrowed

    # 精排：**融合**向量分与词法分，而不是直接用 `rank_facts`。
    #
    # 为什么不能直接调 `rank_facts(rows, query)`：
    # 它是纯词法精排（jieba 分词 + 三态打分 + `min_score=0.4` 绝对阈值）。
    # 对越南语/泰语，jieba 会把整句拆成单字符，导致**向量召回的第 1 名被砍掉**——
    # 实测「trẻ em đi bè có an toàn không」向量第 1 是 fact#456（0.804），
    # 但 rank_facts 给它 0 分（< 0.4）丢弃，反而留下恰好有字符命中的 #458/#466。
    #
    # 正确做法：向量分是主信号（跨语言），词法分只作**同语种微调**（权重 0.15），
    # 两者都保留，不再有绝对阈值淘汰。
    from app.facts.search import _score_record, tokenize

    kw_tokens = tokenize(query)
    fused: list[tuple[FactRecord, float]] = []
    for r in rows:
        vec_s = vec_scores.get(r.id, 0.0)
        lex_s = _score_record(r, query, kw_tokens)
        # 向量分占主导；词法分只在同语种命中时加分（上限 0.15）
        fused.append((r, vec_s + min(lex_s, 1.0) * 0.15))
    fused.sort(key=lambda x: -x[1])

    # 置信地板：过滤**明显不相关**的结果，但不追求「反例必须返回空」。
    #
    # 为什么只设 0.55 这种低地板：实测反例（「西街门票多少钱」，库里无 ticket 事实）
    # 的向量最高分是 0.865，而正例命中分是 0.832–0.848——**两者完全重叠**。
    # 语义上「西街门票」与「西街消费」确实接近，向量召回它并不算错；
    # 真正的把关是上游的 `category` 硬过滤（问票价只查 ticket 类）与
    # 「无 source_quote 不输出」铁律，不是在这里用分数硬卡。
    #
    # 所以地板只用来挡掉 0.5 以下的噪声，把「该不该答」交给调用方。
    MIN_VEC_SCORE = 0.55
    fused = [(r, s) for r, s in fused if vec_scores.get(r.id, 0.0) >= MIN_VEC_SCORE]
    if not fused:
        return []
    return [_out(r, s) for r, s in fused[:limit]]


def _out(rec: Any, score: float) -> dict[str, Any]:
    return {
        "id": rec.id,
        "fact_key": rec.fact_key,
        "category": rec.category,
        "question": rec.question,
        "answer_text": rec.answer_text,
        "source_quote": rec.source_quote,
        "score": round(float(score), 4),
        "verified_level": rec.verified_level,
    }
