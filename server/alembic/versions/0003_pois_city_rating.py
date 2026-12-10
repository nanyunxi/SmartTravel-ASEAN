"""pois 加城市维度与公开评分（多城支持）

Revision ID: 0003_pois_city_rating
Revises: 0002_users_refresh_jti
Create Date: 2026-12-10 00:30:00.000000+08:00

为什么需要：
- 候选集此前是**全库扫描**（`ledger.load_candidates` 无地理过滤），
  只能支撑单城市（桂林阳朔）。要支持「去哪个城市 / 去几个城市」，
  必须先有 city 维度才能按城市过滤。
- `rating` 存高德公开评分，仅用于「推荐排序」（酒店/餐饮推荐），
  不参与排程可行性判断。

离线编写：用 ADD COLUMN IF NOT EXISTS，兼容「表已含该列」与「未含」两种情况。
"""
from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0003_pois_city_rating"
down_revision = "0002_users_refresh_jti"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE pois ADD COLUMN IF NOT EXISTS city VARCHAR(32)")
    op.execute("ALTER TABLE pois ADD COLUMN IF NOT EXISTS district VARCHAR(32)")
    op.execute("ALTER TABLE pois ADD COLUMN IF NOT EXISTS rating NUMERIC(3, 1)")
    # 候选集按 (city, category, status) 过滤是主查询路径
    op.execute("CREATE INDEX IF NOT EXISTS ix_poi_city ON pois (city)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_poi_city")
    op.execute("ALTER TABLE pois DROP COLUMN IF EXISTS rating")
    op.execute("ALTER TABLE pois DROP COLUMN IF EXISTS district")
    op.execute("ALTER TABLE pois DROP COLUMN IF EXISTS city")
