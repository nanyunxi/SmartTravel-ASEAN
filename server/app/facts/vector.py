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

import hashlib
import logging
import os
import re
import time
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import clock

logger = logging.getLogger("zhiyou.facts.vector")

DEFAULT_MODEL = "intfloat/multilingual-e5-large"

#: 时效敏感类别：只有这些类别的 `fetched_at` 会按 `max_age_months` 截断。
#: taboo（禁忌/安全提示）多为长期有效政策，不因时间窗口被剔除。
TIME_SENSITIVE_CATEGORIES = frozenset({"ticket", "hours", "transfer"})


# ------------------------------------------------------------------ 缓存 / 计时（Task 2）
def _cache_flag(name: str) -> bool:
    try:
        from app.core.config import get_settings

        return bool(getattr(get_settings(), name, False))
    except Exception:
        return False


def _norm_query(query: str) -> str:
    return re.sub(r"\s+", " ", (query or "").strip())


def _embed_cache_key(model_name: str, query: str, locale: str | None) -> str:
    """embedding 缓存键：hash(归一化 query + locale + 模型名)。"""
    model = hashlib.sha1((model_name or "").encode("utf-8")).hexdigest()[:10]
    h = hashlib.sha256(_norm_query(query).encode("utf-8")).hexdigest()
    return f"rag:emb:v1:{model}:{(locale or '-')}:{h}"


def _result_cache_key(
    query: str, *, locale: str | None, country: str | None,
    max_age_months: int | None, as_of: date | None, valid_only: bool,
    top_n: int, limit: int,
) -> str:
    """检索结果缓存键：query + locale + 全部过滤参数 + top_n + limit。

    `as_of` 为 None 时用今天（project clock），**跨日即换键**；TTL 也截到当天结束。
    """
    ref = (as_of or clock.today()).isoformat()
    payload = "|".join([
        _norm_query(query), str(locale or "-"), str(country or "-"),
        str(max_age_months if max_age_months is not None else "-"),
        ref, "1" if valid_only else "0", str(top_n), str(limit),
    ])
    return "rag:hits:v1:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _kv_get(key: str) -> Any:
    try:
        from app.core import kv

        return kv.get(key)
    except Exception:
        return None


def _kv_set(key: str, value: Any, ttl_s: int) -> None:
    if ttl_s <= 0:
        return
    try:
        from app.core import kv

        kv.set_ex(key, value, ttl_s)
    except Exception:
        pass


def _add_ms(timing_out: dict[str, float] | None, key: str, ms: float) -> None:
    if timing_out is not None:
        timing_out[key] = round(float(timing_out.get(key, 0.0)) + float(ms), 3)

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
    timing_out: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """向量召回。返回 `[{fact_id, locale, score, text}]`，失败返回空列表。

    `fact_id` 对应 `fact_records.id`，可直接喂给 `rank_facts()`。

    Task 2：`timing_out["embed_ms"]` 记录向量化耗时（含缓存命中≈0）；embedding 结果
    按 `hash(归一化 query + locale + 模型名)` 缓存（Redis 优先，回退进程内 `kv`）。
    """
    q = (query or "").strip()
    if not q:
        return []
    emb = _get_embedder(model_name)
    if emb is None:
        return []
    t_embed = time.perf_counter()
    use_cache = _cache_flag("rag_embed_cache_enabled")
    cache_key = _embed_cache_key(model_name, q, locale) if use_cache else ""
    vec: Any = None
    if use_cache:
        cached = _kv_get(cache_key)
        if isinstance(cached, list) and cached:
            vec = cached
    if vec is None:
        try:
            vec = list(emb.embed([_as_query(model_name, q, locale)]))[0]
        except Exception as ex:
            logger.warning("向量化查询失败：%s", str(ex)[:200])
            return []
        if use_cache:
            try:
                from app.core.config import get_settings

                ttl = int(getattr(get_settings(), "rag_embed_cache_ttl_s", 3600))
            except Exception:
                ttl = 3600
            _kv_set(cache_key, [float(x) for x in vec], ttl)
    _add_ms(timing_out, "embed_ms", (time.perf_counter() - t_embed) * 1000.0)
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


