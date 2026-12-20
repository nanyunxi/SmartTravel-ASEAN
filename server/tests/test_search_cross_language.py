"""跨语言检索假阳性回归（2026-12-18 修复）。

缺陷：jieba 是中文分词器，对越南语/泰语/英语整句会拆成单字符
（实测 `Vé vào Tây Ngang bao nhiêu?` → `['V','é','v','à','o','T',...]`），
这些单字符恰好出现在中文台账的 `fact_key`（`poi:xijie:ticket`）里，
于是算出 0.47 分"命中"——**理由是垃圾，却带着出处把错误答案给用户**。

修复：单字符 / 纯标点 token 不参与匹配（`MIN_TOKEN_LEN = 2`）。
"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.facts.search import MIN_TOKEN_LEN, _score_record, _usable_tokens, tokenize  # noqa: E402


def _rec(**kw):
    base = dict(
        fact_key="poi:xijie:ticket", category="ticket", poi_id=1,
        question="西街要门票吗",
        answer_text="西街与兴坪古镇街区免费（门票 0）",
        source_quote="全年全日营业，票价显示为 0，街区免费",
        search_tokens="西街 门票 票价 免费",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_usable_tokens_drops_single_chars() -> None:
    """单字符与纯标点被过滤，正常词保留。"""
    assert _usable_tokens(["V", "é", "o", "T", "?", "西街", "门票"]) == ["西街", "门票"]


def test_usable_tokens_keeps_two_char_english() -> None:
    """长度 ≥2 的英文词保留（ticket / West 是有效语义）。"""
    assert _usable_tokens(["ticket", "West", "Street"]) == ["ticket", "West", "Street"]


def test_vietnamese_query_no_longer_false_positive() -> None:
    """越南语查询不应再靠单字符噪声"命中"中文台账（原 0.47 分假阳性）。"""
    q = "Vé vào Tây Ngang bao nhiêu?"
    score = _score_record(_rec(), q, tokenize(q))
    assert score < 0.4, f"越南语查询不应命中，实际得分 {score}"


def test_thai_query_still_no_hit() -> None:
    """泰语无中文锚点，得分应为 0（保持原状，不被噪声抬高）。"""
    q = "ค่าเข้า West Street เท่าไหร่"
    score = _score_record(_rec(), q, tokenize(q))
    assert score < 0.4


def test_chinese_queries_still_hit() -> None:
    """中文查询不受影响（不能为了修假阳性把真命中一起打掉）。"""
    for q in ("西街门票多少钱", "西街要钱吗", "西街收费吗"):
        score = _score_record(_rec(), q, tokenize(q))
        assert score >= 0.4, f"{q} 应命中，实际 {score}"


def test_english_ticket_still_hits_via_fact_key() -> None:
    """英文含 ticket 时仍可通过 fact_key 命中（这是合理匹配）。"""
    q = "How much is the ticket to West Street?"
    score = _score_record(_rec(), q, tokenize(q))
    assert score >= 0.4, f"英文 ticket 应命中，实际 {score}"


def test_min_token_len_constant() -> None:
    assert MIN_TOKEN_LEN == 2
