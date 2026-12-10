"""按景区类型修正已导入 POI 的 walk_intensity（一次性数据修正）。

背景：`geocode_pois.py` 早期版本没设 walk_intensity，494 条全部用了模型默认值 2
（每点按 40 分钟步行计）。一天排 5 个点 = 200 分钟，必然超过 relaxed 的 120 分钟上限，
校验器直接判 WALK_CAP_EXCEEDED，行程 status=failed。

本脚本按 `guess_walk_intensity()` 重新赋值，幂等可重复执行。

用法
----
    python scripts/fix_walk_intensity.py --dry-run
    python scripts/fix_walk_intensity.py
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _load_guess():
    """复用 geocode_pois.py 里的 guess_walk_intensity（单一事实源）。"""
    path = Path(__file__).resolve().parent / "geocode_pois.py"
    spec = importlib.util.spec_from_file_location("geocode_pois", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.guess_walk_intensity


def main() -> int:
    parser = argparse.ArgumentParser(description="修正 POI 步行强度")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    guess = _load_guess()

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import Poi

    engine = get_engine()
    with Session(engine) as db:
        pois = db.query(Poi).filter(Poi.status == "active").all()
        print(f"[fix_walk] active POI {len(pois)} 条")
        changed = 0
        dist: Counter[int] = Counter()
        for p in pois:
            want = guess(p.name_zh)
            dist[want] += 1
            if p.walk_intensity != want:
                if not args.dry_run:
                    p.walk_intensity = want
                changed += 1
        if not args.dry_run:
            db.commit()
        print(f"[fix_walk] {'将' if args.dry_run else '已'}修正 {changed} 条")
        print(f"[fix_walk] 目标分布: {dict(sorted(dist.items()))}")
        if args.dry_run:
            print("[fix_walk] dry-run 结束，未写库")
        else:
            after: Counter[int] = Counter()
            for p in db.query(Poi).filter(Poi.status == "active").all():
                after[p.walk_intensity] += 1
            print(f"[fix_walk] 实际分布: {dict(sorted(after.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
