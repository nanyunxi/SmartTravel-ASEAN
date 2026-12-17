"""问答轨任务 2/4/5：工具执行、天气降级、台账无命中单测。"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import qa_tools  # noqa: E402
from app.core import kv  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.integrations import weather  # noqa: E402
from app.models import FactRecord, FactSource, Poi  # noqa: E402


def _clear_qa_keys() -> None:
    kv.reset_local()
    client = kv._client()
    if client is not None:
        try:
            for prefix in ("qa:v1:*", "route:v1:*", "weather:v1:*"):
                keys = client.keys(prefix)
                if keys:
                    client.delete(*keys)
        except Exception:
            pass


@pytest.fixture(autouse=True)
def _reset_kv():
    _clear_qa_keys()
    yield
    _clear_qa_keys()


class _FakeQuery:
    """极简假查询：记录 filter 条件，all() 时按 `列名 == 值` 过滤（ilike 不过滤）。

    qa_tools 现在按 poi_id 取事实，测试必须真能按 poi_id 过滤，否则「张冠李戴」
    这种回归测不出来（假查询会把两个景点的事实混在一起返回）。
    """

    def __init__(self, rows):
        self._rows = rows
        self._conds: list[tuple[str, object]] = []

    def filter(self, *args, **kwargs):
        conds = {}
        for k, v in kwargs.items():
            col = getattr(v, "name", None) if hasattr(v, "name") else k
            conds[col] = v
        self._conds = [(k, v) for k, v in conds.items()]
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, n):
        return self

    def _matches(self, row) -> bool:
        for col, val in self._conds:
            if col == "name_zh":   # ilike，假实现不过滤
                continue
            if getattr(row, col, None) != val:
                return False
        return True

    def all(self):
        return [r for r in self._rows if self._matches(r)]

    def first(self):
        rows = self.all()
        return rows[0] if rows else None

    def count(self):
        return len(self.all())


class _FakeDB:
    def __init__(self, rows=None, pois=None):
        self.rows = rows or []
        self.pois = pois or []

    def query(self, model):
        if model is FactRecord:
            return _FakeQuery(self.rows)
        if model is Poi:
            return _FakeQuery(self.pois)
        if model is FactSource:
            return _FakeQuery([])
        return _FakeQuery([])

    def get(self, model, ident):
        return None


def _make_poi(**kwargs):
    values = dict(
        id=1, amap_id=None, name_zh="西街", name_vi=None, name_en=None,
        category="scenic", lat=25.0, lng=110.0, address_zh="阳朔县", city=None,
        district=None, rating=None, theme=None, level=None, scenic_id=None,
        open_windows=None, ticket=None, stay_minutes=60, walk_intensity=2,
        lang_service=False, status="active", review_due_at=None, created_at=None,
    )
    values.update(kwargs)
    return SimpleNamespace(**values)


def _make_record(**kwargs):
    values = dict(
        id=1, fact_key="poi:xishihours", category="hours", poi_id=None,
        question="西街开放时间", answer_text="全天开放", answer_value={},
        source_id=1, source_quote="西街为开放式街区，全天可游览。", locator="正文第1段",
        fetched_at=datetime.now(timezone.utc) - timedelta(days=1),
        valid_until=None, status="active", conflict_group=None,
        verified_level="A", constraint_grade="reference",
        search_tokens="西街 开放", translations={},
    )
    values.update(kwargs)
    return SimpleNamespace(**values)


def test_fact_tool_hit() -> None:
    db = _FakeDB(rows=[_make_record(poi_id=1)], pois=[_make_poi(id=1, name_zh="西街")])
    ans = qa_tools.execute("fact_hours", {"poi": "西街", "keyword": "西街几点开门"},
                           db=db, locale="zh-CN")
    assert ans is not None
    assert "全天开放" in ans.text
    assert ans.citations == ["西街为开放式街区，全天可游览。"]
    assert ans.answer_source == "fact_records"


def test_fact_tool_does_not_answer_wrong_poi() -> None:
    """回归：问「独秀峰几点开门」不得答成别的景点（张冠李戴，实测事故）。

    台账靠 poi_id 关联；只按关键词搜全库会拿目的地「桂林」命中全城营业时间，
    取第一条就答错了。现在必须先把用户说的景点解析成 poi_id。
    """
    duo = _make_record(
        id=61, fact_key="poi:9:hours", category="hours", poi_id=9,
        question="独秀峰-王城景区营业时间", answer_text="08:00 开放入馆，22:00 闭馆",
        search_tokens="独秀峰 开放 营业", source_quote="独秀峰-王城景区 08:00 开放入馆，22:00 闭馆。",
    )
    gudong = _make_record(
        id=37, fact_key="poi:21:hours", category="hours", poi_id=21,
        question="古东瀑布景区营业时间", answer_text="8:30-17:00",
        search_tokens="古东 瀑布 营业", source_quote="古东瀑布景区 8:30-17:00。",
    )
    pois = [
        _make_poi(id=9, name_zh="广西壮族自治区桂林市秀峰区独秀峰-王城景区"),
        _make_poi(id=21, name_zh="广西壮族自治区桂林市灵川县古东瀑布景区"),
    ]
    db = _FakeDB(rows=[duo, gudong], pois=pois)
    ans = qa_tools.execute(
        "fact_hours", {"poi": "桂林", "keyword": "独秀峰几点开门"}, db=db, locale="zh-CN")
    assert ans is not None, "能定位到独秀峰，应给出带出处的答案"
    assert "08:00" in ans.text, f"答成了别的景点: {ans.text}"
    assert "8:30-17:00" not in ans.text


def test_fact_tool_no_hit_returns_none() -> None:
    """定位不到点位时不做全库关键词兜底，直接说没有（绝不答错景点）。"""
    db = _FakeDB(rows=[], pois=[_make_poi()])
    ans = qa_tools.execute("fact_ticket", {"poi": "象鼻山", "keyword": "象鼻山门票多少钱"},
                           db=db, locale="zh-CN")
    assert ans is None


def test_fact_tool_no_source_quote_is_not_output() -> None:
    db = _FakeDB(rows=[_make_record(source_quote="", poi_id=1)], pois=[_make_poi(id=1)])
    ans = qa_tools.execute("fact_hours", {"poi": "西街", "keyword": "西街几点开门"},
                           db=db, locale="zh-CN")
    assert ans is None


def test_fact_tool_expired_not_output() -> None:
    db = _FakeDB(rows=[_make_record(valid_until=date(2000, 1, 1), poi_id=1)], pois=[_make_poi(id=1)])
    ans = qa_tools.execute("fact_hours", {"poi": "西街", "keyword": "西街几点开门"},
                           db=db, locale="zh-CN")
    assert ans is None


def test_fact_tool_blocked_not_output() -> None:
    db = _FakeDB(rows=[_make_record(constraint_grade="blocked", poi_id=1)], pois=[_make_poi(id=1)])
    ans = qa_tools.execute("fact_hours", {"poi": "西街", "keyword": "西街几点开门"},
                           db=db, locale="zh-CN")
    assert ans is None


def test_tool_exception_is_swallowed(monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setitem(qa_tools.TOOLS, "fact_hours", boom)
    ans = qa_tools.execute("fact_hours", {"poi": "西街"}, db=_FakeDB(), locale="zh-CN")
    assert ans is None


def test_unknown_tool_returns_none() -> None:
    assert qa_tools.execute("no_such_tool", {}, db=_FakeDB(), locale="zh-CN") is None


def test_weather_no_key_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "amap_key", "")
    assert weather.fetch_weather("桂林", "tomorrow") is None


def test_weather_tomorrow_uses_forecast(monkeypatch) -> None:
    """明天走高德 3 天预报（forecasts），不拿今天的实况冒充。"""
    monkeypatch.setattr(get_settings(), "amap_key", "dummy-key")
    import httpx

    class _Resp:
        def json(self):
            return {
                "status": "1",
                "forecasts": [{
                    "city": "桂林", "reporttime": "2026-12-12 10:00:00",
                    "casts": [{
                        "date": (weather.clock.today() + __import__("datetime").timedelta(days=1)).isoformat(),
                        "dayweather": "晴", "nightweather": "多云",
                        "daytemp": "22", "nighttemp": "12",
                    }],
                }],
            }

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get(self, url, params=None):
            assert params.get("extensions") == "all"
            return _Resp()

    monkeypatch.setattr(httpx, "Client", _Client)
    result = weather.fetch_weather("桂林", "tomorrow")
    assert result is not None
    assert "晴" in result.text and "22" in result.text
    assert "预报" in result.source
    assert result.date == (weather.clock.today() + __import__("datetime").timedelta(days=1)).isoformat()


def test_weather_tomorrow_no_forecast_returns_none(monkeypatch) -> None:
    """预报接口有数据但目标日期不在 3 天窗口内 → None，不编造。"""
    monkeypatch.setattr(get_settings(), "amap_key", "dummy-key")
    import httpx

    class _Resp:
        def json(self):
            return {"status": "1", "forecasts": [{"casts": []}]}

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get(self, url, params=None):
            return _Resp()

    monkeypatch.setattr(httpx, "Client", _Client)
    assert weather.fetch_weather("桂林", "tomorrow") is None


def test_weather_unknown_city_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "amap_key", "dummy-key")
    assert weather.fetch_weather("火星", "today") is None


def test_weather_http_failure_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "amap_key", "dummy-key")
    import httpx

    def boom(*args, **kwargs):
        raise httpx.TimeoutException("timeout")

    monkeypatch.setattr(httpx, "Client", boom)
    assert weather.fetch_weather("桂林", "today") is None


def test_poi_search_no_hit() -> None:
    ans = qa_tools.execute("poi_search", {"poi": "不存在的景点xyz"}, db=_FakeDB(), locale="zh-CN")
    assert ans is None


def test_recommend_no_db() -> None:
    assert qa_tools.execute("recommend_pois", {"city": "桂林"}, db=None, locale="zh-CN") is None
