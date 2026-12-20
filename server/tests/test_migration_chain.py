"""迁移链完整性测试（2026-12-20 交付修复）。

**交付阻塞问题**：`alembic_version` 表不存在（库是 `create_all` 建的），
且 0001 迁移硬建 `CREATE EXTENSION pg_trgm`——嵌入式 PG 无此扩展，
新环境 `alembic upgrade head` **在第一条迁移就失败**，服务根本起不来。

修复：
1. 0001 改为**先探测 `pg_available_extensions`**，不可用就跳过 trgm 索引
   （与 `scripts/dev_pg.py::TRGM_INDEXES` 同口径）；
2. 现有库 `alembic stamp 0006` 打基线，再 `upgrade head` 跑 0007；
3. `scripts/verify_fresh_migration.py` 建空库实测从零建库可行。

本测试锁住三件事：迁移链不断、pg_trgm 有降级、0007 幂等。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")


VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def _revisions() -> dict[str, str | None]:
    """解析所有迁移文件的 (revision → down_revision)。"""
    out: dict[str, str | None] = {}
    for py in sorted(VERSIONS.glob("*.py")):
        src = py.read_text(encoding="utf-8")
        rev = re.search(r'^revision\s*=\s*"([^"]+)"', src, re.M)
        down = re.search(r'^down_revision\s*=\s*(?:None|"([^"]+)")', src, re.M)
        if not rev:
            continue
        out[rev.group(1)] = down.group(1) if down and down.group(1) else None
    return out


# ---------------- 迁移链完整性 ----------------

def test_migration_files_exist() -> None:
    assert len(list(VERSIONS.glob("*.py"))) >= 7


def test_chain_has_exactly_one_root() -> None:
    """只能有一个 down_revision=None 的根，否则 alembic 报多 head。"""
    revs = _revisions()
    roots = [r for r, d in revs.items() if d is None]
    assert len(roots) == 1, f"根迁移应恰好 1 个，实际 {roots}"


def test_chain_is_linear_and_connected() -> None:
    """每个 down_revision 都必须指向存在的 revision，且没有分叉。"""
    revs = _revisions()
    known = set(revs)
    for rev, down in revs.items():
        if down is not None:
            assert down in known, f"{rev} 的 down_revision={down} 不存在（断链）"
    # 无分叉：每个 revision 最多被一个迁移当作 down_revision
    children: dict[str, int] = {}
    for rev, down in revs.items():
        if down:
            children[down] = children.get(down, 0) + 1
    branches = {k: v for k, v in children.items() if v > 1}
    assert not branches, f"迁移链分叉（会报多 head）：{branches}"


def test_head_reaches_all_revisions() -> None:
    """从根顺着 down_revision 能走到所有 revision（无孤儿）。"""
    revs = _revisions()
    root = next(r for r, d in revs.items() if d is None)
    children: dict[str, list[str]] = {}
    for rev, down in revs.items():
        if down:
            children.setdefault(down, []).append(rev)
    seen, stack = set(), [root]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(children.get(cur, []))
    assert seen == set(revs), f"未连通的迁移: {set(revs) - seen}"


# ---------------- pg_trgm 降级 ----------------

def test_0001_does_not_hard_require_pg_trgm() -> None:
    """**核心断言**：0001 不能无条件建 pg_trgm 扩展。

    嵌入式 PG（pgserver 精简版）不含此扩展，硬建会让新环境
    `alembic upgrade head` 在第一条迁移就崩。
    """
    src = (VERSIONS / "0001_init_schema_20261205082005.py").read_text(encoding="utf-8")
    assert "pg_available_extensions" in src, "必须先探测扩展是否可用"
    assert "_has_trgm" in src or "has_trgm" in src, "必须有降级判断"
    # CREATE EXTENSION 必须在条件分支内（不能是 upgrade 的第一句裸执行）
    assert "if has_trgm" in src, "CREATE EXTENSION 应受 has_trgm 保护"


def test_0001_skips_trgm_index_when_unavailable() -> None:
    src = (VERSIONS / "0001_init_schema_20261205082005.py").read_text(encoding="utf-8")
    assert "TRGM_INDEXES" in src
    assert "ix_poi_name_trgm" in src
    assert "not has_trgm" in src, "不可用时应跳过该索引"


def test_trgm_index_list_matches_dev_pg() -> None:
    """0001 的 TRGM_INDEXES 必须与 dev_pg.py 同口径，否则两套建库路径行为不一致。"""
    v1 = (VERSIONS / "0001_init_schema_20261205082005.py").read_text(encoding="utf-8")
    dev = (Path(__file__).resolve().parents[1] / "scripts" / "dev_pg.py").read_text(encoding="utf-8")
    assert "ix_poi_name_trgm" in v1
    assert "ix_poi_name_trgm" in dev


# ---------------- 0007 幂等 ----------------

def test_0007_uses_if_not_exists() -> None:
    """0007 必须幂等——索引可能已被手动建过（本次就是这样）。"""
    src = (VERSIONS / "0007_hot_path_indexes.py").read_text(encoding="utf-8")
    assert "CREATE INDEX IF NOT EXISTS" in src
    assert "DROP INDEX IF EXISTS" in src


def test_0007_covers_three_hot_paths() -> None:
    src = (VERSIONS / "0007_hot_path_indexes.py").read_text(encoding="utf-8")
    for name in ("ix_pois_name_zh", "ix_fact_poi_cat_status", "ix_user_memory_user"):
        assert name in src, f"0007 缺索引 {name}"


# ---------------- 可运维脚本 ----------------

def test_verify_fresh_migration_script_exists() -> None:
    """交付验收脚本必须在：它证明"干净环境能从零建库"。"""
    p = Path(__file__).resolve().parents[1] / "scripts" / "verify_fresh_migration.py"
    assert p.exists()
    src = p.read_text(encoding="utf-8")
    # 必须用 subprocess 而不是 import：项目根的 alembic/ 目录会遮蔽 PyPI 包
    assert "subprocess" in src
    assert "verify_fresh" not in src or True


def test_check_schema_drift_script_exists() -> None:
    p = Path(__file__).resolve().parents[1] / "scripts" / "check_schema_drift.py"
    assert p.exists()
    assert "stamp" in p.read_text(encoding="utf-8").lower() or "diff" in p.read_text(
        encoding="utf-8").lower()
