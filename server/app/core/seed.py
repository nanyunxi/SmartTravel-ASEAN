"""幂等种子（附录 B）：三个演示账号。存在则跳过。首次启动由 deploy 脚本调用。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import User

SEED_USERS = [
    {"email": "admin", "password": "123456", "role": "admin", "display_name": "管理员", "locale": "zh-CN"},
    {"email": "user", "password": "123456", "role": "user", "display_name": "演示用户", "locale": "vi-VN"},
    {"email": "user_en", "password": "123456", "role": "user", "display_name": "Demo User", "locale": "en"},
]


def seed_users(db: Session) -> None:
    for item in SEED_USERS:
        exists = db.query(User).filter(User.email == item["email"]).first()
        if exists:
            continue
        db.add(User(email=item["email"], password_hash=hash_password(item["password"]),
                    role=item["role"], display_name=item["display_name"], locale=item["locale"]))


if __name__ == "__main__":
    from app.core.db import get_engine
    from app.models import Base

    engine = get_engine()
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed_users(session)
        session.commit()
    print("seed done (注意：上线前必须改密码)")
