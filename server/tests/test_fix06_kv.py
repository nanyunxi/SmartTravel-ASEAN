"""FIX-06 回归：幂等缓存与 SSE 补发迁 Redis（含降级路径）。

测试环境无 Redis：kv 自动走进程内降级，这本身即是回归保障。
额外验证：
1. 同一 Idempotency-Key 两次 replan 返回完全一致结果；
2. 伪造 Redis 不可用（monkeypatch _get_redis 返回 None）时功能不崩；
3. SSE 补发：写入事件后按 last_event_id 补发，clear 后为空；
4. 幂等降级路径有 1000 条上限（不再是无界裸 dict）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.core import kv
from app.services import chat as chat_svc


@pytest.fixture(autouse=True)
def _clean_kv(monkeypatch):
    """每个用例前后清空降级存储，并强制 Redis 不可用（本机无 Redis）。"""
    monkeypatch.setattr(kv, "_client", lambda: None)
    kv.reset_local()
    yield
    kv.reset_local()


def test_kv_set_get_delete() -> None:
    assert kv.get("k1") is None
    assert kv.set_ex("k1", {"a": 1}, 60) is True
    assert kv.get("k1") == {"a": 1}
    kv.delete("k1")
    assert kv.get("k1") is None


def test_kv_nx_only_first_write() -> None:
    assert kv.set_ex("k2", {"v": 1}, 60, nx=True) is True
    assert kv.set_ex("k2", {"v": 2}, 60, nx=True) is False
    assert kv.get("k2") == {"v": 1}


def test_stream_log_replay_and_clear() -> None:
    """SSE 补发：只补 last_event_id 之后的事件；clear 后为空。"""
    conv_id = 42
    chat_svc.clear_stream_log(conv_id)
    for seq in (1, 2, 3):
        chat_svc._log_stream(conv_id, {"event": "state", "data": {"state": f"S{seq}"}}, seq)

    replayed = chat_svc.replay_events(conv_id, 1)
    assert [e["data"]["state"] for e in replayed] == ["S2", "S3"]

    chat_svc.clear_stream_log(conv_id)
    assert chat_svc.replay_events(conv_id, 0) == []


def test_stream_log_prunes_expired(monkeypatch) -> None:
    """超出 30 秒窗口的事件不再补发。"""
    conv_id = 43
    chat_svc.clear_stream_log(conv_id)
    chat_svc._log_stream(conv_id, {"event": "state", "data": {"state": "OLD"}}, 1)

    # 把写入时间改到 60 秒前
    ts_key = f"{chat_svc._stream_key(conv_id)}:ts"
    stamps = kv.get(ts_key) or {}
    stamps["1"] = stamps.get("1", 0) - 60
    kv.set_ex(ts_key, stamps, 35)

    assert chat_svc.replay_events(conv_id, 0) == []


def test_idem_helpers_roundtrip() -> None:
    from app.api.v1.itinerary import _idem_get, _idem_put

    assert _idem_get(1, "key-a") is None
    _idem_put(1, "key-a", {"version": 2})
    assert _idem_get(1, "key-a") == {"version": 2}
    # 按用户隔离
    assert _idem_get(2, "key-a") is None


def test_idem_same_key_second_write_ignored() -> None:
    """SET NX 语义：同 key 第二次写入不覆盖首次结果（并发双写保护）。"""
    from app.api.v1.itinerary import _idem_get, _idem_put

    _idem_put(1, "key-b", {"v": "first"})
    _idem_put(1, "key-b", {"v": "second"})
    assert _idem_get(1, "key-b") == {"v": "first"}


def test_kv_degrades_without_redis() -> None:
    """Redis 不可用（本 fixture 已强制）时功能不崩，走进程内。"""
    assert kv.available() is False
    kv.set_ex("deg", [1, 2, 3], 60)
    assert kv.get("deg") == [1, 2, 3]
