"""翻译质量评测测试（东盟本地化，GEMBA-MQM）。

覆盖提示词包的**可验证部分**：
- 计分公式（分维度，B/C 不进 Score）；
- verdict 判定（fail / need_human_review / pass）；
- 纪律 3：跑 N 次 + 剔除 >2σ 离群值；
- 纪律 2：裁判模型 ≠ 被评模型；
- 裁判自检（accuracy < 0.8 不可用）；
- JSON 宽松解析（```json 包裹 / 尾随逗号）；
- 提示词组装（四语变量注入、文化细则拼接）。

**不测真实 LLM 调用**：那需要 API key 且不稳定。裁判用假函数注入。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.facts import (
    translation_eval as ev,  # noqa: E402
    translation_eval_prompts as P,  # noqa: E402
)


def _err(cat: str, sev: str, typ: str = "mistranslation") -> dict:
    return {"span": "x", "type": typ, "severity": sev, "category": cat, "explain": ""}


# ---------------- 计分公式 ----------------

def test_score_no_errors() -> None:
    assert ev.score_from_errors([]) == 0


def test_score_critical_in_reference_dimension() -> None:
    """A/D 维度 critical 扣 25。"""
    assert ev.score_from_errors([_err("A", "critical")]) == -25
    assert ev.score_from_errors([_err("D", "critical")]) == -25


def test_score_major_and_minor() -> None:
    assert ev.score_from_errors([_err("A", "major")]) == -5
    assert ev.score_from_errors([_err("A", "minor")]) == -1
    assert ev.score_from_errors([_err("A", "major"), _err("D", "minor")]) == -6


def test_score_floored_at_minus_25() -> None:
    """分数下限 -25，不无限扣。"""
    many = [_err("A", "critical") for _ in range(5)]
    assert ev.score_from_errors(many) == -25


def test_fluency_and_localization_not_in_score() -> None:
    """**核心纪律**：B 流畅性 / C 本地化不进 Score（避免量纲混淆）。"""
    assert ev.score_from_errors([_err("B", "critical")]) == 0
    assert ev.score_from_errors([_err("C", "critical")]) == 0
    assert ev.score_from_errors([_err("B", "major"), _err("C", "major")]) == 0


def test_mixed_categories_only_ref_counted() -> None:
    errors = [_err("A", "major"), _err("B", "critical"), _err("C", "critical")]
    assert ev.score_from_errors(errors) == -5


# ---------------- verdict ----------------

def test_verdict_pass() -> None:
    assert ev.decide_verdict([]) == "pass"
    assert ev.decide_verdict([_err("A", "minor")]) == "pass"


def test_verdict_fail_on_critical() -> None:
    assert ev.decide_verdict([_err("A", "critical")]) == "fail"


def test_verdict_fail_on_two_majors() -> None:
    assert ev.decide_verdict([_err("A", "major"), _err("D", "major")]) == "fail"


def test_verdict_need_human_review_on_localization() -> None:
    """C 本地化 2 个 major → need_human_review（不直接 fail）。"""
    v = ev.decide_verdict([_err("C", "major"), _err("C", "major")])
    assert v == "need_human_review"


def test_verdict_one_localization_major_still_pass() -> None:
    assert ev.decide_verdict([_err("C", "major")]) == "pass"


def test_verdict_fluency_does_not_fail() -> None:
    """B 流畅性再多也不判 fail（无参照维度）。"""
    v = ev.decide_verdict([_err("B", "critical"), _err("B", "major")])
    assert v != "fail"


# ---------------- strict 阈值（2026-12-20 实测引入） ----------------

def test_strict_single_major_fails() -> None:
    """**台账场景**：一条事实只有一两句话，1 个 major 就是硬错。

    实测背景：原规则「major≥2 才 fail」让「票价 60 元→600 元」被判 pass，
    错误被埋掉。strict=True 时 major≥1 即 fail。
    """
    assert ev.decide_verdict([_err("A", "major")], strict=True) == "fail"
    assert ev.decide_verdict([_err("D", "major")], strict=True) == "fail"


def test_lenient_single_major_passes() -> None:
    """提示词包原规则（适合长文本）：major≥2 才 fail。"""
    assert ev.decide_verdict([_err("A", "major")], strict=False) == "pass"
    assert ev.decide_verdict([_err("A", "major"), _err("D", "major")],
                             strict=False) == "fail"


def test_strict_still_needs_two_localization_majors() -> None:
    """C 本地化不受 strict 影响：仍需 2 个才 need_human_review。"""
    assert ev.decide_verdict([_err("C", "major")], strict=True) == "pass"
    assert ev.decide_verdict([_err("C", "major"), _err("C", "major")],
                             strict=True) == "need_human_review"


# ---------------- 未译检测（确定性，补裁判漏判） ----------------

def test_untranslated_identical() -> None:
    """原文原样抄进译文 → 判未译。"""
    assert ev.detect_untranslated("门票 60 元/人", "门票 60 元/人") is True


def test_untranslated_ignores_whitespace() -> None:
    assert ev.detect_untranslated("门票 60 元/人", "门票60元/人") is True


def test_translated_not_flagged() -> None:
    assert ev.detect_untranslated(
        "门票 60 元/人", "Vé vào cửa 60 nhân dân tệ/người ạ.") is False


def test_partial_chinese_kept_flagged() -> None:
    """原文中文片段大段保留（>=60%）→ 判未译。"""
    assert ev.detect_untranslated(
        "开放时间 08:00-17:30", "开放时间 08:00-17:30 (giờ địa phương)") is True


def test_normal_transliteration_not_flagged() -> None:
    """正常音译不算未译（「湘桂线」→ tuyến Hồ Nam-Quảng Tây）。"""
    assert ev.detect_untranslated(
        "湘桂线动车运行约 75 分钟",
        "Tuyến Hồ Nam-Quảng Tây chạy khoảng 75 phút.") is False


def test_untranslated_empty_inputs() -> None:
    assert ev.detect_untranslated("", "abc") is False
    assert ev.detect_untranslated("abc", "") is False


def test_eval_one_flags_untranslated_with_critical() -> None:
    """未译经确定性检查升级为 critical + fail，即使裁判漏判。"""
    judge = _fake_judge_factory('{"errors":[]}')   # 裁判什么都没报
    r = ev.eval_one(source="门票 60 元/人", translation="门票 60 元/人",
                    locale="vi-VN", judge=judge, runs=2, fact_id=9)
    assert r.verdict == "fail"
    assert r.score == -25
    assert "UNTRANSLATED_DETECTED" in r.error
    assert any(e.get("severity") == "critical" for e in r.errors)


# ---------------- 分维度计数 ----------------

def test_dimension_counts() -> None:
    errors = [_err("B", "major"), _err("B", "minor"),
              _err("C", "major"), _err("C", "minor"), _err("A", "critical")]
    d = ev.dimension_counts(errors)
    assert d == {"fluency_major": 1, "fluency_minor": 1,
                 "localization_major": 1, "localization_minor": 1}


def test_dimension_counts_empty() -> None:
    d = ev.dimension_counts([])
    assert all(v == 0 for v in d.values())


# ---------------- 纪律 3：聚合与离群剔除 ----------------

def test_aggregate_small_sample_no_outlier_removal() -> None:
    """样本 <3 不剔除（统计上无意义）。"""
    r = ev.aggregate_scores([-5, -6])
    assert r["kept"] == 2 and r["dropped"] == 0
    assert r["mean"] == pytest.approx(-5.5)


def test_aggregate_removes_outlier() -> None:
    """>2σ 的离群值被剔除。"""
    scores = [-5, -5, -5, -5, -5, -5, -5, -5, -5, -25]
    r = ev.aggregate_scores(scores)
    assert r["n"] == 10
    assert r["dropped"] >= 1, f"应剔除 -25 这个离群值，实际 {r}"
    assert r["mean"] == pytest.approx(-5.0)


def test_aggregate_all_same() -> None:
    r = ev.aggregate_scores([-5] * 10)
    assert r["dropped"] == 0
    assert r["mean"] == pytest.approx(-5.0)


def test_aggregate_empty() -> None:
    r = ev.aggregate_scores([])
    assert r["n"] == 0 and r["mean"] is None


# ---------------- Pairwise 多数投票 ----------------

def test_majority_vote_a() -> None:
    r = ev.majority_vote(["A", "A", "A", "B"])
    assert r["winner"] == "A"


def test_majority_vote_tie() -> None:
    r = ev.majority_vote(["A", "B", "A", "B"])
    assert r["winner"] == "tie"


def test_majority_vote_empty() -> None:
    r = ev.majority_vote([])
    assert r["winner"] is None


def test_majority_vote_ignores_invalid() -> None:
    r = ev.majority_vote(["A", "A", "garbage"])
    assert r["winner"] == "A"


# ---------------- 纪律 2：模型分离 ----------------

def test_model_separation_rejects_same() -> None:
    ok, note = ev.check_model_separation("glm-4-plus", "glm-4-plus")
    assert ok is False
    assert "相同" in note


def test_model_separation_accepts_different_vendor() -> None:
    ok, _ = ev.check_model_separation("glm-4-plus", "google")
    assert ok is True


def test_model_separation_warns_same_family() -> None:
    ok, note = ev.check_model_separation("glm-4-plus", "glm-4-flash")
    assert ok is True, "同系列应放行但提醒"
    assert "偏乐观" in note


def test_model_separation_rejects_empty() -> None:
    ok, _ = ev.check_model_separation("", "google")
    assert ok is False


# ---------------- 裁判自检 ----------------

def test_selfcheck_pass() -> None:
    r = ev.check_selfcheck({"accuracy": 0.9, "can_serve_as_judge": True})
    assert r["can_serve_as_judge"] is True


def test_selfcheck_low_accuracy_rejected() -> None:
    r = ev.check_selfcheck({"accuracy": 0.5, "can_serve_as_judge": True})
    assert r["can_serve_as_judge"] is False, "accuracy<0.8 必须拒绝"


def test_selfcheck_self_declared_false_rejected() -> None:
    r = ev.check_selfcheck({"accuracy": 0.95, "can_serve_as_judge": False})
    assert r["can_serve_as_judge"] is False


def test_selfcheck_missing_accuracy() -> None:
    r = ev.check_selfcheck({"can_serve_as_judge": True})
    assert r["can_serve_as_judge"] is False


# ---------------- JSON 宽松解析 ----------------

def test_parse_json_plain() -> None:
    assert ev.parse_json('{"a":1}') == {"a": 1}


def test_parse_json_fenced() -> None:
    raw = '```json\n{"score": -5}\n```'
    assert ev.parse_json(raw) == {"score": -5}


def test_parse_json_with_prose() -> None:
    raw = '好的，结果如下：{"winner":"A"} 以上。'
    assert ev.parse_json(raw) == {"winner": "A"}


def test_parse_json_trailing_comma() -> None:
    assert ev.parse_json('{"a":1,}') == {"a": 1}


def test_parse_json_garbage() -> None:
    assert ev.parse_json("完全不是 JSON") is None


def test_parse_json_empty() -> None:
    assert ev.parse_json("") is None


# ---------------- eval_one 端到端（假裁判） ----------------

def _fake_judge_factory(payload: str, fail_times: int = 0):
    state = {"n": 0}

    def _judge(_prompt: str) -> str:
        state["n"] += 1
        if state["n"] <= fail_times:
            return "坏输出"
        return payload

    return _judge


def test_eval_one_all_pass() -> None:
    judge = _fake_judge_factory('{"errors":[],"verdict":"pass"}')
    r = ev.eval_one(source="门票 60 元", translation="Vé 60 tệ",
                    locale="vi-VN", judge=judge, runs=3, fact_id=1)
    assert r.score == 0
    assert r.verdict == "pass"
    assert len(r.runs) == 3


def test_eval_one_with_critical() -> None:
    payload = ('{"errors":[{"span":"60 đô","type":"mistranslation",'
               '"severity":"critical","category":"A","explain":"币种错"}]}')
    judge = _fake_judge_factory(payload)
    r = ev.eval_one(source="60 元", translation="60 đô", locale="vi-VN",
                    judge=judge, runs=3)
    assert r.score == -25
    assert r.verdict == "fail"


def test_eval_one_all_runs_fail() -> None:
    def _boom(_p: str) -> str:
        raise RuntimeError("judge down")

    r = ev.eval_one(source="x", translation="y", locale="vi-VN",
                    judge=_boom, runs=3)
    assert r.score is None
    assert r.error == "ALL_JUDGE_RUNS_FAILED"


def test_eval_one_partial_parse_fail() -> None:
    judge = _fake_judge_factory('{"errors":[]}', fail_times=1)
    r = ev.eval_one(source="x", translation="y", locale="vi-VN",
                    judge=judge, runs=3)
    assert "PARTIAL_PARSE_FAIL" in r.error


def test_eval_one_ignores_model_self_reported_score() -> None:
    """**关键**：以本地公式重算，不信模型自报 score（防口径漂移）。"""
    payload = '{"errors":[],"score":-99,"verdict":"fail"}'
    judge = _fake_judge_factory(payload)
    r = ev.eval_one(source="x", translation="y", locale="vi-VN",
                    judge=judge, runs=2)
    assert r.score == 0, "无错误应为 0 分，不能采信模型自报的 -99"
    assert r.verdict == "pass"


# ---------------- 提示词组装 ----------------

def test_gemba_prompt_has_all_placeholders_filled() -> None:
    p = P.build_gemba_prompt(source="门票 60 元", translation="Vé 60 tệ",
                             locale="vi-VN", scenario="content")
    assert "门票 60 元" in p
    assert "Vé 60 tệ" in p
    assert "{source}" not in p
    assert "{target_lang}" not in p
    assert "越南语" in p


def test_gemba_prompt_includes_cultural_rules() -> None:
    p = P.build_gemba_prompt(source="x", translation="y", locale="vi-VN")
    assert "文化适配细则" in p
    assert "tao / mày" in p
    assert "ạ" in p


def test_gemba_prompt_thai_rules() -> None:
    p = P.build_gemba_prompt(source="x", translation="y", locale="th-TH")
    assert "泰语" in p
    assert "ครับ" in p


def test_gemba_prompt_scenario_injected() -> None:
    p = P.build_gemba_prompt(source="x", translation="y", locale="vi-VN",
                             scenario="ui")
    assert "按钮/提示文案" in p


def test_pairwise_prompt() -> None:
    p = P.build_pairwise_prompt(source="x", a="AAA", b="BBB", locale="vi-VN")
    assert "AAA" in p and "BBB" in p
    assert "winner" in p


def test_selfcheck_prompt_contains_golden() -> None:
    samples = [P.GoldenSample(src="原文1", ref="标准1", bad="错误1",
                              error_type="数字错")]
    p = P.build_selfcheck_prompt(samples, locale="vi-VN")
    assert "原文1" in p and "标准1" in p and "错误1" in p
    assert "数字错" in p


def test_discipline_has_three_rules() -> None:
    assert len(P.EVAL_DISCIPLINE) == 3
    joined = " ".join(P.EVAL_DISCIPLINE)
    assert "temperature=0" in joined
    assert "裁判模型" in joined
    assert "10 次" in joined or "2σ" in joined


# ---------------- 汇总 ----------------

def test_summarize() -> None:
    r1 = ev.EvalResult(fact_id=1, score=0, verdict="pass")
    r2 = ev.EvalResult(fact_id=2, score=-25, verdict="fail")
    r3 = ev.EvalResult(fact_id=3, score=-5, verdict="pass",
                       dimension_counts={"fluency_major": 1})
    s = ev.summarize([r1, r2, r3])
    assert s["n"] == 3 and s["scored"] == 3
    assert s["verdicts"]["fail"] == 1
    assert 2 in s["failed"]
    assert s["dimension_totals"]["fluency_major"] == 1


def test_summarize_all_failed_runs() -> None:
    s = ev.summarize([ev.EvalResult(fact_id=1, error="X")])
    assert s["scored"] == 0
