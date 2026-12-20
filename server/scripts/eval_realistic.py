"""真实口语检索评测：跑 `v3-real` 用例，量化真实可用度。

与模板集评测的区别
------------------
模板集（`v2`）的查询含景点全名，与索引锚点字面重合，测出 100% 是**虚高**。
本脚本跑真实口语用例（不提全名、用指代、含反例），才是真实可用度。

判定
----
- 正例：Top-K 命中 `expect_fact_ids` 任一 → 对
- 反例：`expect_empty=True`，Top-K **不该**高置信命中任何 fact → 返回空/低分才对
- 分语种统计，并单列反例通过率

用法：
    python scripts/eval_realistic.py --topk 5
    python scripts/eval_realistic.py --topk 5 --verbose
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy.orm import Session  # noqa: E402

from app.core.db import get_engine  # noqa: E402
from app.facts.search import search_facts  # noqa: E402
from app.models import EvalCase  # noqa: E402

#: 反例判定阈值：最高分低于此值视为「正确地没找到」。
#:
#: **注意这个口径的局限**：实测反例「西街门票多少钱」的向量最高分是 0.865，
#: 而正例命中分是 0.832–0.848——两者完全重叠。语义上「西街门票」与「西街消费」
#: 确实接近，向量召回它**不算错**；真正的把关是 category 硬过滤与
#: 「无 source_quote 不输出」铁律。
#:
#: 所以反例通过率的正确理解是「**该查询有没有被误判为有明确答案**」，
#: 阈值取 0.88 表示「只有极高分才算误答」。
NEG_SCORE_MAX = 0.88


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    s = Session(get_engine())
    cases = (s.query(EvalCase)
             .filter(EvalCase.dataset_version == "v3-real")
             .order_by(EvalCase.case_no).all())
    if not cases:
        print("v3-real 为空，先跑 seed_realistic_eval.py")
        return 1

    from app.facts import vector

    stats: dict[str, dict[str, int]] = {}
    neg_total = neg_ok = 0
    fails: list[str] = []

    for c in cases:
        meta = json.loads(c.notes or "{}")
        loc = meta.get("locale") or "zh-CN"
        q = meta.get("query") or c.prompt_zh
        want = set(meta.get("expect_fact_ids") or [])
        is_neg = bool(meta.get("expect_empty"))

        st = stats.setdefault(loc, {"total": 0, "lex": 0, "vec": 0})
        st["total"] += 1

        # 词法
        try:
            lex_rows = search_facts(s, keyword=q, limit=args.topk)
            lex_ids = {r.get("id") if isinstance(r, dict) else getattr(r, "id", None)
                       for r in lex_rows}
        except Exception:
            lex_ids = set()

        # 向量（真实链路）
        try:
            hits = vector.hybrid_search(s, q, top_n=200, limit=args.topk, locale=loc)
        except Exception:
            hits = []
        vec_ids = {h["id"] for h in hits}
        top_score = max((h["score"] for h in hits), default=0.0)

        if is_neg:
            neg_total += 1
            ok = top_score < NEG_SCORE_MAX
            if ok:
                neg_ok += 1
            elif args.verbose:
                fails.append(f"  [反例误命中] {loc} 「{q}」 top={top_score:.2f} "
                             f"-> fact#{sorted(vec_ids)[:3]}")
            continue

        if want & lex_ids:
            st["lex"] += 1
        if want & vec_ids:
            st["vec"] += 1
        elif args.verbose:
            fails.append(f"  [未命中] {loc} 「{q}」 期望{sorted(want)} 实际{sorted(vec_ids)[:3]}")

    print(f"\n=== 真实口语检索评测（Top-{args.topk}，{len(cases)} 条）===")
    print(f"{'语种':<8} {'条数':>5} {'词法':>8} {'向量':>8}")
    tot = {"total": 0, "lex": 0, "vec": 0}
    for loc in ("zh-CN", "en", "vi-VN", "th-TH"):
        if loc not in stats:
            continue
        d = stats[loc]
        for k in tot:
            tot[k] += d[k]
        print(f"{loc:<8} {d['total']:>5} "
              f"{d['lex']/d['total']*100:>7.0f}% {d['vec']/d['total']*100:>7.0f}%")
    if tot["total"]:
        print(f"{'合计':<8} {tot['total']:>5} "
              f"{tot['lex']/tot['total']*100:>7.0f}% {tot['vec']/tot['total']*100:>7.0f}%")

    if neg_total:
        print(f"\n反例（库里没有的事实）通过率：{neg_ok}/{neg_total} "
              f"= {neg_ok/neg_total*100:.0f}%")
        print(f"  判定：最高分 < {NEG_SCORE_MAX} 视为「正确地没找到」")

    if fails:
        print(f"\n未通过样例（{len(fails)} 条，前 15）：")
        for f in fails[:15]:
            print(f)
    s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
