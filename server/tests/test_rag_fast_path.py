"""Task 5：RAG 单点事实快路径的路由与 fsm 接入测试（flag 默认关闭）。"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.rag_router import has_coreference, should_use_rag  # noqa: E402


class _Intent(SimpleNamespace):
    pass


def _fact_intent():
    return _Intent(intent="fact_query", confidence=0.9, payload={})


@pytest.fixture(autouse=True)
def _ratio_all(monkeypatch):
    """12-24 起 ratio 默认 0（未分流不启用）；旧用例语义 = 全量启用 → 夹具置 1.0。

    比例分流本身的语义（0 全关 / 1 全开 / 分布 / 稳定性）在 test_rag_rollout_ratio.py 覆盖。
    """
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "rag_fast_path_ratio", 1.0)


@pytest.fixture(autouse=True)
def _fake_known_poi(monkeypatch):
    """无 DB 单测：用已知景点名/城市名模拟库内目标（四语 + 中文短名）。"""
    from app.agent import rag_generation

    names = ("遇龙河", "银子岩", "黄姚古镇", "南宁", "北海", "桂林", "阳朔",
             "Yulong River", "Sông Ly Giang", "แม่น้ำหลีเจียง", "หาดเงิน")
    real = rag_generation.known_poi_mentioned

    def fake(db, q):
        qq = q or ""
        if any(n in qq for n in names):
            return True
        if db is not None:
            try:
                return bool(real(db, qq))
            except Exception:
                return False
        return False

    monkeypatch.setattr(rag_generation, "known_poi_mentioned", fake)
    yield


FACT_QUERIES = {
    "fact_hours": "遇龙河几点开门？",
    "fact_ticket": "遇龙河门票多少钱？",
    "fact_taboo": "遇龙河有什么注意事项？",
    "fact_transfer": "从南宁到北海怎么去？",
}


@pytest.mark.parametrize("tool,q", list(FACT_QUERIES.items()))
def test_four_fact_queries_route_to_rag(tool, q) -> None:
    assert should_use_rag(text=q, intent=_fact_intent(), flag=True) is True


def test_flag_off_never_uses_rag() -> None:
    assert should_use_rag(text=FACT_QUERIES["fact_ticket"], intent=_fact_intent(),
                          flag=False) is False


def test_weather_recommend_compound_pronoun_pending_go_react() -> None:
    # 天气
    assert should_use_rag(text="遇龙河天气怎么样？", intent=_fact_intent(), flag=True) is False
    # 推荐
    assert should_use_rag(text="推荐几个桂林景点", intent=_fact_intent(), flag=True) is False
    # 复合：一个问句里两类事实
    assert should_use_rag(text="遇龙河门票多少钱？几点开门？",
                          intent=_fact_intent(), flag=True) is False
    # 事实 + 推荐
    assert should_use_rag(text="遇龙河门票多少钱？顺便推荐一下附近的景点",
                          intent=_fact_intent(), flag=True) is False
    # 指代（无明确 POI 名）
    assert should_use_rag(text="它几点开门？", intent=_fact_intent(), flag=True) is False
    # pending_ask
    assert should_use_rag(text=FACT_QUERIES["fact_ticket"], intent=_fact_intent(),
                          pending_ask="同行人", flag=True) is False


def test_coreference_detection_examples() -> None:
    assert has_coreference("它几点开门？") is True
    assert has_coreference("这个景区门票多少") is True
    assert has_coreference("What time does it open?") is True
    assert has_coreference("遇龙河门票多少钱？") is False


def test_coreference_with_explicit_poi_name_allowed(monkeypatch) -> None:
    from app.facts import vector

    monkeypatch.setattr(vector, "_extract_poi_ids", lambda db, q: [3])
    assert should_use_rag(text="遇龙河这个景点几点开门？", intent=_fact_intent(),
                          db=object(), flag=True) is True


def test_non_fact_intent_goes_react() -> None:
    assert should_use_rag(text=FACT_QUERIES["fact_ticket"],
                          intent=_Intent(intent="recommend", payload={}), flag=True) is False


# ------------------------------------------------------------------ fsm 集成
class _Conv:
    def __init__(self, slots=None):
        self.id = 1
        self.user_id = None
        self.guest_id = "g"
        self.title = "x"
        self.ask_round = 0
        self.slots = slots or {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def _fsm():
    from app.agent.fsm import AgentFSM

    return AgentFSM(None, _Conv(), anon=False, user_id=1)


async def _collect(fsm, text, intent):
    return [ev async for ev in fsm._run_qa(text, intent)]


@pytest.mark.asyncio
async def test_fsm_fast_path_uses_rag_and_keeps_sse_contract(monkeypatch) -> None:
    from app.agent import rag_generation
    from app.agent.rag_generation import RagResult
    from app.agent.sse_adapter import SSE_EVENTS
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "rag_fast_path", True)

    called = {"react": 0}

    async def fake_run_qa(**kw):
        called["react"] += 1
        return None

    monkeypatch.setattr("app.agent.qa_graph.run_qa", fake_run_qa)

    async def fake_rag(db, q, **kw):
        return RagResult(
            answer="遇龙河竹筏需穿救生衣。", intent_type="可回答", confidence=0.9,
            citations=[{"chunk_id": "fact_457_zh-CN", "doc_title": "遇龙河景区购票须知",
                        "used_fact": "竹筏需穿救生衣"}],
            fresh_at="2026-12-18",
        )

    monkeypatch.setattr(rag_generation, "generate_rag_answer", fake_rag)
    fsm = _fsm()
    events = await _collect(fsm, FACT_QUERIES["fact_taboo"], _fact_intent())
    names = [e["event"] for e in events]
    assert set(names) <= SSE_EVENTS
    assert "explain_delta" in names and names[-1] == "done"
    # 12-24 Task 4：等待期复用既有 state 事件（首个事件），不新增事件名
    assert names[0] == "state" and events[0]["data"]["state"] == "RETRIEVE"
    body = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert "遇龙河竹筏需穿救生衣" in body
    assert "遇龙河景区购票须知" in body
    assert "2026-12-18" in body or "2026" in body
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["answer_source"] == "rag"
    assert called["react"] == 0, "命中快路径时不得再走 ReAct"


@pytest.mark.asyncio
async def test_fsm_fast_path_fallback_to_react(monkeypatch) -> None:
    from app.agent import rag_generation
    from app.agent.qa_graph import QaOutcome
    from app.agent.rag_generation import RagResult
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "rag_fast_path", True)

    async def fake_rag(db, q, **kw):
        return RagResult(answer="fallback", intent_type="信息不足", fallback=True)

    monkeypatch.setattr(rag_generation, "generate_rag_answer", fake_rag)
    called = {"react": 0}

    async def fake_run_qa(**kw):
        called["react"] += 1
        return QaOutcome(text="ReAct 的答案", citations=["出处原文"],
                         source="来源", answer_source="fact_records", plan=["fact_taboo"])

    monkeypatch.setattr("app.agent.qa_graph.run_qa", fake_run_qa)
    fsm = _fsm()
    events = await _collect(fsm, FACT_QUERIES["fact_taboo"], _fact_intent())
    body = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert "ReAct 的答案" in body
    assert "fallback" not in body
    assert called["react"] == 1


@pytest.mark.asyncio
async def test_fsm_flag_off_never_calls_rag(monkeypatch) -> None:
    from app.agent import rag_generation
    from app.agent.qa_graph import QaOutcome
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "rag_fast_path", False)

    async def boom(*a, **k):
        raise AssertionError("flag 关闭时不得调用 generate_rag_answer")

    monkeypatch.setattr(rag_generation, "generate_rag_answer", boom)

    async def fake_run_qa(**kw):
        return QaOutcome(text="ReAct 答案", citations=[], answer_source="fact_records")

    monkeypatch.setattr("app.agent.qa_graph.run_qa", fake_run_qa)
    fsm = _fsm()
    events = await _collect(fsm, FACT_QUERIES["fact_ticket"], _fact_intent())
    body = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert "ReAct 答案" in body


# ------------------------------------------------------------------ Task 4 路由加固
def test_bare_questions_rejected_four_languages() -> None:
    """裸问题（无明确目标）走 ReAct：中文/英文/越南语/泰语。"""
    for q in ("门票多少钱", "几点开门", "开放时间",
              "How much is the ticket?", "What time does it open?",
              "Vé vào bao nhiêu?", "Mở cửa lúc mấy giờ?",
              "ตั๋วราคาเท่าไหร่?", "เปิดกี่โมง?"):
        assert should_use_rag(text=q, intent=_fact_intent(), flag=True) is False, q


def test_explicit_poi_short_name_allowed_zh() -> None:
    assert should_use_rag(text="银子岩门票多少钱", intent=_fact_intent(), flag=True) is True


@pytest.mark.parametrize("q", [
    "How much is the ticket for Yulong River?",
    "Vé vào Sông Ly Giang bao nhiêu?",
    "ตั๋วเข้า แม่น้ำหลีเจียง ราคาเท่าไหร่?",
])
def test_explicit_target_names_four_locales(q, monkeypatch) -> None:
    """四语显式目标（英/越/泰用名称命中；rule_route 在此按模拟路由给事实工具）。"""
    from app.agent import qa_router

    monkeypatch.setattr(qa_router, "_rule_route", lambda text: "fact_ticket")
    assert should_use_rag(text=q, intent=_fact_intent(), flag=True) is True


def test_overlong_query_rejected() -> None:
    long_q = "银子岩门票多少钱？" + "补充说明" * 130  # >500 字符
    assert len(long_q) > 500
    assert should_use_rag(text=long_q, intent=_fact_intent(), flag=True) is False


def test_context_target_allows_bare_question() -> None:
    assert should_use_rag(text="门票多少钱", intent=_fact_intent(), flag=True,
                          context={"poi": "银子岩"}) is True
    assert should_use_rag(text="门票多少钱", intent=_fact_intent(), flag=True,
                          context={"poi_name": "银子岩"}) is True
    assert should_use_rag(text="门票多少钱", intent=_fact_intent(), flag=True,
                          context={"city": "桂林"}) is False


def test_coreference_multilingual_rejected_without_target() -> None:
    for q in ("它几点开门", "那几点开门", "What time does it open?",
              "Nó mở cửa lúc mấy giờ?", "มันเปิดกี่โมง?"):
        assert should_use_rag(text=q, intent=_fact_intent(), flag=True) is False, q


@pytest.fixture
def _db_poi(monkeypatch):
    """SQLite 内存 Poi 表：四语名 + 城市（真实 ORM 查询）。"""
    from sqlalchemy import Integer, create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from sqlalchemy.schema import DefaultClause

    from app.models import Poi

    for col in Poi.__table__.columns:
        kind = type(col.type).__name__
        if kind in ("JSONB", "ARRAY"):
            from sqlalchemy import JSON

            col.type = JSON()
        if col.primary_key and kind == "BigInteger":
            col.type = Integer()
        if col.server_default is not None:
            from sqlalchemy import text as _sa_text

            col.server_default = DefaultClause(
                _sa_text("(strftime('%Y-%m-%dT%H:%M:%f', 'now') || '+00:00')"))
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Poi.__table__.create(engine)
    S = sessionmaker(bind=engine, expire_on_commit=False)
    s = S()
    s.add(Poi(id=1, name_zh="广西壮族自治区桂林市荔浦市银子岩旅游度假区",
              name_en="Yinziyan Cave", name_vi="Hang Ngan Tu",
              name_th="ถ้ำหินเงิน", city="桂林市", category="scenic",
              lat=0.0, lng=0.0, status="active"))
    s.commit()
    yield s
    s.close()
    engine.dispose()


def test_known_poi_mentioned_real_sqlite_four_locales(_db_poi) -> None:
    from app.agent.rag_generation import known_poi_mentioned

    for q in ("银子岩门票多少钱", "Yinziyan Cave ticket", "Hang Ngan Tu vé",
              "ถ้ำหินเงิน ราคา"):
        assert known_poi_mentioned(_db_poi, q) is True, q
    assert known_poi_mentioned(_db_poi, "门票多少钱") is False
