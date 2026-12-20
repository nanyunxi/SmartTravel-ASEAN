"""验证「干净环境从零建库」：这是交付的硬门槛。

做法：
1. 新建一个空数据库（不是 drop 现有库——不能碰用户数据）；
2. 对它跑 `alembic upgrade head`；
3. 对比建出来的 schema 与模型声明是否一致；
4. 跑完删掉测试库。

如果这一步过了，说明新环境 `pip install -r requirements.txt && alembic upgrade head`
就能起服务。
"""
import os
import sys

ROOT = r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server"
sys.path.insert(0, ROOT)
os.environ.setdefault("APP_SECRET", "x" * 32)
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sqlalchemy as sa  # noqa: E402

ADMIN_URL = "postgresql+psycopg://postgres@127.0.0.1:54735/postgres"
TEST_DB = "zhiyou_migration_check"
TEST_URL = f"postgresql+psycopg://postgres@127.0.0.1:54735/{TEST_DB}"


def main() -> int:
    admin = sa.create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(sa.text(f'DROP DATABASE IF EXISTS "{TEST_DB}"'))
        c.execute(sa.text(f'CREATE DATABASE "{TEST_DB}"'))
    print(f"[1/4] 已建空库 {TEST_DB}")

    # 用 subprocess 跑 alembic（**不能用 `from alembic import command`**：
    # 项目根下的 `alembic/` 迁移目录会遮蔽 PyPI 的 alembic 包，
    # 报 `ImportError: cannot import name 'command' from 'alembic'`）。
    import subprocess

    print("[2/4] 执行 alembic upgrade head …")
    env = dict(os.environ)
    env["DATABASE_URL"] = TEST_URL
    env["PYTHONIOENCODING"] = "utf-8"
    exe = os.path.join(ROOT, ".venv", "Scripts", "alembic.exe")
    try:
        proc = subprocess.run(
            [exe, "upgrade", "head"], cwd=ROOT, env=env,
            capture_output=True, timeout=300,
        )
        # 显式按 UTF-8 解码：Windows 默认 GBK，alembic 输出含中文会炸
        # （`UnicodeDecodeError: 'gbk' codec can't decode`）。
        out = (proc.stdout or b"").decode("utf-8", errors="replace") + \
              (proc.stderr or b"").decode("utf-8", errors="replace")
        if proc.returncode != 0 or "Traceback" in out:
            print(f"  ** 失败 ** returncode={proc.returncode}")
            print("  " + out.strip().replace("\n", "\n  ")[:1500])
            with admin.connect() as c:
                c.execute(sa.text(f'DROP DATABASE IF EXISTS "{TEST_DB}"'))
            return 1
    except Exception as exc:
        print(f"  ** 失败 ** {type(exc).__name__}: {exc}")
        with admin.connect() as c:
            c.execute(sa.text(f'DROP DATABASE IF EXISTS "{TEST_DB}"'))
        return 1
    print("  OK")

    print("[3/4] 对比 schema 与模型 …")
    from app.models import Base

    eng = sa.create_engine(TEST_URL)
    insp = sa.inspect(eng)
    db_tables = set(insp.get_table_names()) - {"alembic_version"}
    model_tables = {t.name for t in Base.metadata.sorted_tables}
    missing_tables = sorted(model_tables - db_tables)
    extra_tables = sorted(db_tables - model_tables)

    missing_cols: dict[str, list[str]] = {}
    for t in sorted(model_tables & db_tables):
        model_cols = {c.name for c in Base.metadata.tables[t].columns}
        db_cols = {c["name"] for c in insp.get_columns(t)}
        miss = sorted(model_cols - db_cols)
        if miss:
            missing_cols[t] = miss

    print(f"  表: 模型 {len(model_tables)} / 库 {len(db_tables)}")
    if missing_tables:
        print(f"  ** 缺表 ** {missing_tables}")
    if extra_tables:
        print(f"  多表（可接受）: {extra_tables}")
    if missing_cols:
        print(f"  ** 缺列 ** {missing_cols}")
    if not missing_tables and not missing_cols:
        print("  schema 与模型一致")

    print("[4/4] 清理测试库 …")
    eng.dispose()
    with admin.connect() as c:
        c.execute(sa.text(f'DROP DATABASE IF EXISTS "{TEST_DB}"'))
    print("  已删除")

    ok = not missing_tables and not missing_cols
    print()
    print("=" * 60)
    print(f"结论：{'干净环境可从零建库 ✅' if ok else '仍有漂移 ❌'}")
    print("=" * 60)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
