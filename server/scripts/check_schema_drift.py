"""对比「模型声明的表/列」与「库里实际的表/列」，判断能否安全 stamp 基线。

为什么需要：当前库是用 `create_all` 建的，`alembic_version` 表不存在。
直接 `alembic stamp 0006` 会让 alembic 以为 0001-0006 都跑过了——
如果模型与库实际有漂移，就会漏掉该补的列。
所以先做**双向 diff**，确认无漂移才 stamp。
"""
import os
import sys

ROOT = r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server"
sys.path.insert(0, ROOT)
os.environ.setdefault("APP_SECRET", "x" * 32)
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sqlalchemy as sa  # noqa: E402

from app.core.db import get_engine  # noqa: E402
from app.models import Base  # noqa: E402


def main() -> None:
    engine = get_engine()
    insp = sa.inspect(engine)

    db_tables = set(insp.get_table_names()) - {"alembic_version"}
    model_tables = {t.name for t in Base.metadata.sorted_tables}

    print("=" * 72)
    print("表级 diff")
    print("=" * 72)
    only_db = sorted(db_tables - model_tables)
    only_model = sorted(model_tables - db_tables)
    print(f"  库里有、模型没有: {only_db or '无'}")
    print(f"  模型有、库里没有: {only_model or '无'}")

    print()
    print("=" * 72)
    print("列级 diff（只看共有表）")
    print("=" * 72)
    total_missing_cols = 0
    total_extra_cols = 0
    for t in sorted(model_tables & db_tables):
        table = Base.metadata.tables[t]
        model_cols = {c.name for c in table.columns}
        try:
            db_cols = {c["name"] for c in insp.get_columns(t)}
        except Exception as exc:
            print(f"  [{t}] 读取失败: {type(exc).__name__}")
            continue
        missing = sorted(model_cols - db_cols)
        extra = sorted(db_cols - model_cols)
        if missing or extra:
            print(f"  [{t}]")
            if missing:
                print(f"      模型有、库里缺: {missing}")
                total_missing_cols += len(missing)
            if extra:
                print(f"      库里有、模型没: {extra}")
                total_extra_cols += len(extra)

    print()
    print("=" * 72)
    print("索引 diff（模型声明的索引是否都在库里）")
    print("=" * 72)
    missing_idx: list[str] = []
    for t in sorted(model_tables & db_tables):
        table = Base.metadata.tables[t]
        declared = {i.name for i in table.indexes if i.name}
        try:
            actual = {i["name"] for i in insp.get_indexes(t) if i["name"]}
        except Exception:
            continue
        miss = sorted(declared - actual)
        if miss:
            print(f"  [{t}] 缺: {miss}")
            missing_idx.extend(miss)
    if not missing_idx:
        print("  无缺失")

    print()
    print("=" * 72)
    print("结论")
    print("=" * 72)
    ok = not only_db and not only_model and total_missing_cols == 0
    print(f"  表一致: {'是' if not (only_db or only_model) else '否'}")
    print(f"  列缺失数: {total_missing_cols}")
    print(f"  可安全 stamp 基线: {'是' if ok else '否（先补差异再 stamp）'}")
    if missing_idx:
        print(f"  索引缺失 {len(missing_idx)} 个（stamp 后由 0007 或手动补）")


if __name__ == "__main__":
    main()
