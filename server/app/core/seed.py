"""幂等种子（附录 B）：三个演示账号。存在则跳过。首次启动由部署命令调用（见《部署运维手册》）。

密码没有内置缺省值：
- 每个账号从各自的环境变量读（SEED_USERS 里的 password_env）；
- 未设置或为空时生成随机密码，并在**生成时立即输出一次**（落库的是哈希，事后无法找回）。
"""
from __future__ import annotations

import os
import secrets
import sys
from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import User

# 邮箱与《README》《种子数据导入说明》及前端 mock 一致；登录接口按 EmailStr 校验，裸用户名无法登录。
SEED_USERS: list[dict[str, str]] = [
    {"email": "admin@demo.zhiyou", "role": "admin", "display_name": "管理员", "locale": "zh-CN", "password_env": "SEED_ADMIN_PASSWORD"},
    {"email": "user@demo.zhiyou", "role": "user", "display_name": "演示用户", "locale": "vi-VN", "password_env": "SEED_USER_PASSWORD"},
    {"email": "user_en@demo.zhiyou", "role": "user", "display_name": "Demo User", "locale": "en", "password_env": "SEED_USER_EN_PASSWORD"},
]

MIN_PASSWORD_LEN = 6  # 与注册接口一致
# 显式设置也不接受这些值：文档旧示例口令与常见弱口令
WEAK_SEED_PASSWORDS = {"123456", "12345678", "password", "admin123", "qwerty", "abc123"}


def resolve_seed_password(env_name: str, environ: Mapping[str, str] | None = None) -> tuple[str, bool]:
    """返回 (明文密码, 是否随机生成)。优先环境变量；未设置时生成随机密码。"""
    value = ((os.environ if environ is None else environ).get(env_name) or "").strip()
    if value:
        if len(value) < MIN_PASSWORD_LEN or value.lower() in WEAK_SEED_PASSWORDS:
            raise ValueError(f"{env_name} 为弱口令或短于 {MIN_PASSWORD_LEN} 位，拒绝写入演示账号")
        return value, False
    return secrets.token_urlsafe(12), True


def seed_users(db: Session, environ: Mapping[str, str] | None = None, stream: Any = None) -> list[dict[str, Any]]:
    """写入缺失的演示账号，返回本轮新建账号清单（不含明文口令）；已存在的账号不动。

    随机生成的密码在生成时立即输出到 stream（默认 stdout）且仅此一次，任何调用方都不会把它弄丢；
    来自环境变量的口令不回显。
    """
    out = stream if stream is not None else sys.stdout
    created: list[dict[str, Any]] = []
    for item in SEED_USERS:
        if db.query(User).filter(User.email == item["email"]).first():
            continue
        password, generated = resolve_seed_password(item["password_env"], environ)
        db.add(User(email=item["email"], password_hash=hash_password(password),
                    role=item["role"], display_name=item["display_name"], locale=item["locale"]))
        if generated:
            print(f"[seed] {item['email']} 的随机密码（{item['password_env']} 未设置；仅显示这一次，请立即保存）：{password}", file=out)
        created.append({"email": item["email"], "role": item["role"], "password_env": item["password_env"], "generated": generated})
    return created


def print_seed_summary(created: list[dict[str, Any]], stream: Any = None) -> None:
    """种子结果摘要：账号、角色、口令来源（不输出口令本身）。"""
    out = stream if stream is not None else sys.stdout
    if not created:
        print("seed done：演示账号均已存在，未改动任何密码", file=out)
    for c in created:
        source = "随机生成（见上方一次性输出）" if c["generated"] else f"环境变量 {c['password_env']}"
        print(f"[seed] 已创建 {c['email']}（{c['role']}），密码来源：{source}", file=out)
    print("seed done", file=out)


if __name__ == "__main__":
    from app.core.db import get_engine
    from app.models import Base

    engine = get_engine()
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        created = seed_users(session)
        session.commit()
    print_seed_summary(created)
