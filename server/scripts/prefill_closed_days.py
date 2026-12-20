"""P1-2：closed_days 规则化预填。

**关键前提**：任务给的规则「open_windows 全天开放 → closed_days=none」
在本数据集**用不上**——214 条 unknown 全部有具体时段，没有一条是全天。

实际可用的确定性判据（有 source_quote 原文佐证）：
1. hours 事实的 source_quote 明确写「全年开放」/「全年无休」/「全年营业」→ none
2. hours 事实的 source_quote 明确写「周一闭园」/「每周一闭馆」→ mon
3. 其余保持 unknown（**禁止编造**）

每条预填都写 closed_days_note 记录依据（原文片段），可核对。

用法：
    python scripts/prefill_closed_days.py --dry-run
    python scripts/prefill_closed_days.py
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.db import get_engine  # noqa: E402
from app.models import Poi  # noqa: E402

#: 判据 1：原文明确「全年开放」类表述 → closed_days = none
PAT_ALWAYS_OPEN = re.compile(
    r"全年(?:开放|营业|无休|正常开放)|全年无休|每天都开放|每日开放|无闭园日"
)

#: 判据 2：原文明确某天闭园 → closed_days = 该天
#:
#: 实测语序有两种，都要覆盖：
#: - 「周一闭馆」「每周一闭园」——星期在前（**更常见**，实测 100% 是这种）
#: - 「闭馆日为周一」——星期在后
PAT_CLOSED = re.compile(
    r"(?:每周|每星期|周|星期)([一二三四五六日天])\s*(?:闭园|闭馆|休息|不开放)"
    r"|(?:闭园|闭馆|休息日?)(?:日|时间)?(?:为|是|在)?\s*(?:每周|每星期|周|星期)"
    r"([一二三四五六日天])"
)

_WEEKDAY = {"一": "mon", "二": "tue", "三": "wed", "四": "thu",
            "五": "fri", "六": "sat", "日": "sun", "天": "sun"}


def infer_from_quote(quote: str) -> tuple[str, str] | None:
    """从原文片段推断 closed_days。返回 (值, 依据) 或 None。"""
    q = quote or ""
    if not q:
        return None
    # 闭园日优先（信息更具体）
    m = PAT_CLOSED.search(q)
    if m:
        day_cn = m.group(1) or m.group(2)
        day = _WEEKDAY.get(day_cn or "")
        if day:
            return day, f"原文：「{m.group(0)}」"
    m2 = PAT_ALWAYS_OPEN.search(q)
    if m2:
        return "none", f"原文：「{m2.group(0)}」"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    s = Session(get_engine())

    # 只看 closed_days=unknown 的 POI。
    # **不过滤 status**：实测大量 unknown POI 的 status 是 'review'（待审核），
    # 只查 active 会漏掉它们（第一次跑就是 0 条）。
    unknown = s.execute(text("""
        select id, name_zh, status::text from pois
        where closed_days::text='unknown'
        order by id
    """)).fetchall()
    print(f"closed_days=unknown 的 POI：{len(unknown)}")

    changed = 0
    evidence: list[tuple[int, str, str, str]] = []

    for pid, name, _st in unknown:
        # 取该 POI 的 hours 事实原文
        rows = s.execute(text("""
            select id, source_quote from fact_records
            where poi_id=:p and category='hours' and status='active'
              and coalesce(source_quote,'') <> ''
            order by id
        """), {"p": pid}).fetchall()
        if not rows:
            continue
        # 任一原文可判定即采用
        decided = None
        for fid, quote in rows:
            got = infer_from_quote(quote)
            if got:
                decided = (got[0], got[1], fid)
                break
        if not decided:
            continue

        value, why, fid = decided
        evidence.append((pid, name or "", value, f"{why}（fact {fid}）"))
        if not args.dry_run:
            poi = s.get(Poi, pid)
            if poi is not None:
                poi.closed_days = value
                poi.closed_days_note = f"规则预填 {why}（fact {fid}）"
        changed += 1

    if not args.dry_run:
        s.commit()

    print(f"\n可规则判定：{changed} 条（dry={args.dry_run}）")
    for pid, name, value, why in evidence:
        print(f"  poi {pid} [{value}] {name[:34]}")
        print(f"    {why}")

    # 复核
    if not args.dry_run:
        left = s.execute(text(
            "select count(*) from pois where status='active' "
            "and closed_days::text='unknown'")).scalar()
        none_n = s.execute(text(
            "select count(*) from pois where status='active' "
            "and closed_days::text='none'")).scalar()
        print(f"\n复核：unknown {left}，none {none_n}")

    s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