def _months_before(d: date, months: int) -> date:
    """返回 `d` 往前推 `months` 个月（超出月份边界时回落到月末）。"""
    y, m = d.year, d.month - months
    while m <= 0:
        m += 12
        y -= 1
    # 目标月份的天数：取 min，避免 1/31 → 10/1 这类越界
    dim = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28,
           31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return date(y, m, min(d.day, dim))


def _apply_time_filters(
    rows: list[Any],
    *,
    valid_only: bool = False,
    max_age_months: int | None = None,
    as_of: date | None = None,
) -> list[Any]:
    """对一批 `FactRecord` 应用时效过滤（Task 1 新增）。

    纪律：
    - **默认参数不改变任何行为**（valid_only=False、max_age_months=None）→ 原样返回；
    - `valid_only=True`：剔除 `valid_until` 非空且 `< as_of` 的记录。
      **valid_until 优先于 fetched_at 时效判断**：valid_until 有值时它已表达该事实的
      有效期，不再用 fetched_at 的月龄去判；只有 valid_until 为空才看 fetched_at。
    - `max_age_months`：只对时效敏感类别（ticket/hours/transfer）按 `fetched_at` 截断，
      `fetched_at < as_of - months` 的剔除；其他类别一律保留。
    - 本函数是**单一收口**：`hybrid_search` 的向量取数路径与 `search_facts`
      词法回退路径都把结果过这里，两条取数路径不会被漏掉。
    """
    if not valid_only and max_age_months is None:
        return rows
    ref = as_of or clock.today()
    out: list[Any] = []
    for r in rows:
        if valid_only:
            vu = getattr(r, "valid_until", None)
            if vu is not None and vu < ref:
                continue
        if max_age_months is not None and getattr(r, "category", "") in TIME_SENSITIVE_CATEGORIES:
            fa = getattr(r, "fetched_at", None)
            if fa is not None and fa.date() < _months_before(ref, max_age_months):
                continue
        out.append(r)
    return out


