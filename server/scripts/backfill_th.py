"""P1-1：只补齐 th-TH 缺失的 98 条事实，不覆盖已有译文。

为什么单独写脚本而不是用 retranslate_google.py：
后者会**重翻全部语种**（`for loc in LOCALES`），把已有的 en/vi 好译文
也覆盖一遍——那些译文可能经过人工核对，不该动。

本脚本只处理「translations 里没有 th-TH」的行，最小改动。

用法：
    python scripts/backfill_th.py --dry-run --limit 5
    python scripts/backfill_th.py
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.db import get_engine  # noqa: E402
from app.facts.glossary_terms import has_cjk_residue  # noqa: E402
from app.facts.google_translate import GoogleTranslator, apply_post_fix  # noqa: E402
from app.facts.translate import _normalize_numbers  # noqa: E402
from app.models import FactRecord  # noqa: E402


def valid(src: str, out: str) -> tuple[bool, str]:
    """译文可用性：数字一致 + 无中文残留。返回 (ok, 原因)。"""
    if not out:
        return False, "空译文"
    if _normalize_numbers(out) != _normalize_numbers(src):
        return False, "数字不一致"
    if has_cjk_residue(out):
        return False, "含中文残留"
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--interval", type=float, default=0.35)
    ap.add_argument("--locale", default="th-TH")
    args = ap.parse_args()

    s = Session(get_engine())
    rows = (s.query(FactRecord)
            .filter(FactRecord.status == "active")
            .order_by(FactRecord.id).all())
    # 只取缺该语种的
    todo = [r for r in rows if not (r.translations or {}).get(args.locale)]
    if args.limit:
        todo = todo[:args.limit]

    print(f"[{args.locale}] 待补 {len(todo)} 条（dry={args.dry_run}）")
    if not todo:
        s.close()
        return 0

    gt = GoogleTranslator(interval=args.interval)
    ok = fail = 0
    reasons: list[tuple[int, str]] = []

    for i, r in enumerate(todo, 1):
        src = (r.source_quote or "").strip()
        if not src:
            fail += 1
            reasons.append((r.id, "无 source_quote"))
            continue
        try:
            raw = gt.translate(src, args.locale)
        except RuntimeError as exc:
            print(f"  [中止] {exc}")
            break
        if raw is None:
            fail += 1
            reasons.append((r.id, "接口无返回"))
            continue
        out = apply_post_fix(raw, args.locale)
        good, why = valid(src, out)
        if not good:
            fail += 1
            reasons.append((r.id, why))
            continue
        if not args.dry_run:
            tr = dict(r.translations or {})
            tr[args.locale] = {"quote": out, "answer": "", "status": "machine",
                               "reviewed_by": None, "engine": "google"}
            r.translations = tr
        ok += 1
        if i % 25 == 0:
            if not args.dry_run:
                s.commit()
            print(f"  {i}/{len(todo)} … ok={ok} fail={fail}", flush=True)
        time.sleep(args.interval)

    if not args.dry_run:
        s.commit()

    print(f"\n完成：成功 {ok}，失败 {fail}")
    if reasons:
        print(f"\n失败明细（{len(reasons)} 条）：")
        for fid, why in reasons[:40]:
            print(f"  fact {fid}: {why}")
        if len(reasons) > 40:
            print(f"  … 另有 {len(reasons)-40} 条")

    # 复核
    n = s.execute(text(
        "select count(*) from fact_records where status='active' "
        "and translations ? :l"), {"l": args.locale}).scalar()
    print(f"\n[{args.locale}] 现有键数：{n}")
    s.close()
    return 0 if fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
