"""删除已有行程（DELETE /itineraries/{id}）回归测试。

覆盖：
- 所有者（登录用户 / 本设备游客）可删；子表 itinerary_days / itinerary_locks 随行清理；
- 他人 / 他人设备游客 → AUTH_FORBIDDEN，行程保持不变；
- 不存在 → NOT_FOUND；
- 删除后分享链接立即失效（GET /share/{token} → NOT_FOUND）；
- 路由已注册。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.api.v1 import itinerary as itin_api, share  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.models import Itinerary, ItineraryDay, ItineraryLock  # noqa: E402

TOKEN = "tok-ABCDEFGHIJKLMNOP"


class _Query:
    def __init__(self, rows, session):
        self._rows = rows
        self._session = session

    def filter(self, *criteria):
        rows = self._rows
        for c in criteria:
            left = getattr(c, "left", None)
            right = getattr(c, "right", None)
            if left is not None and right is not None and hasattr(left, "key"):
                rows = [r for r in rows if getattr(r, left.key, None) == right.value]
        return _Query(rows, self._session)

    def delete(self, synchronize_session: bool = False):
        ids = {id(r) for r in self._rows}
        self._session.rows = [r for r in self._session.rows if id(r) not in ids]
        self._session.bulk_deleted += len(self._rows)
        return len(self._rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _Session:
    """最小 Session 桩：get / query().filter().delete() / delete(obj) / flush。"""

    def __init__(self, *rows):
        self.rows = list(rows)
        self.deleted: list = []
        self.bulk_deleted = 0
        self.flushed = 0

    def get(self, model, pk):
        return next((r for r in self.rows if type(r) is model and getattr(r, "id", None) == pk), None)

    def query(self, model):
        return _Query([r for r in self.rows if type(r) is model], self)

    def delete(self, obj):
        self.deleted.append(obj)
        self.rows = [r for r in self.rows if r is not obj]

    def flush(self):
        self.flushed += 1


def _itinerary(user_id: int | None = 7, guest_id: str | None = None,
               token: str | None = TOKEN, iid: int = 5) -> Itinerary:
    return Itinerary(
        id=iid, user_id=user_id, guest_id=guest_id, locale="zh-CN", title="桂林两天",
        request_json={}, plan_json={"days": []}, status="validated", solver_stats={},
        validator_report={}, facts_snapshot=[], share_token=token, version=1,
    )


def _day(iid: int = 5, did: int = 1) -> ItineraryDay:
    return ItineraryDay(id=did, itinerary_id=iid, day_index=1, date=None, stops=[])


def _lock(iid: int = 5) -> ItineraryLock:
    return ItineraryLock(itinerary_id=iid, poi_id=3, day_index=1, pinned_order=1)


def test_owner_deletes_itinerary_and_children() -> None:
    it = _itinerary()
    db = _Session(it, _day(), _lock(), _day(iid=99, did=2))
    out = itin_api.delete_itinerary(5, db, {"user_id": 7, "guest_id": None})
    assert out == {"deleted": True, "itinerary_id": 5}
    assert db.get(Itinerary, 5) is None
    assert it in db.deleted
    # 该行程的子表被清理；别的行程的子表不动
    assert not [r for r in db.rows if type(r) is ItineraryDay and r.itinerary_id == 5]
    assert not [r for r in db.rows if type(r) is ItineraryLock and r.itinerary_id == 5]
    assert [r for r in db.rows if type(r) is ItineraryDay and r.itinerary_id == 99]
    assert db.flushed >= 1


def test_other_user_cannot_delete() -> None:
    it = _itinerary()
    db = _Session(it, _day(), _lock())
    with pytest.raises(ApiError) as exc:
        itin_api.delete_itinerary(5, db, {"user_id": 8, "guest_id": None})
    assert exc.value.code == "AUTH_FORBIDDEN" and exc.value.status == 403
    assert db.get(Itinerary, 5) is not None
    assert db.deleted == []


def test_guest_can_delete_own_device_itinerary() -> None:
    it = _itinerary(user_id=None, guest_id="device-1")
    db = _Session(it, _day(), _lock())
    out = itin_api.delete_itinerary(5, db, {"user_id": None, "guest_id": "device-1"})
    assert out["deleted"] is True
    assert db.get(Itinerary, 5) is None


def test_other_guest_cannot_delete() -> None:
    it = _itinerary(user_id=None, guest_id="device-1")
    db = _Session(it)
    with pytest.raises(ApiError) as exc:
        itin_api.delete_itinerary(5, db, {"user_id": None, "guest_id": "device-2"})
    assert exc.value.code == "AUTH_FORBIDDEN"
    assert db.get(Itinerary, 5) is not None


def test_logged_in_user_cannot_delete_unclaimed_guest_itinerary() -> None:
    """未认领的匿名行程只有本设备游客可删（登录用户得先认领）。"""
    it = _itinerary(user_id=None, guest_id="device-1")
    db = _Session(it)
    with pytest.raises(ApiError) as exc:
        itin_api.delete_itinerary(5, db, {"user_id": 7, "guest_id": None})
    assert exc.value.code == "AUTH_FORBIDDEN"


def test_missing_returns_not_found() -> None:
    db = _Session()
    with pytest.raises(ApiError) as exc:
        itin_api.delete_itinerary(5, db, {"user_id": 7, "guest_id": None})
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404


def test_share_link_invalidated_after_delete() -> None:
    it = _itinerary()
    db = _Session(it, _day(), _lock())
    assert share.get_shared(TOKEN, db)["itinerary_id"] == 5
    itin_api.delete_itinerary(5, db, {"user_id": 7, "guest_id": None})
    with pytest.raises(ApiError) as exc:
        share.get_shared(TOKEN, db)
    assert exc.value.code == "NOT_FOUND"


def test_delete_route_registered() -> None:
    from app.main import app

    routes = {(m, r.path) for r in app.routes if hasattr(r, "methods") for m in r.methods}
    assert ("DELETE", "/api/v1/itineraries/{itinerary_id}") in routes


def test_http_delete_endpoint_happy_and_404() -> None:
    """走完整 HTTP 栈：200 删除成功；再删同一 id → 404 信封。"""
    from fastapi.testclient import TestClient

    from app.api.deps import get_owner
    from app.core.db import get_db
    from app.main import app as fastapi_app

    it = _itinerary()
    db = _Session(it, _day(), _lock())
    fastapi_app.dependency_overrides[get_db] = lambda: db
    fastapi_app.dependency_overrides[get_owner] = lambda: {
        "user_id": 7, "guest_id": None, "user": None,
    }
    try:
        client = TestClient(fastapi_app)
        r = client.delete("/api/v1/itineraries/5")
        assert r.status_code == 200
        assert r.json() == {"deleted": True, "itinerary_id": 5}
        assert db.get(Itinerary, 5) is None

        r2 = client.delete("/api/v1/itineraries/5")
        assert r2.status_code == 404
        assert r2.json()["error"]["code"] == "NOT_FOUND"
    finally:
        fastapi_app.dependency_overrides.pop(get_db, None)
        fastapi_app.dependency_overrides.pop(get_owner, None)
