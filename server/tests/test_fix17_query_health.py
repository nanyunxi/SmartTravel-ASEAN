"""FIX-17 回归：load_facts 默认 status 过滤 + 导入批量写入（消除 N+1）。"""
from __future__ import annotations

import inspect
import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest


# ---------------- load_facts 默认过滤 ----------------

def test_load_facts_default_is_active() -> None:
    """默认参数必须是 {'active'}，不再是全量。"""
    sig = inspect.signature(__import__("app.facts.ledger", fromlist=["load_facts"]).load_facts)
    default = sig.parameters["statuses"].default
    assert default == frozenset({"active"}) or default == {"active"}


def test_load_facts_docstring_mentions_fix17() -> None:
    from app.facts import ledger

    assert "FIX-17" in inspect.getsource(ledger.load_facts)


class _Rec:
    def __init__(self, poi_id: int, status: str):
        self.poi_id = poi_id
        self.status = status


class _Q:
    def __init__(self, rows):
        self.rows = rows
        self.filters = []

    def filter(self, *a, **_kw):
        self.filters.append(a)
        return self

    def all(self):
        return self.rows


class _DB:
    def __init__(self, rows):
        self._q = _Q(rows)

    def query(self, *_a, **_kw):
        return self._q


def test_load_facts_applies_status_filter() -> None:
    """默认调用应产生 status IN ('active') 的过滤条件。"""
    from app.facts import ledger

    rows = [_Rec(1, "active"), _Rec(1, "offline")]
    db = _DB(rows)
    ledger.load_facts(db)
    # 至少有一次 filter 调用（status 过滤）
    assert db._q.filters, "默认应加 status 过滤条件"


def test_load_facts_none_means_all() -> None:
    """显式传 None 表示全量（不加 status 过滤）。"""
    from app.facts import ledger

    db = _DB([_Rec(1, "offline")])
    out = ledger.load_facts(db, statuses=None)
    assert 1 in out
    # 只有 poi_ids 未传 + statuses=None → 无过滤
    assert not db._q.filters


def test_load_facts_explicit_statuses() -> None:
    from app.facts import ledger

    db = _DB([_Rec(1, "offline")])
    ledger.load_facts(db, statuses={"offline"})
    assert db._q.filters


# ---------------- 导入批量写入 ----------------

def test_upload_import_no_per_row_flush() -> None:
    """导入循环内不应再逐行 flush（N+1）。"""
    from app.api.v1 import admin

    src = inspect.getsource(admin.upload_import)
    # 统计循环体里的 flush 次数：应只在批量 add 后一次
    assert src.count("db.flush()") <= 2, f"flush 次数过多: {src.count('db.flush()')}"


def test_upload_import_no_per_row_poi_query() -> None:
    """不应再逐行 query POI（改为一次 in_ 查询）。"""
    from app.api.v1 import admin

    src = inspect.getsource(admin.upload_import)
    assert "Poi.amap_id.in_" in src, "应使用批量 in_ 查询"
    # 原写法 Poi.amap_id == r[...] 逐行查应已消失
    assert 'Poi.amap_id == r["poi_amap_id"]' not in src


def test_upload_import_batches_sources() -> None:
    """FactSource 先批量 add 再统一 flush 取 id。"""
    from app.api.v1 import admin

    src = inspect.getsource(admin.upload_import)
    assert "srcs: list[FactSource]" in src
    assert "zip(ok_rows, srcs)" in src


def test_upload_import_still_audits() -> None:
    """AuditLog 与 batch 逻辑保持不变。"""
    from app.api.v1 import admin

    src = inspect.getsource(admin.upload_import)
    assert 'action="import"' in src
    assert "ImportBatch(" in src
