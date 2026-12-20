"""pois 加数据标注字段（室内外 / 停留区间 / 闭馆日 / 定位可信度 / 景区拆分）

Revision ID: 0006_poi_annotation
Revises: 0005_pois_scenic_id
Create Date: 2026-12-18 23:55:00.000000+08:00

为什么需要（**这是防部署崩溃的关键迁移**）
------------------------------------------
`app/models/__init__.py` 的 `Poi` 已新增 19 个标注字段（`indoor` / `stay_min` /
`closed_days` / `locate_status` / `split_role` …），但当时是**直接改库**加的列，
没有迁移脚本。后果：任何新环境执行 `alembic upgrade head` 后，SQLAlchemy 按模型
查询会因"列不存在"整体报错——不是某个功能坏，是整个 POI 读取链路崩。

本迁移把这些字段补齐，使"空库 → upgrade head → 应用可用"这条路径成立。

字段来源：《POI 数据标注交付包 2026-12-18》规范 v1.1 §10 字段映射。

设计要点
--------
- **`indoor` 必须有默认值**：模型声明 `nullable=False, default='unknown'`，
  已有数据行若留 NULL 会与模型不符，故 `DEFAULT 'unknown' NOT NULL`。
- 其余字段全部可空（`NULL` = 未标注），不猜、不给假默认值。
- **索引只加模型里声明的两个**（`split_from` / `locate_status`）：
  它们是查询热点（按拆分源聚合、按定位可信度筛选）。
- 幂等：`ADD COLUMN IF NOT EXISTS` + `CREATE INDEX IF NOT EXISTS`，可重复执行。
"""
from __future__ import annotations

from alembic import op

revision = "0006_poi_annotation"
down_revision = "0005_pois_scenic_id"
branch_labels = None
depends_on = None

#: 可空的标注字段 → 列类型（与模型逐字对应，改动模型时同步这里）
_NULLABLE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("tags", "TEXT"),
    ("stay_min", "INTEGER"),
    ("stay_max", "INTEGER"),
    ("closed_days", "VARCHAR(24)"),
    ("closed_days_note", "TEXT"),
    ("category_annotated", "VARCHAR(16)"),
    ("coord_source", "VARCHAR(32)"),
    ("locate_status", "VARCHAR(16)"),
    ("locate_note", "TEXT"),
    ("split_from", "VARCHAR(64)"),
    ("split_from_ledger_id", "VARCHAR(64)"),
    ("split_role", "VARCHAR(8)"),
    ("split_note", "TEXT"),
    ("source_url", "TEXT"),
    ("source_type", "VARCHAR(16)"),
    ("confidence", "VARCHAR(8)"),
    ("annotator", "VARCHAR(32)"),
    ("annotated_at", "DATE"),
    ("qa_status", "VARCHAR(16)"),
    ("qa_note", "TEXT"),
)


def upgrade() -> None:
    # 1) indoor：模型要求 NOT NULL，已有行必须有值 → 带默认值加列
    op.execute(
        "ALTER TABLE pois ADD COLUMN IF NOT EXISTS indoor VARCHAR(8) "
        "NOT NULL DEFAULT 'unknown'"
    )
    # 2) 其余标注字段：可空（NULL = 未标注，不猜）
    for name, coltype in _NULLABLE_COLUMNS:
        op.execute(f"ALTER TABLE pois ADD COLUMN IF NOT EXISTS {name} {coltype}")
    # 3) 索引：与模型 __table_args__ 一致（查询热点）
    op.execute("CREATE INDEX IF NOT EXISTS ix_poi_split_from ON pois (split_from)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_poi_locate_status ON pois (locate_status)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_poi_locate_status")
    op.execute("DROP INDEX IF EXISTS ix_poi_split_from")
    for name, _ in _NULLABLE_COLUMNS:
        op.execute(f"ALTER TABLE pois DROP COLUMN IF EXISTS {name}")
    op.execute("ALTER TABLE pois DROP COLUMN IF EXISTS indoor")
