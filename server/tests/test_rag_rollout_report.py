"""12-24 Task 2：灰度汇总脚本 rag_rollout_report.py 的合成日志测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.rag_rollout_report import aggregate, load_events, main, percentile, render_markdown  # noqa: E402


def test_percentile_known_values() -> None:
    vals = list(range(1, 101))
    assert percentile(vals, 50) == 50
    assert percentile(vals, 95) == 95
    assert percentile(vals, 100) == 100
    assert percentile([10, 20, 30, 40], 50) == 20
    assert percentile([10, 20, 30, 40], 95) == 40
    assert percentile([], 95) is None


def _rag_call(**kw):
    base = {"message": "rag_call", "route": "rag", "answer_source": "rag",
            "fallback": False, "intent_type": "可回答", "confidence": 0.9,
            "guard_issues": [], "pipeline_ms": 80.0, "llm_ms": 1000.0,
            "locale": "zh-CN", "llm_failed": False, "llm_timeout": False,
            "llm_error_kind": None, "timeout_to_compose": False}
    base.update(kw)
    return base


def test_aggregate_metrics_and_shadow() -> None:
    events = [
        _rag_call(pipeline_ms=80, llm_ms=900),
        _rag_call(pipeline_ms=100, llm_ms=1200),
        _rag_call(answer_source="deterministic_rag", pipeline_ms=70, llm_ms=15000,
                  llm_failed=True, llm_timeout=True, timeout_to_compose=True,
                  guard_issues=["LLM 调用失败"]),
        _rag_call(answer_source="fallback", pipeline_ms=50, llm_ms=0,
                  guard_issues=["out_of_scope_entity"]),
        {"message": "rag_fast_path", "route": "rag", "latency_ms": 200},
        {"message": "rag_fast_path", "route": "rag"},
        {"message": "rag_fast_path", "route": "rag_fallback", "reason": "fallback"},
        {"message": "rag_reask", "prev_route": "rag", "prev_answer_source": "rag",
         "reasons": ["phrase:没懂"], "lang": "zh-CN", "latency": 12.3},
        {"message": "rag_shadow_diff", "route": "shadow", "fallback": False,
         "answer_source": "rag", "citation_hit": True, "intent_type": "可回答",
         "confidence": 0.85, "guard_issues": [], "pipeline_ms": 90,
         "llm_ms": 1100, "conclusion_match": 0.5, "number_conflict": 1},
        {"message": "rag_shadow_diff", "route": "shadow", "fallback": True,
         "answer_source": "fallback", "citation_hit": False,
         "intent_type": "信息不足", "confidence": 0.0,
         "guard_issues": ["out_of_scope_entity"], "pipeline_ms": 40,
         "llm_ms": 0, "conclusion_match": 0.0, "number_conflict": 0},
        {"message": "llm_attempt_failed", "llm_timeout": True, "llm_retry_count": 2},
    ]
    rep = aggregate(events)
    rd = rep["route_distribution"]
    assert rd["rag"] == 2 and rd["rag_fallback"] == 1 and rd["react"] is None
    rag = rep["routes"]["rag"]
    assert rag["calls"] == 4
    assert rag["answer_source"] == {"rag": 2, "deterministic_rag": 1, "fallback": 1}
    assert rag["deterministic_share"] == 0.25
    assert rag["fallback_rate"] == 0.25
    assert rag["timeout_count"] == 1
    assert rag["timeout_to_compose"] == 1
    assert rag["timeout_to_compose_share"] == 1.0
    assert rag["guard_issues"] == {"LLM 调用失败": 1, "out_of_scope_entity": 1}
    assert rag["pipeline_ms"]["n"] == 4
    assert rag["pipeline_ms"]["p50"] == 70.0 or rag["pipeline_ms"]["p50"] == 80.0
    assert rag["llm_ms"]["p50"] is not None
    assert rag["confidence"]["p50"] == 0.9

    fb = rep["routes"]["rag_fallback"]
    assert fb["calls"] == 1 and fb["reasons"] == {"fallback": 1}

    rk = rep["reask"]
    assert rk["count"] == 1 and rk["rate"] == 0.25
    assert rk["reasons"] == {"phrase": 1}

    sh = rep["routes"]["shadow"]
    assert sh["samples"] == 2
    assert sh["fallback_rate"] == 0.5
    assert sh["citation_hit_rate"] == 0.5
    assert sh["guard_issues"] == {"out_of_scope_entity": 1}
    assert sh["pipeline_ms"]["p50"] == 40.0
    assert sh["llm_ms"]["p95"] == 1100.0
    assert sh["intent_distribution"] == {"可回答": 1, "信息不足": 1}
    assert sh["confidence"]["n"] == 2

    assert rep["llm"]["attempt_failed"] == 1
    assert rep["llm"]["attempt_failed_timeout"] == 1
    assert rep["llm"]["retry_count_sum"] == 2

    md = render_markdown(rep, ["synthetic"])
    assert "deterministic_share" in md and "route=rag_fallback" in md
    assert "用户重问" in md and "影子对比" in md


def _scratch():
    d = ROOT / ".tmp_test_rag_report"
    d.mkdir(exist_ok=True)
    return d


def _cleanup(d: Path, names: list[str]) -> None:
    for name in names:
        try:
            (d / name).unlink()
        except FileNotFoundError:
            pass
    try:
        d.rmdir()
    except OSError:
        pass


def test_load_events_skips_bad_lines_and_cli_roundtrip(capsys) -> None:
    tmp_path = _scratch()
    names = ["app.jsonl", "rep.json", "rep.md"]
    try:
        p = tmp_path / "app.jsonl"
        lines = [
            json.dumps(_rag_call(pipeline_ms=90)),
            "not-json-at-all",
            "",
            json.dumps(_rag_call(answer_source="deterministic_rag", llm_timeout=True,
                                 timeout_to_compose=True)),
            "{bad json",
        ]
        p.write_text("\n".join(lines), encoding="utf-8")
        events, sources = load_events([tmp_path])
        assert len(events) == 2
        assert any("bad_lines=" in s for s in sources)

        out_json = tmp_path / "rep.json"
        out_md = tmp_path / "rep.md"
        rc = main(["--input", str(tmp_path), "--json-out", str(out_json),
                   "--md-out", str(out_md)])
        assert rc == 0
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        assert rep["routes"]["rag"]["calls"] == 2
        assert rep["routes"]["rag"]["deterministic_share"] == 0.5
        assert "deterministic_share" in out_md.read_text(encoding="utf-8")
        assert "events=2" in capsys.readouterr().out
    finally:
        _cleanup(tmp_path, names)


def test_empty_input_is_safe() -> None:
    rep = aggregate([])
    assert rep["routes"]["rag"]["calls"] == 0
    assert rep["routes"]["rag"]["deterministic_share"] is None
    assert rep["reask"]["rate"] is None
    assert "RAG 灰度监控汇总" in render_markdown(rep)
