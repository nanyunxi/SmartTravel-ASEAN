"""12-24 Task 2：RAG 用户重问检测（只埋点、不改回答/SSE）。"""
from __future__ import annotations

import logging
import os
import time

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import rag_reask  # noqa: E402
from app.agent.rag_reask import (  # noqa: E402
    check_and_log_reask,
    detect_reask,
    is_similar_query,
    match_reask_phrase,
    normalize_query,
    record_rag_turn,
)


@pytest.fixture(autouse=True)
def _clean():
    rag_reask.clear_records()
    yield
    rag_reask.clear_records()


def test_reask_phrase_four_languages() -> None:
    assert match_reask_phrase("还是没懂") == "没懂"
    assert match_reask_phrase("你说得不对") == "不对"
    assert match_reask_phrase("That's not right") == "not right"
    assert match_reask_phrase("I still don't understand") == "don't understand"
    assert match_reask_phrase("Không hiểu") == "không hiểu"
    assert match_reask_phrase("sai rồi") == "sai rồi"
    assert match_reask_phrase("ไม่เข้าใจ") == "ไม่เข้าใจ"
    assert match_reask_phrase("ผิดแล้ว") == "ผิดแล้ว"
    # 正常问题不误报
    assert match_reask_phrase("遇龙河门票多少钱？") is None
    assert match_reask_phrase("How much is the ticket?") is None


def test_normalize_and_similar() -> None:
    assert normalize_query("遇龙河 门票？") == "遇龙河门票"
    assert is_similar_query("遇龙河门票多少钱？", "遇龙河门票多少钱")
    assert is_similar_query("遇龙河门票多少钱", "遇龙河门票多少钱啊")
    assert not is_similar_query("遇龙河门票多少钱", "银子岩几点开门")


def test_detect_reask_reasons() -> None:
    now = 1_700_000_000.0
    prev = {"ts": now - 10, "query": "遇龙河门票多少钱", "poi": ["遇龙河"],
            "rule_route": "fact_ticket", "route": "rag", "answer_source": "rag"}
    hit, reasons, elapsed = detect_reask(prev, "还是没懂", now=now, window_s=120)
    assert hit and any(r.startswith("phrase:") for r in reasons)
    assert elapsed == pytest.approx(10.0)

    # 同 POI + 同一事实类别（非相似、非重问词）
    hit2, reasons2, _ = detect_reask(prev, "遇龙河票价呢", now=now, window_s=120, db=None)
    assert hit2 and "same_poi_same_fact" in reasons2, reasons2
    assert "similar_query" not in reasons2, reasons2

    # 相似问法
    hit3, reasons3, _ = detect_reask(prev, "遇龙河门票多少钱？", now=now, window_s=120)
    assert hit3 and "similar_query" in reasons3

    # 超窗
    hit4, reasons4, _ = detect_reask(prev, "还是没懂", now=now + 200, window_s=120)
    assert hit4 is False and reasons4 == []

    # 无关问题不命中
    hit5, reasons5, _ = detect_reask(prev, "银子岩几点开门", now=now, window_s=120)
    assert hit5 is False, reasons5


def test_check_and_log_emits_event_and_pops(caplog) -> None:
    now = time.time()
    record_rag_turn(101, query="遇龙河门票多少钱", poi=["遇龙河"],
                    rule_route="fact_ticket", lang="zh-CN", latency_ms=850, ts=now - 5)
    with caplog.at_level(logging.INFO, logger="zhiyou.agent.rag_reask"):
        assert check_and_log_reask(101, "没懂", now=now, window_s=120) is True
    recs = [r for r in caplog.records if r.getMessage() == "rag_reask"]
    assert len(recs) == 1
    fields = recs[0].extra_fields  # type: ignore[attr-defined]
    assert fields["prev_route"] == "rag"
    assert fields["prev_answer_source"] == "rag"
    assert fields["prev_poi"] == ["遇龙河"]
    assert fields["lang"] == "zh-CN"
    assert fields["prev_latency_ms"] == 850
    # 读取后已清除：再次输入同句不会重复计入
    with caplog.at_level(logging.INFO, logger="zhiyou.agent.rag_reask"):
        assert check_and_log_reask(101, "没懂", now=now, window_s=120) is False
    assert len([r for r in caplog.records if r.getMessage() == "rag_reask"]) == 1


def test_check_silent_on_bad_state_and_other_conv() -> None:
    record_rag_turn(202, query="遇龙河门票多少钱", poi=["遇龙河"],
                    rule_route="fact_ticket", ts=time.time())
    # 别的会话不命中
    assert check_and_log_reask(999, "没懂") is False
    # 记录仍在 → 本会话命中
    assert check_and_log_reask(202, "没懂") is True
    # 无记录 / 空 conv_id 静默 False
    assert check_and_log_reask(None, "没懂") is False
    assert check_and_log_reask(202, "没懂") is False


def test_record_cleared_on_non_reask_turn() -> None:
    record_rag_turn(303, query="遇龙河门票多少钱", poi=["遇龙河"],
                    rule_route="fact_ticket", ts=time.time())
    assert check_and_log_reask(303, "银子岩几点开门") is False
    assert check_and_log_reask(303, "没懂") is False


def test_detect_reask_survives_bad_input() -> None:
    hit, reasons, elapsed = detect_reask({}, "没懂")
    assert (hit, reasons, elapsed) == (False, [], 0.0)
    hit2, _, _ = detect_reask({"ts": "not-a-date"}, "没懂")
    assert hit2 is False
