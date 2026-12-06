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


def upgrade() -> None:
    # pg_trgm 是 trgm GIN 索引的依赖，先建扩展再建索引
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    dialect = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        op.execute(str(sa.schema.CreateTable(table).compile(dialect=dialect)))
    for table in Base.metadata.sorted_tables:
        for index in table.indexes:
            op.execute(str(sa.schema.CreateIndex(index).compile(dialect=dialect)))


def downgrade() -> None:
    for table in reversed(Base.metadata.sorted_tables):
        op.execute(f'DROP TABLE IF EXISTS "{table.name}" CASCADE')
