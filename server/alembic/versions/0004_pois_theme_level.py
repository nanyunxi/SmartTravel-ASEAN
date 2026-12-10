"""pois 加台账主题与 A 级景区等级（首页「文化」入口按主题过滤）

Revision ID: 0004_pois_theme_level
Revises: 0003_pois_city_rating
Create Date: 2026-12-10 00:37:00.000000+08:00

为什么需要：
- 首页「文化」入口要只推历史人文类，台账分类存在前端 `web/src/data/scenic/*.json` 的
  `category` 字段里（自然山水 / 历史人文 / 主题乐园 / 红色 / 工业 / 乡村 / 其他）。
- **不能与 `pois.category` 混用**：后者是排程类别（scenic / market / food），
  混用会让「历史人文」这种值进不了 `load_candidates` 的 categories 过滤。
  所以单开 `theme` 列存台账分类，`category` 保持 scenic。
- `level`（5A / 4A / 3A / 2A）只用于推荐卡徽章，不参与排程可行性。

离线编写：用 ADD COLUMN IF NOT EXISTS，兼容「表已含该列」与「未含」两种情况。
"""
from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0004_pois_theme_level"
down_revision = "0003_pois_city_rating"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE pois ADD COLUMN IF NOT EXISTS theme VARCHAR(16)")
    op.execute("ALTER TABLE pois ADD COLUMN IF NOT EXISTS level VARCHAR(8)")
    # 「文化」入口按 (theme, status) 过滤
    op.execute("CREATE INDEX IF NOT EXISTS ix_poi_theme ON pois (theme)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_poi_theme")
    op.execute("ALTER TABLE pois DROP COLUMN IF EXISTS level")
    op.execute("ALTER TABLE pois DROP COLUMN IF EXISTS theme")
