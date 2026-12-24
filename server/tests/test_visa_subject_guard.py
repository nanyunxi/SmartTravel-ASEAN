"""Task 7（P0-3）签证主体答反：复现用例 + 主体核对守卫单测。"""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

Q = "现在泰国游客免签吗？"


def test_parse_visa_subject_thai_visitor_to_china() -> None:
    from app.validator.visa_subject_guard import parse_visa_subject

    assert parse_visa_subject(Q) == ("泰国", "中国")
    assert parse_visa_subject("中国公民去泰国免签吗？") == ("中国", "泰国")


def test_reversed_answer_detected() -> None:
    from app.validator.visa_subject_guard import answer_subject_reversed

    assert answer_subject_reversed(Q, "泰国目前对中国公民实行免签政策，可以停留30天。") is True
    assert answer_subject_reversed(Q, "中国公民入境泰国免签。") is True
    # 正确主体方向不应被误判
    assert answer_subject_reversed(Q, "泰国公民入境中国需要办理签证，具体以使领馆公告为准。") is False


def test_normalize_visa_query_makes_subject_explicit() -> None:
    from app.validator.visa_subject_guard import normalize_visa_query

    nq = normalize_visa_query(Q, "zh-CN")
    assert "泰国公民" in nq and "入境中国" in nq
    assert "中国公民" not in nq


def test_entry_guide_degrades_on_reversed_snippet(monkeypatch) -> None:
    from app.agent import entry_guide

    monkeypatch.setattr(entry_guide.web_search_mod, "search", lambda query, max_results=3: [
        {"title": "泰国免签政策", "snippet": "泰国目前对中国公民实行免签政策，停留30天。",
         "url": "https://example.com/a"},
    ])
    seen = {}

    def fake_search(query, max_results=3):
        seen["q"] = query
        return [{"title": "泰国免签政策", "snippet": "泰国目前对中国公民实行免签政策，停留30天。",
                 "url": "https://example.com/a"}]

    monkeypatch.setattr(entry_guide.web_search_mod, "search", fake_search)
    ans = entry_guide.guide("visa", locale="zh-CN", question=Q)
    assert ans is not None
    assert "official" not in ans.text.lower()
    assert "官方公告为准" in ans.text
    assert "对中国公民实行免签" not in ans.text
    assert "泰国公民" in (seen.get("q") or "")


def test_qa_tools_web_search_degrades_reversed(monkeypatch) -> None:
    from app.agent import qa_tools

    monkeypatch.setattr(qa_tools.search_mod_web, "search", lambda q, max_results=3: [
        {"title": "泰国免签", "snippet": "泰国目前对中国公民实行免签政策", "url": "https://e.com"}])
    ans = qa_tools._web_search(None, {"query": Q}, "zh-CN")
    assert ans is not None
    assert "官方公告为准" in ans.text
    assert "对中国公民实行免签" not in ans.text


def test_chat_qa_regenerates_once_then_accepts(monkeypatch) -> None:
    from app.agent import chat_qa

    monkeypatch.setattr(chat_qa, "_weather_line", lambda ctx: None)
    calls = {"n": 0}

    async def fake_complete(messages, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return "泰国目前对中国公民实行免签政策，停留30天。", None
        return "泰国公民入境中国需要办理签证，具体要求请查询中国驻泰国使领馆公告。", None

    res = asyncio.run(chat_qa.answer_travel_question(Q, locale="zh-CN", llm_complete=fake_complete))
    assert res is not None
    assert calls["n"] == 2, "主体答反应触发一次重生成"
    assert "泰国公民入境中国" in res[0]
    assert "对中国公民实行免签" not in res[0]


def test_chat_qa_degrades_when_still_reversed(monkeypatch) -> None:
    from app.agent import chat_qa, entry_guide

    monkeypatch.setattr(chat_qa, "_weather_line", lambda ctx: None)
    monkeypatch.setattr(entry_guide, "guide", lambda *a, **k: None)
    calls = {"n": 0}

    async def always_bad(messages, **kw):
        calls["n"] += 1
        return "泰国目前对中国公民实行免签政策。", None

    res = asyncio.run(chat_qa.answer_travel_question(Q, locale="zh-CN", llm_complete=always_bad))
    assert res is not None
    assert calls["n"] == 2
    assert "官方公告为准" in res[0]
    assert "泰国目前对中国公民" not in res[0]
