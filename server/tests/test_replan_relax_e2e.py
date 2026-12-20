"""端到端回归：满员天添加途径点 → NO_FIT；放宽后成功（用户实测问题）。

场景：relaxed 单日上限 5 + 步行上限 120，day1 已排 5 站 →
- 不带 relax_poi_cap 的 add_poi 第 6 站 → NO_FIT（如实拒绝）；
- 带 relax_poi_cap 的 add_poi → 按 intensive 口径（上限 8 / 步行 240）重排成功。

关键口径：候选窗口与校验器同源（load_candidates 的 reference 兜底），
所以时间窗不会因放宽而失守——第 6 站仍须在 entry cutoff 前完成。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1/0")  # 立即拒绝：kv/锁走进程内兜底

from datetime import datetime, timezone  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import (  # noqa: E402
    DefaultClause,
    String,
    create_engine,  # noqa: E402
    text,
)
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402
from sqlalchemy.types import JSON, DateTime  # noqa: E402

from app.models import Base, Itinerary, Poi  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402
from app.services import itinerary as svc  # noqa: E402


def _adapt_sqlite() -> list[tuple]:
    """real_backend 的同款 SQLite 适配（最小实现）：JSONB→JSON、时区时间戳→ISO 字符串。

    **必须还原**：这个函数直接改写 `Base.metadata` 上的列类型，而 metadata 是
    进程级全局对象。改完不还原，后续任何用同一个 metadata 连 PostgreSQL 的测试
    （如 `test_smoke`）都会带着 SQLite 专用类型生成 SQL——
    表现为 `column "last_login_at" is of type timestamp with time zone but
    expression is of type character varying`（实测：全量跑时 test_smoke 必挂，
    单独跑却通过，因为污染只在同进程内传递）。

    返回原始类型快照，供 fixture teardown 还原。
    """
    from sqlalchemy.types import TypeDecorator

    class AwareTimestamp(TypeDecorator):
        # impl 必须是 String：TypeDecorator 的 bind 链是
        # process_bind_param（datetime→ISO str）之后再过 impl 的 processor，
        # 用 DateTime 会让 SQLite 的 DATETIME processor 再收一次 str 而报错。
        impl = String
        cache_ok = True

        def process_bind_param(self, value, dialect):
            return None if value is None else value.isoformat()

        def process_result_value(self, value, dialect):
            from datetime import datetime as _dt

            if value is None:
                return None
            if isinstance(value, _dt):
                return value
            return _dt.fromisoformat(str(value))

    snapshot: list[tuple] = []
    for table in Base.metadata.tables.values():
        for col in table.columns:
            kind = type(col.type).__name__
            if kind in ("JSONB", "ARRAY"):
                snapshot.append((col, col.type, col.server_default))
                col.type = JSON()
            elif isinstance(col.type, DateTime):
                snapshot.append((col, col.type, col.server_default))
                col.type = AwareTimestamp()
                if col.server_default is not None:
                    col.server_default = DefaultClause(
                        text("(strftime('%Y-%m-%dT%H:%M:%f', 'now') || '+00:00')"))
    return snapshot


def _restore_types(snapshot: list[tuple]) -> None:
    """还原 `_adapt_sqlite` 改过的列类型与 server_default，避免污染同进程的其他测试。"""
    for col, original_type, original_default in snapshot:
        col.type = original_type
        col.server_default = original_default


@pytest.fixture()
def db():
    snapshot = _adapt_sqlite()
    try:
        engine = create_engine("sqlite://", poolclass=StaticPool,
                               connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        with factory() as session:
            yield session
    finally:
        _restore_types(snapshot)


def _poi(pid: int) -> Poi:
    # 相邻坐标（≈110m）+ 小景点口径（stay 30 / intensity 1 → 站内步行 10 分钟）：
    # 6 站在时间窗（entry 16:30）与 relaxed 步行上限内都可行，再加上求解器现在会
    # 预留午餐与每段 10 分钟交通缓冲，仍应放得下——唯一卡住的是「单日上限 5」，
    # 让测试精确命中 relax_poi_cap 的语义。
    #
    # **坐标必须真正相邻**（2026-12-19 修正）：原写法 `lat=22.810 + pid * 0.001`
    # 让 pid 越大离得越远——1→6 相距 6.5km、实测路网 29 分钟车程，
    # 6 站在时间窗内根本排不下，测试必然失败（与 relax 语义无关）。
    # 改成以原点为中心的小方阵，最大间距 ≈220m（约 2 分钟车程）。
    return Poi(id=pid, name_zh=f"南宁测试点{pid}", category="scenic",
               lat=22.810 + ((pid - 1) % 3) * 0.001,
               lng=108.360 + ((pid - 1) // 3) * 0.001,
               address_zh="x",
               stay_minutes=30, walk_intensity=1, lang_service=False, status="active",
               open_windows=None, ticket=None, amap_id=f"T{pid}",
               created_at=datetime.now(timezone.utc))


def _itinerary() -> Itinerary:
    slots = {
        "days": 2, "origin": {"name": "南宁市中心", "name_zh": "南宁市中心",
                              "lat": 22.817, "lng": 108.366, "poi_id": None},
        "party": {"adults": 1, "elders": 0, "children": 0},
        "destination": ["南宁市"], "max_cities": 1,
        "start_date": "2026-12-11", "start_time": "08:30",
        "rhythm": "relaxed", "interests": [], "meal_pref": [], "locale": "zh-CN",
    }
    plan = {
        "days": [
            # day1：5 站（relaxed 上限已满；站内步行 5×25=125 已超 relaxed 步行上限 120，
            # 求解器不加第 6 站）
            {"day_index": 1, "date": "2026-12-11", "start_time": "08:30", "end_time": "15:00",
             "stops": [{"poi_id": i, "arrive": "09:00", "leave": "10:00", "seq": i} for i in range(1, 6)]},
            # day2：既有 1 站（校验器会整份 plan 重算，需要一个带时刻的完整 stop）
            {"day_index": 2, "date": "2026-12-12", "start_time": "09:00", "end_time": "10:00",
             "stops": [{"poi_id": 2, "arrive": "09:00", "leave": "10:00", "seq": 1}]},
        ]
    }
    return Itinerary(id=1, user_id=1, guest_id=None, locale="zh-CN", title="测试行程",
                     request_json=slots, plan_json=plan, status="validated",
                     facts_snapshot=[], version=1)


@pytest.fixture()
def itinerary(db):  # noqa: F811
    for pid in range(1, 8):
        db.add(_poi(pid))
    it = _itinerary()
    db.add(it)
    db.commit()
    return it


@pytest.fixture(autouse=True)
def _no_pool(monkeypatch):
    """绕开进程池与 Redis 求解锁：Windows spawn 无法在 pytest 内重导入。"""
    monkeypatch.setattr(svc, "solve_payload", svc._solve_direct)


def _slots_of(it: Itinerary) -> SlotsIn:
    return SlotsIn(**it.request_json)


def test_full_day_add_poi_rejected_without_relax(db, itinerary) -> None:  # noqa: F811
    """day1 已满（上限 5 / 步行 120）→ 不放宽的 add_poi 如实报 NO_FIT。"""
    result = svc.replan_structural(db, itinerary, {"type": "add_poi", "poi_id": 6}, 1)
    assert result.get("error") == "NO_FIT", f"应拒绝：{result}"


def test_full_day_add_poi_succeeds_with_relax(db, itinerary) -> None:  # noqa: F811
    """放宽后：按 intensive 口径（上限 8 / 步行 240）重排成功，第 6 站真的排进去，
    且仍在时间窗内（stop leave ≤ 参考窗 entry 16:30）——不是无脑塞。"""
    result = svc.replan_structural(
        db, itinerary, {"type": "add_poi", "poi_id": 6, "relax_poi_cap": True}, 1)
    assert "plan" in result, f"应成功：{result.get('error')} {result.get('errors')}"
    day1 = result["plan"]["days"][0]
    stops = day1["stops"]
    assert any(s["poi_id"] == 6 for s in stops), "第 6 站必须真的排进去"
    assert len({s["poi_id"] for s in stops}) == len(stops), "不重复"
    from app.solver.params import to_min

    for s in stops:
        assert to_min(s["leave"]) <= to_min("16:30"), f"{s['name_zh']} 越界：{s['leave']}"
    # 校验通过（无 errors），只是放宽口径本身不该引入违规
    assert not result["report"]["errors"], result["report"]["errors"]
