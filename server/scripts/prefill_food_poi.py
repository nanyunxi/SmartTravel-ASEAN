"""给 101 条餐厅 POI 做**规则预填**（明确标注，不冒充人工标注）。

背景
----
`category='food'` 的 101 条餐厅来自 `import_food_pois.py`（高德「餐饮服务」类），
与景区台账是两条独立管线。标注交付包只覆盖景区台账 675 条，**这 101 条从未标注**：

    indoor 空 101 / name_en 空 101 / stay_min 空 101

为什么用规则预填而不是等人工
----------------------------
餐厅的 `indoor` 与 `stay_min` 有很强的行业先验：
- 高德「餐饮服务」收录的堂食店绝大多数在室内（有店面），少数是大排档/露天；
- 一顿正餐的合理停留是 45–90 分钟（与 `import_food_pois.py` 的 `stay_minutes=60` 一致）。

但**规则预填不等于人工标注**，必须留痕：
- `qa_status='rule_prefill'`（区别于 pass/arbitrated/pending）
- `qa_note` 写明规则依据与「待抽检」
- `name_en` **不预填**——译名不能靠规则猜（专名必须人工/官方）

用法：
    python scripts/prefill_food_poi.py --dry-run
    python scripts/prefill_food_poi.py
    python scripts/prefill_food_poi.py --sample 10   # 只抽 10 条做验证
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
from app.models import Poi  # noqa: E402

#: 餐厅停留区间（分钟）。与 import_food_pois.py 的默认 60 分钟口径一致。
STAY_MIN, STAY_MAX = 45, 90

#: 名称里出现这些词 → 判为露天/半露天，indoor 记 mixed 而不是 indoor。
#: 宁可标 mixed（保守），也不把大排档误标成室内——后者会误导雨天替换逻辑。
_OUTDOOR_HINTS = ("大排档", "夜市", "烧烤摊", "路边", "露天", "广场", "排档", "小吃摊")


def _indoor_of(name: str) -> str:
    if any(h in (name or "") for h in _OUTDOOR_HINTS):
        return "mixed"
    return "indoor"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sample", type=int, default=0, help="只处理前 N 条（验证用）")
    args = ap.parse_args()

    s = Session(get_engine())
    try:
        rows = (s.query(Poi)
                .filter(Poi.category == "food", Poi.status == "active")
                .order_by(Poi.id).all())
        if args.sample:
            rows = rows[: args.sample]
        print(f"待预填餐厅：{len(rows)} 条")

        filled = 0
        by_indoor: dict[str, int] = {}
        for p in rows:
            changed = False
            # indoor：只填空值，不覆盖已有标注
            if not p.indoor or p.indoor == "unknown":
                ind = _indoor_of(p.name_zh)
                p.indoor = ind
                by_indoor[ind] = by_indoor.get(ind, 0) + 1
                changed = True
            # stay 区间：只填空值
            if p.stay_min is None:
                p.stay_min, p.stay_max = STAY_MIN, STAY_MAX
                changed = True
            if p.stay_minutes is None or p.stay_minutes <= 0:
                p.stay_minutes = (STAY_MIN + STAY_MAX) // 2
                changed = True
            if changed:
                p.qa_status = "rule_prefill"
                p.qa_note = ("规则预填：indoor 按名称判室内/半露天；"
                             f"stay {STAY_MIN}-{STAY_MAX} 分钟（正餐口径）。"
                             "未经人工复核，待抽检。")
                filled += 1

        if args.dry_run:
            s.rollback()
        else:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}预填 {filled} 条")
        print(f"  indoor 分布：{by_indoor}")
        print("  name_en 不预填（译名不能靠规则猜）")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
