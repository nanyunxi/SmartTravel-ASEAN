"""init schema

Revision ID: 0001_init_schema_20261205082005
Revises:
Create Date: 2026-12-05T08:20:05.992312+00:00

由 `Base.metadata` 在 postgresql 方言下离线编译生成，与 `app/models` 严格一致：
- 主键为 BIGSERIAL（原裸 SQL 写成 `BIGINT NOT NULL` 无序列，INSERT 会报非空约束）；
- 时间戳为 TIMESTAMPTZ（原为无时区 TIMESTAMP，与代码里的 aware datetime 比较会出错）；
- ARRAY 带元素类型（TEXT[] / BIGINT[]）；
- GIN / 部分索引按方言生成（原写法对 jsonb 建 btree、丢了 trgm 扩展与 WHERE 条件）；
- conversations 含 session_generation / session_state_version / active_state 等会话状态列。

原版本是离线裸 SQL、与模型存在漂移（交接文档 P0-1），本版本按建议重建。
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.models import Base

revision = "0001_init_schema_20261205082005"
down_revision = None
branch_labels = None
depends_on = None

#: 依赖 pg_trgm 扩展的索引。扩展不可用时跳过（2026-12-20 修复）。
#: 嵌入式 PG（pgserver 精简发行版）不含 pg_trgm，硬建扩展会让
#: `alembic upgrade head` 在**第一条迁移**就失败——新环境根本起不来。
#: 与 `scripts/dev_pg.py::TRGM_INDEXES` 保持同一口径。
TRGM_INDEXES = frozenset({"ix_poi_name_trgm"})


def _has_trgm() -> bool:
    """当前 PG 是否提供 pg_trgm 扩展（查 `pg_available_extensions`）。"""
    try:
        row = op.get_bind().execute(sa.text(
            "SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'"
        )).scalar()
        return bool(row)
    except Exception:
        return False


def upgrade() -> None:
    # pg_trgm 是 trgm GIN 索引的依赖。**只在扩展可用时才建**：
    # 不可用就跳过该索引（`LIKE '%x%'` 走顺序扫描，检索正确性不受影响，
    # 只是少了加速——这比整个迁移链跑不通好得多）。
    has_trgm = _has_trgm()
    if has_trgm:
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    dialect = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        op.execute(str(sa.schema.CreateTable(table).compile(dialect=dialect)))
    for table in Base.metadata.sorted_tables:
        for index in table.indexes:
            if not has_trgm and index.name in TRGM_INDEXES:
                continue
            op.execute(str(sa.schema.CreateIndex(index).compile(dialect=dialect)))


def downgrade() -> None:
    for table in reversed(Base.metadata.sorted_tables):
        op.execute(f'DROP TABLE IF EXISTS "{table.name}" CASCADE')
