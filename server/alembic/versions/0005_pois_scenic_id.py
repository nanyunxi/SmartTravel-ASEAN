"""pois 加 scenic_id（前端台账 id）——让「台账 → pois → facts」有稳定连接键

Revision ID: 0005_pois_scenic_id
Revises: 0004_pois_theme_level
Create Date: 2026-12-10 01:12:00.000000+08:00

为什么需要：
- `web/src/data/scenic/*.json` 的 688 条台账与 `pois` 表是同一批景区，但此前没有稳定
  连接键：地址精确匹配只有 66/681（命中率 ~10%），无法把 `scenic-details/*.json` 里的
  门票/营业时间可靠地挂到 poi_id 上。
- `scenic-details/<id>.json` 的**文件名**就是前端 `getScenicId()` 的产物
  （`city-districtSlug-hash8(name)`）；用同一算法从台账复算，684 个详情文件能命中
  台账 543/688（79%）。所以把该 id 作为 `pois.scenic_id` 存下来即可精确关联。

幂等：ADD COLUMN IF NOT EXISTS + 唯一索引（重复导入只更新）。
"""
from __future__ import annotations

from alembic import op

revision = "0005_pois_scenic_id"
down_revision = "0004_pois_theme_level"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE pois ADD COLUMN IF NOT EXISTS scenic_id VARCHAR(64)")
    # 一个前端台账条目对应一条 poi；为空的行（非 A 级景区来源）不参与唯一约束
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_poi_scenic_id ON pois (scenic_id) "
        "WHERE scenic_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ux_poi_scenic_id")
    op.execute("ALTER TABLE pois DROP COLUMN IF EXISTS scenic_id")
