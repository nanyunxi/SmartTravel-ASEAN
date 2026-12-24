"""RAG 灰度期结构化日志汇总（12-24 Task 2）。

输入：应用/评测输出的 jsonl 结构化日志（文件或目录，可多个）。
输出：JSON + Markdown 汇总表，按 route 分组给出灰度观察指标：

- route 分布（rag / rag_fallback；react 无直接日志，标记 not_directly_logged）
- answer_source 分布与 deterministic_share、fallback 率
- guard_issues / intent / confidence 分布
- pipeline_ms / llm_ms 的 p50 / p95
- LLM 失败、timeout 次数与 timeout→deterministic 拼装占比
- user_reask 率（rag_reask / rag_call）
- rag_shadow_diff 汇总（route / guard_issues / fallback / 引用 / pipeline_ms / intent / confidence）

只做离线统计，不读写数据库/Redis。用法：
    python scripts/rag_rollout_report.py --input logs/app.jsonl --json-out out.json --md-out out.md
    python scripts/rag_rollout_report.py --input logs_dir/ --md-out out.md
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

_EVENT_KINDS = ("rag_call", "rag_fast_path", "rag_reask", "rag_shadow_diff",
                "llm_call", "llm_attempt_failed", "rag_generation_llm_failed")


def percentile(values: Iterable[float], p: float) -> float | None:
    """最近秩百分位（nearest-rank）：排序后取 ceil(p/100*n)-1 位置。空列表返回 None。"""
    vals = sorted(float(v) for v in values if v is not None and not _is_nan(v))
    if not vals:
        return None
    n = len(vals)
    if p <= 0:
        return vals[0]
    if p >= 100:
        return vals[-1]
    k = max(1, math.ceil(p / 100.0 * n))
    return vals[min(k, n) - 1]


def _is_nan(v: Any) -> bool:
    try:
        return math.isnan(float(v))
    except Exception:
        return True


def _num(v: Any) -> float | None:
    try:
        if v is None or isinstance(v, bool):
            return None
        f = float(v)
        return None if math.isnan(f) else f
    except Exception:
        return None


def _stats(values: list[float]) -> dict[str, float | int | None]:
    clean = [v for v in values if v is not None]
    if not clean:
        return {"n": 0, "p50": None, "p95": None, "mean": None, "max": None}
    return {
        "n": len(clean),
        "p50": round(percentile(clean, 50), 3),  # type: ignore[arg-type]
        "p95": round(percentile(clean, 95), 3),  # type: ignore[arg-type]
        "mean": round(sum(clean) / len(clean), 3),
        "max": round(max(clean), 3),
    }


def load_events(paths: list[str | Path]) -> tuple[list[dict[str, Any]], list[str]]:
    """读取 jsonl 文件/目录（不递归子目录之外的隐藏文件），跳过坏行并计数。"""
    files: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            files.extend(sorted(x for x in p.iterdir()
                                if x.is_file() and x.suffix in (".jsonl", ".log", ".json")))
        elif p.is_file():
            files.append(p)
    events: list[dict[str, Any]] = []
    bad = 0
    for f in files:
        try:
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    bad += 1
                    continue
                if isinstance(obj, dict):
                    events.append(obj)
        except Exception:
            bad += 1
    return events, [str(f) for f in files] + ([f"bad_lines={bad}"] if bad else [])


def _dist(values: Iterable[Any]) -> dict[str, int]:
    c: Counter = Counter("null" if v is None else str(v) for v in values)
    return dict(sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))


def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 4) if den > 0 else None


def _issues_of(ev: dict[str, Any]) -> list[str]:
    raw = ev.get("guard_issues") or []
    if isinstance(raw, str):
        raw = [raw]
    return [str(x).partition(":")[0] for x in raw if x]


def aggregate(events: list[dict[str, Any]]) -> dict[str, Any]:
    by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ev in events:
        msg = str(ev.get("message") or ev.get("event") or "")
        if msg:
            by_kind[msg].append(ev)

    rag_calls = by_kind.get("rag_call", [])
    fast_paths = by_kind.get("rag_fast_path", [])
    reasks = by_kind.get("rag_reask", [])
    shadows = by_kind.get("rag_shadow_diff", [])
    llm_fails = by_kind.get("llm_attempt_failed", [])

    route_dist: Counter = Counter()
    fb_reasons: Counter = Counter()
    for ev in fast_paths:
        r = str(ev.get("route") or "unknown")
        route_dist[r] += 1
        if r == "rag_fallback":
            fb_reasons[str(ev.get("reason") or "unknown")] += 1
    if not fast_paths:
        # 只有 rag_call 日志时，route=rag 由 rag_call 计数
        route_dist["rag"] = len(rag_calls)

    # ---- route=rag 指标（来自 rag_call）----
    sources = [str(ev.get("answer_source") or "unknown") for ev in rag_calls]
    n = len(rag_calls)
    src_dist = _dist(sources)
    det_n = src_dist.get("deterministic_rag", 0)
    fb_n = src_dist.get("fallback", 0)
    guard_issues: Counter = Counter()
    intents = []
    confs: list[float] = []
    pipe: list[float] = []
    llm: list[float] = []
    timeouts = fails = t2c = 0
    by_locale: dict[str, Counter] = defaultdict(Counter)
    for ev in rag_calls:
        for i in _issues_of(ev):
            guard_issues[i] += 1
        intents.append(ev.get("intent_type"))
        c = _num(ev.get("confidence"))
        if c is not None:
            confs.append(c)
        pm = _num(ev.get("pipeline_ms"))
        if pm is not None:
            pipe.append(pm)
        lm = _num(ev.get("llm_ms"))
        if lm is not None:
            llm.append(lm)
        if ev.get("llm_failed"):
            fails += 1
        if ev.get("llm_timeout"):
            timeouts += 1
        if ev.get("timeout_to_compose") or (ev.get("llm_timeout")
                                            and ev.get("answer_source") == "deterministic_rag"):
            t2c += 1
        loc = str(ev.get("locale") or "unknown")
        by_locale[loc]["calls"] += 1
        if ev.get("answer_source") == "deterministic_rag":
            by_locale[loc]["deterministic_rag"] += 1
        if ev.get("answer_source") == "fallback":
            by_locale[loc]["fallback"] += 1

    rag_block: dict[str, Any] = {
        "calls": n,
        "answer_source": src_dist,
        "deterministic_share": _ratio(det_n, n),
        "fallback_rate": _ratio(fb_n, n),
        "guard_issues": dict(guard_issues),
        "guard_issues_total": int(sum(guard_issues.values())),
        "intent_distribution": _dist(intents),
        "confidence": _stats(confs),
        "pipeline_ms": _stats(pipe),
        "llm_ms": _stats(llm),
        "llm_failed_count": fails,
        "llm_failed_rate": _ratio(fails, n),
        "timeout_count": timeouts,
        "timeout_rate": _ratio(timeouts, n),
        "timeout_to_compose": t2c,
        "timeout_to_compose_share": _ratio(t2c, timeouts),
        "by_locale": {k: dict(v) for k, v in sorted(by_locale.items())},
    }

    # ---- rag_fallback route ----
    fallback_block: dict[str, Any] = {
        "calls": int(route_dist.get("rag_fallback", 0)),
        "reasons": dict(fb_reasons),
    }

    # ---- shadow ----
    shadow_src = [str(ev.get("answer_source") or "unknown") for ev in shadows]
    shadow_guards: Counter = Counter()
    shadow_ints = []
    shadow_confs: list[float] = []
    shadow_pipe: list[float] = []
    shadow_llm: list[float] = []
    for ev in shadows:
        for i in _issues_of(ev):
            shadow_guards[i] += 1
        shadow_ints.append(ev.get("intent_type"))
        for key, bucket in (("confidence", shadow_confs), ("pipeline_ms", shadow_pipe),
                            ("llm_ms", shadow_llm)):
            v = _num(ev.get(key))
            if v is not None:
                bucket.append(v)
    ns = len(shadows)
    shadow_block: dict[str, Any] = {
        "samples": ns,
        "route": _dist(str(ev.get("route") or "shadow") for ev in shadows),
        "answer_source": _dist(shadow_src),
        "fallback_rate": _ratio(sum(1 for ev in shadows if ev.get("fallback")), ns),
        "citation_hit_rate": _ratio(sum(1 for ev in shadows if ev.get("citation_hit")), ns),
        "guard_issues": dict(shadow_guards),
        "intent_distribution": _dist(shadow_ints),
        "confidence": _stats(shadow_confs),
        "pipeline_ms": _stats(shadow_pipe),
        "llm_ms": _stats(shadow_llm),
        "conclusion_match": round(
            sum(float(_num(ev.get("conclusion_match")) or 0) for ev in shadows) / ns, 4
        ) if ns else None,
        "number_conflict_mean": round(
            sum(float(_num(ev.get("number_conflict")) or 0) for ev in shadows) / ns, 3
        ) if ns else None,
    }

    # ---- reask ----
    reask_reasons: Counter = Counter()
    reask_prev_src: Counter = Counter()
    reask_prev_route: Counter = Counter()
    for ev in reasks:
        for r in (ev.get("reasons") or []):
            reask_reasons[str(r).partition(":")[0]] += 1
        reask_prev_src[str(ev.get("prev_answer_source") or "unknown")] += 1
        reask_prev_route[str(ev.get("prev_route") or "unknown")] += 1
    reask_block = {
        "count": len(reasks),
        "rate": _ratio(len(reasks), n),
        "reasons": dict(reask_reasons),
        "by_prev_answer_source": dict(reask_prev_src),
        "by_prev_route": dict(reask_prev_route),
    }

    # ---- llm attempt logs ----
    llm_timeout_logs = sum(1 for ev in llm_fails if ev.get("llm_timeout"))
    llm_block = {
        "attempt_failed": len(llm_fails),
        "attempt_failed_timeout": llm_timeout_logs,
        "retry_count_sum": int(sum(int(_num(ev.get("llm_retry_count")) or 0)
                                   for ev in llm_fails)),
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_events": len(events),
        "event_kinds": _dist(str(ev.get("message") or ev.get("event") or "")
                             for ev in events),
        "route_distribution": {
            "rag": int(route_dist.get("rag", 0)),
            "rag_fallback": int(route_dist.get("rag_fallback", 0)),
            "react": None,
            "note": "react 未直接打点（route 分布仅统计命中快路径判定的日志）；"
                    "对照组可用灰度桶未命中的会话量或 ReAct 入口日志补充",
        },
        "routes": {
            "rag": rag_block,
            "rag_fallback": fallback_block,
            "shadow": shadow_block,
        },
        "reask": reask_block,
        "llm": llm_block,
    }


def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.4g}" if abs(v) < 1e4 else f"{v:.1f}"
    return str(v)


def _kvs(d: Any) -> str:
    if not isinstance(d, dict):
        return _fmt(d)
    return ", ".join(f"{k}={v}" for k, v in d.items()) or "-"


def render_markdown(rep: dict[str, Any], sources: list[str] | None = None) -> str:
    lines: list[str] = ["# RAG 灰度监控汇总", ""]
    lines.append(f"- 生成时间：{rep.get('generated_at')}")
    lines.append(f"- 事件总数：{rep.get('total_events')}")
    if sources:
        lines.append(f"- 输入：{', '.join(sources)}")
    lines.append(f"- 事件类型分布：{_kvs(rep.get('event_kinds'))}")
    lines.append("")

    rd = rep.get("route_distribution", {})
    lines += ["## Route 分布", "", "| route | 次数 |", "|---|---|"]
    for k in ("rag", "rag_fallback", "react"):
        lines.append(f"| {k} | {_fmt(rd.get(k))} |")
    if rd.get("note"):
        lines += ["", f"> {rd['note']}"]
    lines.append("")

    rag = rep.get("routes", {}).get("rag", {})
    lines += ["## route=rag 指标（来自 rag_call）", "", "| 指标 | 值 |", "|---|---|"]
    lines.append(f"| calls | {rag.get('calls')} |")
    lines.append(f"| answer_source 分布 | {_kvs(rag.get('answer_source'))} |")
    lines.append(f"| deterministic_share | {_fmt(rag.get('deterministic_share'))} |")
    lines.append(f"| fallback 率 | {_fmt(rag.get('fallback_rate'))} |")
    lines.append(f"| guard_issues | {_kvs(rag.get('guard_issues'))} |")
    lines.append(f"| intent 分布 | {_kvs(rag.get('intent_distribution'))} |")
    for key in ("confidence", "pipeline_ms", "llm_ms"):
        st = rag.get(key, {})
        lines.append(f"| {key} | n={st.get('n')} p50={_fmt(st.get('p50'))} "
                     f"p95={_fmt(st.get('p95'))} mean={_fmt(st.get('mean'))} "
                     f"max={_fmt(st.get('max'))} |")
    lines.append(f"| LLM 失败 | {rag.get('llm_failed_count')} "
                 f"（{_fmt(rag.get('llm_failed_rate'))}） |")
    lines.append(f"| timeout | {rag.get('timeout_count')} "
                 f"（{_fmt(rag.get('timeout_rate'))}） |")
    lines.append(f"| timeout→deterministic | {rag.get('timeout_to_compose')} "
                 f"（占 timeout {_fmt(rag.get('timeout_to_compose_share'))}） |")
    loc = rag.get("by_locale") or {}
    if loc:
        lines.append(f"| 按语言 | {_kvs({k: v.get('calls') for k, v in loc.items()})} |")
    lines.append("")

    fbk = rep.get("routes", {}).get("rag_fallback", {})
    lines += ["## route=rag_fallback", "",
              f"- calls: {fbk.get('calls')}；reason 分布：{_kvs(fbk.get('reasons'))}", ""]

    rk = rep.get("reask", {})
    lines += ["## 用户重问（rag_reask）", "", "| 指标 | 值 |", "|---|---|"]
    lines.append(f"| 次数 | {rk.get('count')} |")
    lines.append(f"| reask 率（/rag_call） | {_fmt(rk.get('rate'))} |")
    lines.append(f"| 命中原因 | {_kvs(rk.get('reasons'))} |")
    lines.append(f"| 按上次 answer_source | {_kvs(rk.get('by_prev_answer_source'))} |")
    lines.append("")

    sh = rep.get("routes", {}).get("shadow", {})
    lines += ["## 影子对比（rag_shadow_diff）", "", "| 指标 | 值 |", "|---|---|"]
    lines.append(f"| samples | {sh.get('samples')} |")
    lines.append(f"| route | {_kvs(sh.get('route'))} |")
    lines.append(f"| answer_source | {_kvs(sh.get('answer_source'))} |")
    lines.append(f"| fallback 率 | {_fmt(sh.get('fallback_rate'))} |")
    lines.append(f"| citation_hit 率 | {_fmt(sh.get('citation_hit_rate'))} |")
    lines.append(f"| guard_issues | {_kvs(sh.get('guard_issues'))} |")
    lines.append(f"| intent 分布 | {_kvs(sh.get('intent_distribution'))} |")
    for key in ("confidence", "pipeline_ms", "llm_ms"):
        st = sh.get(key, {})
        lines.append(f"| {key} | n={st.get('n')} p50={_fmt(st.get('p50'))} "
                     f"p95={_fmt(st.get('p95'))} |")
    lines.append(f"| conclusion_match 均值 | {_fmt(sh.get('conclusion_match'))} |")
    lines.append(f"| number_conflict 均值 | {_fmt(sh.get('number_conflict_mean'))} |")
    llm = rep.get("llm", {})
    lines += ["", "## LLM attempt（llm_attempt_failed）", "",
              f"- failed={llm.get('attempt_failed')}，其中 timeout={llm.get('attempt_failed_timeout')}，"
              f"retry_count_sum={llm.get('retry_count_sum')}", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="汇总 RAG 灰度结构化日志")
    ap.add_argument("--input", action="append", required=True,
                    help="jsonl 日志文件或目录（可多次传）")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--md-out", default=None)
    args = ap.parse_args(argv)
    events, sources = load_events(args.input)
    rep = aggregate(events)
    rep["sources"] = sources
    md = render_markdown(rep, sources)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(rep, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    if args.md_out:
        Path(args.md_out).write_text(md, encoding="utf-8")
    if not args.json_out and not args.md_out:
        print(md)
    else:
        print(f"events={rep['total_events']} -> json={args.json_out} md={args.md_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