def hybrid_search(
    db: Session,
    query: str,
    *,
    top_n: int = 20,
    limit: int = 5,
    locale: str | None = None,
    country: str | None = None,
    max_age_months: int | None = None,
    as_of: date | None = None,
    valid_only: bool = False,
    timing_out: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """两段式检索：向量召回 → 硬过滤 + 现有 rank_facts 精排 → 带出处返回。

    这是主链路应该调用的入口。向量为空时自动回退纯词法（`search_facts`）。

    硬过滤（解决同类事实竞争）
    --------------------------
    查询里明确提到的景点 → 只保留该景点的事实；明确了类别（门票/开放时间）
    → 只保留该类别。两者都是**确定性信号**，不该交给向量相似度猜。

    时效与国别过滤（2026-12-22 新增，默认关闭）
    ------------------------------------------
    - `valid_only=True`：剔除 `valid_until < as_of` 的过期记录（缺省 `clock.today()`）。
    - `max_age_months=N`：对时效敏感类别（ticket/hours/transfer）按 `fetched_at`
      截断到 `as_of - N` 个月；其他类别不受影响。
    - `as_of`：判效基准日，缺省项目时区当天。
    - `country`：**占位参数，尚未实现真实过滤**。当前 `FactRecord` 无国别字段，
      全库语料都是中国广西数据，chunk 里的 `country` 恒为 `"CN"`。
      - `country=None` 或 `country="CN"`：不做过滤（默认行为，与改前一致）；
      - 传其他国家代码（如 `"VN"`）：**不会过滤**，只记一条 warning（避免假装过滤了），
        多国数据落表后在此按 `FactRecord.country` 补过滤。

    默认参数（全部缺省）下行为与改前完全一致。
    """
    from app.facts.search import search_facts
    from app.models import FactRecord

    if country is not None and country.strip().upper() != "CN":
        logger.warning("hybrid_search_country_not_implemented",
                       extra={"extra_fields": {"country": country}})

    # ---- Task 2：高频检索结果缓存（默认关闭；key 含全部过滤参数 + top_n + limit + as_of） ----
    use_result_cache = _cache_flag("rag_result_cache_enabled")
    rkey = ""
    if use_result_cache:
        rkey = _result_cache_key(
            query, locale=locale, country=country, max_age_months=max_age_months,
            as_of=as_of, valid_only=valid_only, top_n=top_n, limit=limit)
        cached = _kv_get(rkey)
        if isinstance(cached, list):
            if timing_out is not None:
                timing_out.setdefault("embed_ms", 0.0)
                timing_out.setdefault("vector_ms", 0.0)
                timing_out.setdefault("lexical_ms", 0.0)
                timing_out.setdefault("rerank_ms", 0.0)
                timing_out["cache_hit"] = 1.0
            return cached

    t_recall = time.perf_counter()
    _embed_before = timing_out.get("embed_ms", 0.0) if timing_out is not None else 0.0
    recalled = vector_recall(db, query, top_n=top_n, locale=locale, timing_out=timing_out)
    if timing_out is not None:
        total_ms = (time.perf_counter() - t_recall) * 1000.0
        em = timing_out.get("embed_ms", 0.0) - _embed_before
        _add_ms(timing_out, "vector_ms", max(0.0, total_ms - em))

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

    # 时效过滤：向量取数路径与 search_facts 词法回退路径都在此处统一过一遍，
    # 两条取数路径都不会漏（Task 1 要求覆盖全部取数路径）。
    rows = _apply_time_filters(
        rows, valid_only=valid_only,
        max_age_months=max_age_months, as_of=as_of,
    )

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

    t_lex = time.perf_counter()
    kw_tokens = tokenize(query)
    fused: list[tuple[FactRecord, float]] = []
    for r in rows:
        vec_s = vec_scores.get(r.id, 0.0)
        lex_s = _score_record(r, query, kw_tokens)
        # 向量分占主导；词法分只在同语种命中时加分（上限 0.15）
        fused.append((r, vec_s + min(lex_s, 1.0) * 0.15))
    _add_ms(timing_out, "lexical_ms", (time.perf_counter() - t_lex) * 1000.0)

    t_rerank = time.perf_counter()
    fused.sort(key=lambda x: -x[1])

    # 置信地板：过滤**明显不相关**的结果，但不追求「反例必须返回空」。
    # 为什么只设 0.55 这种低地板：实测反例（「西街门票多少钱」，库里无 ticket 事实）
    # 的向量最高分是 0.865，而正例命中分是 0.832–0.848——**两者完全重叠**。
    # 语义上「西街门票」与「西街消费」确实接近，向量召回它并不算错；
    # 真正的把关是上游的 `category` 硬过滤（问票价只查 ticket 类）与
    # 「无 source_quote 不输出」铁律，不是在这里用分数硬卡。
    # 所以地板只用来挡掉 0.5 以下的噪声，把「该不该答」交给调用方。
    MIN_VEC_SCORE = 0.55
    fused = [(r, s) for r, s in fused if vec_scores.get(r.id, 0.0) >= MIN_VEC_SCORE]
    out_hits = [_out(r, s) for r, s in fused[:limit]]
    if timing_out is not None:
        _add_ms(timing_out, "rerank_ms", (time.perf_counter() - t_rerank) * 1000.0)
    if out_hits and use_result_cache and rkey:
        try:
            ttl = int(clock.seconds_to_next_day())
        except Exception:
            ttl = 3600
        _kv_set(rkey, out_hits, max(1, ttl))
    return out_hits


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
        # 溯源与生成所需元数据（rag-prompt-optimized.md 的 chunk 元数据来源）：
        # doc_title=source_title，updated_at=fetched_at，access_level 全 public。
        "source_title": getattr(rec, "source_title", None),
        "source_url": getattr(rec, "source_url", None),
        "locator": getattr(rec, "locator", None),
        "fetched_at": rec.fetched_at.isoformat() if getattr(rec, "fetched_at", None) else None,
        "valid_until": rec.valid_until.isoformat() if getattr(rec, "valid_until", None) else None,
        "poi_id": rec.poi_id,
        "poi_name_zh": getattr(rec, "poi_name_zh", None),
        "locale": getattr(rec, "locale", None),
    }
