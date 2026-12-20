"""事实词法检索（设计文档 §3 / §5.3 `search_facts`）。

无 embedding、无向量库：结构化事实走精确查询，长文本走 jieba 预分词词法检索。
SQL 层按 category / poi_id / status 过滤，关键词在 Python 侧做 jieba 分词 + 子串匹配，
`search_tokens` 字段命中优先（§6.2 为 jieba 预分词结果）。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from app.core import clock
from app.models import FactRecord

try:
    import jieba

    HAS_JIEBA = True
except ImportError:  # 无 jieba 时退化为子串匹配
    jieba = None  # type: ignore[assignment]
    HAS_JIEBA = False


def tokenize(text: str) -> list[str]:
    if not text:
        return []
    if HAS_JIEBA:
        return [t for t in jieba.lcut(text) if t.strip()]
    return [text]


def _text_blob(rec: FactRecord) -> str:
    parts = [rec.fact_key or "", rec.question or "", rec.answer_text or "", rec.source_quote or "", rec.search_tokens or ""]
    return " ".join(parts)


def search_facts(
    db: Session,
    *,
    category: str | None = None,
    keyword: str | None = None,
    poi_id: int | None = None,
    limit: int = 50,
) -> list[FactRecord]:
    q = db.query(FactRecord).filter(FactRecord.status == "active")
    if category:
        q = q.filter(FactRecord.category == category)
    if poi_id is not None:
        q = q.filter(FactRecord.poi_id == poi_id)
    rows = q.order_by(FactRecord.id).limit(limit * 4).all()

    if keyword:
        kw_tokens = tokenize(keyword)
        kw_lower = keyword.lower()
        hits: list[FactRecord] = []
        for r in rows:
            blob = _text_blob(r).lower()
            if kw_lower in blob or any(t.lower() in blob for t in kw_tokens):
                hits.append(r)
            if len(hits) >= limit:
                break
        return hits
    return rows[:limit]


#: 可信等级权重（A > B > C）：数值越大越可信，供 max / 排序直接使用。
_LEVEL_ORDER = {"A": 3, "B": 2, "C": 1}


def _level_of(rec: FactRecord) -> int:
    return _LEVEL_ORDER.get(str(getattr(rec, "verified_level", "C") or "C").upper(), 1)


def _fetched_of(rec: FactRecord) -> str:
    value = getattr(rec, "fetched_at", None)
    return value.isoformat() if value is not None else ""


#: token 参与匹配的最小长度。
#:
#: 为什么必须过滤：jieba 是中文分词器，对越南语/泰语/英语**整句**会拆成单字符
#: （实测 `Vé vào Tây Ngang bao nhiêu?` → `['V','é','v','à','o','T',...]`），
#: 这些单字符恰好出现在中文台账的 `fact_key`（如 `poi:xijie:ticket`）里，
#: 于是算出 0.47 分"命中"——**理由是垃圾，却会带着出处把错误答案给用户**，
#: 比检索不到更危险。单字符 token 不承载语义，一律不参与匹配。
MIN_TOKEN_LEN = 2


def _usable_tokens(tokens: list[str]) -> list[str]:
    """过滤掉不承载语义的短 token（单字符 / 纯标点 / 纯空白）。"""
    out: list[str] = []
    for t in tokens:
        tok = (t or "").strip()
        if len(tok) < MIN_TOKEN_LEN:
            continue
        if not any(ch.isalnum() for ch in tok):
            continue
        out.append(tok)
    return out


def _score_record(rec: FactRecord, keyword: str, kw_tokens: list[str]) -> float:
    """三态打分：精确/别名 1.0 > jieba token 0.4–0.9 > 模糊子串 0.2。

    注意：只有**足够长的 token** 才参与别名匹配（见 `MIN_TOKEN_LEN`），
    否则跨语言查询会靠单字符噪声"命中"，产出错误答案。
    """
    key = (rec.fact_key or "").lower()
    question = (rec.question or "").lower()
    kw = keyword.lower()
    primary = f"{key} {question}"
    if kw and (kw == key or kw == question or kw in primary):
        return 1.0
    # 别名命中：search_tokens 优先，命中 2 个以上 token 给 0.9，1 个给 0.6。
    # 分母也用过滤后的 token 数——否则一个有效 token 命中也只算 1/14，分数被稀释。
    usable = _usable_tokens(kw_tokens)
    tokens_blob = (rec.search_tokens or "").lower()
    matched = sum(1 for t in usable if t.lower() in f"{primary} {tokens_blob}")
    if matched:
        total = max(1, len(usable))
        return min(0.9, 0.4 + 0.5 * matched / total)
    # 仅模糊子串（answer_text / source_quote）→ 0.2，低于 0.4 阈值视为无命中。
    blob = _text_blob(rec).lower()
    if kw in blob:
        return 0.2
    return 0.0


def rank_facts(rows: list[FactRecord], keyword: str, *, min_score: float = 0.4) -> list[tuple[FactRecord, float]]:
    """问答台账检索：硬过滤 → 三态打分 → 冲突组去重 → Top3。

    硬过滤（打分前）：status == 'active'；valid_until 过期剔除；
    constraint_grade == 'blocked' 不作答案源。category 由调用方在 SQL 层过滤
    （问票价只查 ticket，开放时间只查 hours）。

    去重：同一 conflict_group 只留 verified_level 最高一条（A>B>C，同级取
    fetched_at 最新）；排序键 (verified_level, score, fetched_at)。
    """
    today: date = clock.today()
    kw_tokens = tokenize(keyword)
    scored: list[tuple[FactRecord, float]] = []
    for rec in rows:
        if rec.status != "active":
            continue
        if rec.valid_until is not None and rec.valid_until < today:
            continue
        if rec.constraint_grade == "blocked":
            continue
        score = _score_record(rec, keyword, kw_tokens)
        if score < min_score:
            continue
        scored.append((rec, score))

    # 冲突组去重：保留最高可信等级，同级取 fetched_at 最新。
    best_by_group: dict[str, tuple[FactRecord, float]] = {}
    no_group: list[tuple[FactRecord, float]] = []
    for rec, score in scored:
        group = rec.conflict_group
        if not group:
            no_group.append((rec, score))
            continue
        prev = best_by_group.get(group)
        if prev is None or (_level_of(rec), _fetched_of(rec)) > (_level_of(prev[0]), _fetched_of(prev[0])):
            best_by_group[group] = (rec, score)

    candidates = no_group + list(best_by_group.values())
    # 排序键 (verified_level 高, score 高, fetched_at 新)。
    candidates.sort(key=lambda item: (_level_of(item[0]), item[1], _fetched_of(item[0])), reverse=True)
    return candidates[:3]


def as_search_dicts(records: list[FactRecord]) -> list[dict[str, Any]]:
    return [
        {
            "id": r.id, "fact_key": r.fact_key, "category": r.category, "poi_id": r.poi_id,
            "question": r.question, "answer_value": r.answer_value, "answer_text": r.answer_text,
            "source_quote": r.source_quote, "locator": r.locator, "fetched_at": r.fetched_at.date().isoformat(),
            "constraint_grade": r.constraint_grade, "status": r.status,
        }
        for r in records
    ]
