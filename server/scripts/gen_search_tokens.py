"""为事实生成口语变体，写入 `search_tokens`（增强检索，不改事实本身）。

问题
----
现有 `question` 都是模板句：
- `XX景区的门票多少钱？`
- `XX景区的营业时间？`

真实用户不会这么说。实测真实口语查询命中率只有 63%，因为问法对不上。

解法
----
把口语变体写进 `search_tokens`（该字段本就是「预分词检索辅助」，0/831 全空）：
- **不改 `question`**——事实台账的 question 是"标准问法"，改动会破坏既有逻辑；
- `search_tokens` 只参与检索匹配，加变体不污染事实。

变体来源（**确定性规则，不用 LLM**）
-----------------------------------
1. 景点名简称（去掉行政区前缀）：`广西壮族自治区南宁市宾阳县古辣稻花香里旅游区` → `古辣稻花香里`
2. 类别同义词替换：
   - ticket: 门票/票价/多少钱/几块钱/贵不贵/收费吗
   - hours: 几点开门/开放时间/营业时间/什么时候开/几点关门
   - taboo: 注意什么/有什么禁忌/能不能/安全吗
   - transfer: 怎么去/多久/坐什么车
3. 组合生成 4–8 条变体

为什么不用 LLM
--------------
LLM 生成变体质量不稳定且慢（831 条 × 3 语）。确定性规则覆盖 80% 的口语差异，
且**可复现、可审计**——符合项目「不编造」纪律。

用法：
    python scripts/gen_search_tokens.py --dry-run
    python scripts/gen_search_tokens.py
"""
from __future__ import annotations

import argparse
import os
import re

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import FactRecord, Poi  # noqa: E402

#: 行政区前缀剥离（与 name_translit 同口径）
_ADMIN_RE = re.compile(
    r"^(?:广西壮族自治区|广西)?"
    r"(?:[\u4e00-\u9fff]{2,10}?(?:自治县|自治州|县|区|市))?"
    r"(?:[\u4e00-\u9fff]{2,10}?(?:自治县|县|区|市))?"
)

#: 类别 -> 口语问法（按类别给 4–6 个）
PHRASES: dict[str, tuple[str, ...]] = {
    "ticket": ("门票多少钱", "票价多少", "门票几块", "要门票吗", "收费吗",
               "多少钱一张", "门票价格", "免费吗"),
    "hours": ("几点开门", "几点关门", "开放时间", "营业时间", "什么时候开",
              "开到几点", "几点到几点", "今天开吗"),
    "taboo": ("要注意什么", "有什么禁忌", "能去吗", "安全吗", "有什么讲究",
              "需要注意啥", "老人能去吗", "小孩能去吗"),
    "transfer": ("怎么去", "要多久", "坐什么车", "怎么走", "多久能到",
                 "有高铁吗", "交通方便吗"),
}


def _short_name(name_zh: str) -> str:
    """景点名简称：去掉行政区前缀与常见后缀。"""
    n = (name_zh or "").strip()
    m = _ADMIN_RE.match(n)
    if m and m.end() < len(n) - 1:
        n = n[m.end():]
    for suf in ("旅游度假区", "生态旅游区", "旅游景区", "旅游区", "风景区",
                "景区", "景点", "古镇", "公园"):
        if n.endswith(suf) and len(n) > len(suf) + 1:
            n = n[: -len(suf)]
            break
    return n.strip() or (name_zh or "").strip()


def _tokens_for(f: FactRecord, poi: Poi | None) -> str:
    """生成 search_tokens：简称 + 全名 + 类别口语问法。"""
    full = (poi.name_zh if poi else "") or ""
    short = _short_name(full) if full else ""
    parts: list[str] = []
    if full:
        parts.append(full)
    if short and short != full:
        parts.append(short)
    # 城市
    if poi and poi.city:
        parts.append(poi.city.replace("市", ""))
    # 类别口语问法（每个都配简称，形成完整问句片段）
    phrases = PHRASES.get(f.category, ())
    base = short or full
    for ph in phrases:
        if base:
            parts.append(f"{base}{ph}")
    # 去重保序
    seen: set[str] = set()
    out: list[str] = []
    for x in parts:
        x = x.strip()
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return " ".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    s = Session(get_engine())
    try:
        pois = {p.id: p for p in s.query(Poi).all()}
        rows = (s.query(FactRecord)
                .filter(FactRecord.status == "active")
                .order_by(FactRecord.id).all())
        print(f"待生成 search_tokens：{len(rows)} 条")

        changed = 0
        samples: list[str] = []
        for f in rows:
            tok = _tokens_for(f, pois.get(f.poi_id))
            if not tok:
                continue
            if f.search_tokens == tok:
                continue
            if not args.dry_run:
                f.search_tokens = tok
            changed += 1
            if len(samples) < 3:
                samples.append(f"  [{f.category}] {tok[:90]}")

        if not args.dry_run:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}写入 search_tokens {changed} 条")
        for x in samples:
            print(x)
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
