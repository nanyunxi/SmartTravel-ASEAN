"""用 Google 重翻全部 vi/th 内容（事实译文 + POI 名）。

背景
----
现用 `glm-4-flash` 机翻越南语质量不足：
- `遇龙河竹筏` → `thuyền bamboo`（英文混入）
- `鞋套` → `túi chân`（"脚袋"，错）
- 部分整段不译，直接输出英文

实测 Google 给出 `bè tre trên sông Ngọc Long` / `bao giày`（正确），
且专名汉越音正确（`Sông Ngọc Long`、`Phố Tây`、`Đồi Vòi Voi`）。

纪律
----
1. **数字守卫**：译文数字必须与原文一致（价格/时刻/时长），不一致则判废；
2. **残留检测**：vi/th 里不得有中文（CJK）；英文只允许品牌名；
3. **术语后处理**：`Silver Beach → Bãi biển Bạc` 等定点替换；
4. **失败不写脏数据**：重试仍失败则保留原值并计数，不覆盖为空。

用法：
    python scripts/retranslate_google.py --dry-run --limit 5
    python scripts/retranslate_google.py --what facts
    python scripts/retranslate_google.py --what pois
    python scripts/retranslate_google.py --what all
"""
from __future__ import annotations

import argparse
import os

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.facts.glossary_terms import has_cjk_residue  # noqa: E402
from app.facts.google_translate import GoogleTranslator, apply_post_fix  # noqa: E402
from app.facts.translate import _normalize_numbers  # noqa: E402
from app.models import FactRecord, Poi  # noqa: E402

LOCALES = ("vi-VN", "th-TH")


def _valid(src: str, out: str, locale: str) -> bool:
    """译文是否可用：数字一致 + 无中文残留。"""
    if not out:
        return False
    if _normalize_numbers(out) != _normalize_numbers(src):
        return False
    # vi/th 里出现中文 = 未译片段（品牌/引注场景本数据集没有）
    if has_cjk_residue(out):
        return False
    return True


def do_facts(s: Session, gt: GoogleTranslator, dry: bool, limit: int | None) -> dict:
    """逐条重翻事实译文，每 25 条提交一次。

    **不要改成线程池**：SQLAlchemy `Session` 非线程安全，多线程共享 Session
    会死锁（实测 CPU 归零、DB 零写入、进程挂住）。翻译请求本身是 IO 密集，
    但 Session 的写入必须串行——所以这里保持单线程，靠减少间隔提速。
    """
    rows = (s.query(FactRecord)
            .filter(FactRecord.status == "active")
            .order_by(FactRecord.id).all())
    if limit:
        rows = rows[:limit]
    stat = {"ok": 0, "fail": 0, "skip": 0}

    for i, r in enumerate(rows, 1):
        src = (r.source_quote or "").strip()
        if not src:
            stat["skip"] += 1
            continue
        tr = dict(r.translations or {})
        changed = False
        for loc in LOCALES:
            try:
                raw = gt.translate(src, loc)
            except RuntimeError as ex:
                print(f"  [中止] {ex}", flush=True)
                if not dry:
                    s.commit()
                return stat
            if raw is None:
                stat["fail"] += 1
                continue
            out = apply_post_fix(raw, loc)
            if not _valid(src, out, loc):
                stat["fail"] += 1
                continue
            tr[loc] = {"quote": out, "answer": "", "status": "machine",
                       "reviewed_by": None, "engine": "google"}
            changed = True
        if changed:
            if not dry:
                r.translations = tr
            stat["ok"] += 1

        if i % 25 == 0:
            if not dry:
                s.commit()          # 分批提交：中断不丢进度
            print(f"  facts {i}/{len(rows)}  成功 {stat['ok']} 失败 {stat['fail']}",
                  flush=True)

    if not dry:
        s.commit()
    return stat


def do_pois(s: Session, gt: GoogleTranslator, dry: bool, limit: int | None) -> dict:
    """POI 名：只翻**非官方表**的（官方表已有准确译名，不覆盖）。"""
    rows = (s.query(Poi)
            .filter(Poi.status == "active",
                    Poi.name_i18n_source != "official_reference")
            .order_by(Poi.id).all())
    if limit:
        rows = rows[:limit]
    stat = {"ok": 0, "fail": 0}
    for i, p in enumerate(rows, 1):
        src = (p.name_zh or "").strip()
        if not src:
            continue
        ok_any = False
        for loc, field, src_field in (("vi-VN", "name_vi", "name_i18n_source"),
                                      ("th-TH", "name_th", "name_th_source")):
            try:
                raw = gt.translate(src, loc)
            except RuntimeError as ex:
                print(f"  [中止] {ex}")
                return stat
            if raw is None:
                stat["fail"] += 1
                continue
            out = apply_post_fix(raw, loc).strip()
            # 名称不做数字守卫（多数无数字），但要防中文残留
            if not out or has_cjk_residue(out):
                stat["fail"] += 1
                continue
            if not dry:
                setattr(p, field, out)
                setattr(p, src_field, "google")
            ok_any = True
        if ok_any:
            stat["ok"] += 1
        if i % 20 == 0:
            print(f"  pois {i}/{len(rows)}  成功 {stat['ok']} 失败 {stat['fail']}")
    if not dry:
        s.commit()
    return stat


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--what", choices=["facts", "pois", "all"], default="all")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--interval", type=float, default=0.35)
    args = ap.parse_args()

    gt = GoogleTranslator(interval=args.interval)
    s = Session(get_engine())
    try:
        tag = "[dry-run] " if args.dry_run else ""
        if args.what in ("facts", "all"):
            st = do_facts(s, gt, args.dry_run, args.limit)
            print(f"{tag}facts: 成功 {st['ok']}，失败 {st['fail']}，跳过 {st['skip']}")
        if args.what in ("pois", "all"):
            st = do_pois(s, gt, args.dry_run, args.limit)
            print(f"{tag}pois : 成功 {st['ok']}，失败 {st['fail']}")
        return 0
    finally:
        gt.close()
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
