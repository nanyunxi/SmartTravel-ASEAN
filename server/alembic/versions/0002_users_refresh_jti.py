"""users.refresh_jti：refresh token 服务端吊销（M8 安全修复）

Revision ID: 0002_users_refresh_jti
Revises: 0001_init_schema_20261205082005
Create Date: 2026-12-05 21:00:00.000000+08:00

登录/注册签发 refresh token 时把 jti 写入该列，refresh 时校验、logout 时清除；
为空表示该账号当前没有可用的 refresh token。

离线编写（本机无 PG，未在真实库执行）：用 ADD COLUMN IF NOT EXISTS，
兼容"0001 已按旧结构建库"与"0001 日后由模型重新生成（已含该列）"两种情况。
"""
from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "0002_users_refresh_jti"
down_revision = "0001_init_schema_20261205082005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS refresh_jti VARCHAR(64)")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS refresh_jti")
