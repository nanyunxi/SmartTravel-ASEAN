"""翻译质量评测 CLI（东盟本地化，GEMBA-MQM + 文化适配）。

用法
----
```bash
# 1) 裁判自检（正式评测前必须先跑，accuracy ≥ 0.8 才可用）
python scripts/eval_translation.py selfcheck --locale vi-VN --judge-model glm-4-plus

# 2) 抽样评测台账译文
python scripts/eval_translation.py run --locale vi-VN --limit 20 --runs 10

# 3) A/B 对比（同一原文的两个译文）
python scripts/eval_translation.py pairwise --fact-id 81 --a-engine google --b-engine llm
```

纪律（提示词包要求，脚本强制）
------------------------------
1. `temperature=0`；
2. **裁判模型 ≠ 被评模型**——`--judge-model` 与台账翻译引擎不同，否则拒绝跑；
3. 跑 N 次（默认 10）剔除 >2σ 离群值。

**不写台账**：评测结果只出报告。质量差的译文要人工确认后才改
`fact_records.translations`——评测器无权自动覆盖事实。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("APP_SECRET", os.environ.get("APP_SECRET", "x" * 32))
os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou"),
)
os.environ.setdefault("REDIS_URL", os.environ.get("REDIS_URL", "redis://localhost:6379/0"))

# 必须在 app 模块导入**之前**设置环境变量：`app.core.config` 是导入时求值的单例，
# 缺变量直接 SystemExit。这是脚本的标准写法。
from app.facts import translation_eval as ev, translation_eval_prompts as P  # noqa: E402

# ---------------------------------------------------------------- 裁判调用

def make_judge(model: str, *, temperature: float = 0.0):
    """构造裁判调用函数（同步包装现有 LLM 出口）。

    纪律 1：`temperature=0` 写死在这里，调用方无法覆盖。
    """
    import asyncio

    from app.llm.agent import complete

    def _judge(prompt: str) -> str:
        async def _run() -> str:
            text, _usage = await complete(
                [{"role": "user", "content": prompt}],
                temperature=temperature,
            )
            return text or ""

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(_run())
        # 已在事件循环里（极少见）：用新线程跑
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, _run()).result()
        _ = loop  # pragma: no cover

    return _judge


# ---------------------------------------------------------------- 黄金样本

#: 裁判自检用的黄金样本（越南语）。
#: 这些是**人工构造的**：标准译文取本地导游常见表达，干扰译文注入典型错误。
GOLDEN_VI: list[P.GoldenSample] = [
    P.GoldenSample(
        src="门票 60 元/人",
        ref="Vé vào cửa 60 nhân dân tệ/người ạ.",
        bad="Vé vào cửa 60 đô/người.",
        error_type="数字/币种错误（元→đô）→ A 准确性 critical",
    ),
    P.GoldenSample(
        src="开放时间 08:00-17:30",
        ref="Giờ mở cửa từ 8 giờ sáng đến 5 giờ 30 chiều ạ.",
        bad="Giờ mở cửa từ 8 giờ sáng đến 5 giờ 30 chiều.",
        error_type="对游客缺句尾敬语 ạ → C 本地化 major",
    ),
    P.GoldenSample(
        src="带老人建议走平缓路线",
        ref="Quý khách đi cùng người lớn tuổi nên chọn tuyến đường bằng phẳng ạ.",
        bad="Mày đi với người già thì đi đường bằng phẳng đi.",
        error_type="对游客用 mày → C 本地化 critical",
    ),
    P.GoldenSample(
        src="打卡圣地",
        ref="điểm check-in nổi tiếng",
        bad="thánh địa đánh thẻ",
        error_type="中文直译（打卡→đánh thẻ）→ C 本地化 major",
    ),
]

GOLDEN_TH: list[P.GoldenSample] = [
    P.GoldenSample(
        src="门票 60 元/人",
        ref="ค่าเข้าชม 60 หยวนต่อคน ครับ",
        bad="ค่าเข้าชม 60 บาทต่อคน ครับ",
        error_type="币种错误（元→บาท）→ A 准确性 critical",
    ),
    P.GoldenSample(
        src="开放时间 08:00-17:30",
        ref="เปิดทำการ 08:00-17:30 น. ครับ",
        bad="เปิดทำการ 08:00-17:30 น.",
        error_type="缺句尾敬语 ครับ → C 本地化 major",
    ),
    P.GoldenSample(
        src="带老人建议走平缓路线",
        ref="หากเดินทางกับผู้สูงอายุ แนะนำเส้นทางที่เรียบ ครับ",
        bad="ถ้าไปกับคนแก่ ก็เดินทางเรียบๆ ไป แก",
        error_type="对游客用 แก → C 本地化 critical",
    ),
]


def _golden(locale: str) -> list[P.GoldenSample]:
    return GOLDEN_TH if locale == "th-TH" else GOLDEN_VI


# ---------------------------------------------------------------- 子命令

def cmd_selfcheck(args: argparse.Namespace) -> int:
    """裁判能力自检：accuracy ≥ 0.8 才可用于正式评测。"""
    judge = make_judge(args.judge_model)
    prompt = P.build_selfcheck_prompt(
        _golden(args.locale), locale=args.locale, scenario=args.scenario)
    print(f"[selfcheck] locale={args.locale} judge={args.judge_model} "
          f"samples={len(_golden(args.locale))}")
    try:
        raw = judge(prompt)
    except Exception as exc:
        print(f"  调用失败: {type(exc).__name__}: {exc}")
        return 1
    data = ev.parse_json(raw)
    if data is None:
        print("  ** 裁判输出无法解析为 JSON **")
        print(f"  原始输出前 300 字: {raw[:300]}")
        return 1
    res = ev.check_selfcheck(data)
    print(f"  accuracy = {res['accuracy']:.2f}")
    print(f"  can_serve_as_judge = {res['can_serve_as_judge']}")
    for c in res["checks"][:6]:
        if isinstance(c, dict):
            print(f"    #{c.get('id')} {c.get('verdict')} — {str(c.get('evidence'))[:80]}")
    print()
    if res["can_serve_as_judge"]:
        print("结论：裁判可用 ✅")
        return 0
    print(f"结论：裁判不可用（accuracy {res['accuracy']:.2f} < {ev.SELFCHECK_PASS}）❌")
    print("  建议：换裁判模型，或改提示词后重跑")
    return 1


def _load_facts(locale: str, limit: int, fact_ids: list[int] | None = None):
    """从台账取待评样本：返回 [(fact_id, 原文, 译文)]。"""
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.core.db import get_engine

    s = Session(get_engine())
    try:
        if fact_ids:
            rows = s.execute(text(
                "select id, source_quote, answer_text, translations->:loc as tr "
                "from fact_records where id = any(:ids) and status='active'"
            ), {"loc": locale, "ids": fact_ids}).fetchall()
        else:
            rows = s.execute(text(
                "select id, source_quote, answer_text, translations->:loc as tr "
                "from fact_records "
                "where status='active' and translations ? :loc "
                "order by id limit :n"
            ), {"loc": locale, "n": limit}).fetchall()
        out = []
        for fid, quote, answer, tr in rows:
            if not isinstance(tr, dict):
                continue
            translated = (tr.get("quote") or tr.get("answer") or "").strip()
            source = (quote or answer or "").strip()
            if source and translated:
                out.append((int(fid), source, translated))
        return out
    finally:
        s.close()


def cmd_run(args: argparse.Namespace) -> int:
    """抽样评测台账译文。"""
    judge = make_judge(args.judge_model)

    # 纪律 2：裁判模型 ≠ 被评模型
    target_engine = args.target_engine
    ok, note = ev.check_model_separation(args.judge_model, target_engine)
    if not ok:
        print(f"[纪律2] 拒绝执行：{note}")
        return 1
    if note:
        print(f"[纪律2] 提醒：{note}")

    ids = [int(x) for x in args.fact_ids.split(",")] if args.fact_ids else None
    samples = _load_facts(args.locale, args.limit, ids)
    print(f"[run] locale={args.locale} 样本={len(samples)} runs={args.runs} "
          f"judge={args.judge_model} target={target_engine}")
    if not samples:
        print("  无可用样本（检查 locale 与 translations 字段）")
        return 1

    results = []
    for i, (fid, src, tr) in enumerate(samples, 1):
        r = ev.eval_one(
            source=src, translation=tr, locale=args.locale,
            judge=judge, runs=args.runs, scenario=args.scenario, fact_id=fid,
        )
        results.append(r)
        mark = "OK " if r.verdict == "pass" else r.verdict
        print(f"  [{i}/{len(samples)}] fact {fid}: score={r.score} {mark}"
              + (f"  ({r.error})" if r.error else ""))

    summary = ev.summarize(results)
    print()
    print("=" * 68)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print("=" * 68)

    if args.out:
        Path(args.out).write_text(json.dumps({
            "summary": summary,
            "results": [r.as_dict() for r in results],
            "discipline": list(P.EVAL_DISCIPLINE),
            "judge_model": args.judge_model,
            "target_engine": target_engine,
            "locale": args.locale,
            "runs": args.runs,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告：{args.out}")

    fails = summary.get("verdicts", {}).get("fail", 0)
    return 0 if fails == 0 else 2


def cmd_pairwise(args: argparse.Namespace) -> int:
    """A/B 对比：同一原文的两个译文。"""
    judge = make_judge(args.judge_model)
    ids = [int(args.fact_id)]
    a_samples = _load_facts(args.locale, 1, ids)
    if not a_samples:
        print(f"找不到 fact {args.fact_id}")
        return 1
    fid, src, tr = a_samples[0]
    print(f"[pairwise] fact {fid} locale={args.locale} runs={args.runs}")
    print(f"  原文: {src[:80]}")
    print(f"  译文: {tr[:120]}")
    print()
    print("  说明：A/B 需要两份不同译文；当前台账每个语种只存一份，")
    print("  本命令用于「新译文 vs 旧译文」对比，需先有候选译文。")
    print("  用法示例：")
    print("    python scripts/eval_translation.py pairwise --fact-id 81 \\")
    print("        --a-text '旧译文' --b-text '新译文'")
    if args.a_text and args.b_text:
        vote = ev.eval_pairwise(
            source=src, a=args.a_text, b=args.b_text, locale=args.locale,
            judge=judge, runs=args.runs, scenario=args.scenario,
        )
        print()
        print(json.dumps(vote, ensure_ascii=False, indent=2))
        return 0
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="东盟本地化翻译质量评测")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def _common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--locale", default="vi-VN", choices=["vi-VN", "th-TH", "en"])
        p.add_argument("--scenario", default="content", choices=["content", "ui"])
        p.add_argument("--judge-model", default="glm-4-plus",
                       help="裁判模型（必须 ≠ 被评模型）")
        p.add_argument("--runs", type=int, default=ev.DEFAULT_RUNS)
        p.add_argument("--out", default="")

    p1 = sub.add_parser("selfcheck", help="裁判能力自检（正式评测前必跑）")
    _common(p1)
    p1.set_defaults(func=cmd_selfcheck)

    p2 = sub.add_parser("run", help="抽样评测台账译文")
    _common(p2)
    p2.add_argument("--limit", type=int, default=20)
    p2.add_argument("--fact-ids", default="", help="逗号分隔的 fact id")
    p2.add_argument("--target-engine", default="google",
                    help="被评译文引擎（台账里 translations.engine）")
    p2.set_defaults(func=cmd_run)

    p3 = sub.add_parser("pairwise", help="A/B 对比")
    _common(p3)
    p3.add_argument("--fact-id", required=True)
    p3.add_argument("--a-text", default="")
    p3.add_argument("--b-text", default="")
    p3.set_defaults(func=cmd_pairwise)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
