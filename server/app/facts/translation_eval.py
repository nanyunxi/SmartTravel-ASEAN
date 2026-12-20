"""翻译质量评测服务：跑裁判 → 解析 → 聚合 → 出结论。

对应提示词包的三条纪律
----------------------
1. `temperature=0`：`run_judge` 显式传；
2. **裁判模型 ≠ 被评模型**：`check_model_separation` 在评测前校验；
3. **跑 N 次（默认 10）剔除 >2σ 离群值**：`aggregate_scores` / `majority_vote`。

设计要点
--------
- **不写业务表**：评测结果只进 `eval_runs.metrics`（复用既有表）或脚本报告，
  不污染 `fact_records.translations`——翻译质量差要人工确认后才改台账；
- **JSON 解析容错**：模型可能包 ```json 或加解释文字，`_parse_json` 做宽松解析；
- **失败不静默**：裁判输出不合规时返回 `error` 字段，由调用方决定重试或跳过。
"""
from __future__ import annotations

import json
import logging
import re
import statistics
from dataclasses import dataclass, field
from typing import Any, Callable

from app.facts import translation_eval_prompts as P

logger = logging.getLogger("zhiyou.facts.translation_eval")

#: 默认重复次数（纪律 3）
DEFAULT_RUNS = 10
#: 离群值阈值（超过 μ±2σ 剔除）
OUTLIER_SIGMA = 2.0
#: 裁判自检通过线
SELFCHECK_PASS = 0.8

#: 严重度扣分（提示词包定义）
PENALTY = {"critical": 25, "major": 5, "minor": 1}
#: 分数下限
SCORE_FLOOR = -25


# ---------------------------------------------------------------- JSON 解析

_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)
_JSON_OBJ = re.compile(r"\{.*\}", re.S)


def parse_json(raw: str) -> dict[str, Any] | None:
    """从模型输出里宽松提取 JSON。

    模型常见问题：包 ```json 代码块、前后加解释、结尾多逗号。
    解析失败返回 None（调用方按 error 处理，不静默当 0 分）。
    """
    if not raw:
        return None
    text = raw.strip()
    # 1) ```json ... ```
    m = _JSON_BLOCK.search(text)
    if m:
        text = m.group(1)
    else:
        # 2) 裸 JSON 对象
        m = _JSON_OBJ.search(text)
        if m:
            text = m.group(0)
    # 3) 去掉尾随逗号
    text = re.sub(r",\s*([}\]])", r"\1", text)
    try:
        out = json.loads(text)
        return out if isinstance(out, dict) else None
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------- 计分

def detect_untranslated(source: str, translation: str) -> bool:
    """检测「该译而未译」：中文原文被大段原样保留在译文里。

    **为什么需要确定性检查**：实测 glm-4-flash 对「原文原样抄进译文」
    **抓不到**（7 条用例里它是唯一漏判的）。裁判看两句一样，容易认为"没问题"。
    这是纯字符串比对能 100% 判准的，不该交给模型。

    判据（任一命中）：
    1. 译文与原文**完全相同**（去掉空白后）；
    2. 原文里的 CJK **连续片段**（>=3 字）有 >=60% 出现在译文中——
       说明中文被整段保留，不是正常音译。

    为什么不用「译文 CJK 占比」：实测「门票 60 元/人」的 CJK 占比只有 0.44
    （数字和符号占多数），用占比会漏判。比对"原文片段被保留多少"才准。
    """
    src = (source or "").strip()
    tr = (translation or "").strip()
    if not src or not tr:
        return False
    # 1) 完全相同
    if re.sub(r"\s+", "", src) == re.sub(r"\s+", "", tr):
        return True
    # 2) 原文的中文片段被大段保留
    segments = [m.group(0) for m in re.finditer(r"[\u4e00-\u9fff]{3,}", src)]
    if not segments:
        return False
    kept = sum(1 for seg in segments if seg in tr)
    return kept / len(segments) >= 0.6


def score_from_errors(errors: list[dict[str, Any]]) -> int:
    """按提示词包公式算分：`max(-25, -25×N_critical - 5×N_major - 1×N_minor)`。

    **只统计有参照维度（A 准确性 + D 忠实度）**——B 流畅性 / C 本地化
    单独报数，不计入 Score（提示词包明确要求，避免量纲混淆）。
    """
    n = {"critical": 0, "major": 0, "minor": 0}
    for e in errors or []:
        if str(e.get("category") or "").upper() not in ("A", "D"):
            continue
        sev = str(e.get("severity") or "").lower()
        if sev in n:
            n[sev] += 1
    raw = -(PENALTY["critical"] * n["critical"]
            + PENALTY["major"] * n["major"]
            + PENALTY["minor"] * n["minor"])
    return max(SCORE_FLOOR, raw)


def decide_verdict(errors: list[dict[str, Any]], *, strict: bool = True) -> str:
    """按规则判 verdict。

    **两种阈值（2026-12-20 实测后引入 strict）**

    提示词包原文规则是「有参照维度 critical>0 或 **major≥2** → fail」。
    但实测发现它与台账场景不匹配：**台账一条事实往往只有一两句话**
    （如「门票 60 元/人」），「60 元写成 600 元」这种硬错只算 1 个 major，
    按原规则会被判 `pass`——错误被埋掉，人工不看 errors 列表就发现不了。

    实测证据（glm-4-flash 裁判）：7 条用例里 4 条真错（数字/城市/时间/未译）
    都被原规则判成 pass，尽管裁判的 `explain` 已明确写出错在哪。

    Args:
        strict: `True`（默认，台账场景）→ 有参照维度 major≥1 即 fail；
                `False`（提示词包原规则，适合长文本）→ major≥2 才 fail。

    Returns:
        `pass` / `fail` / `need_human_review`。
    """
    ref = {"critical": 0, "major": 0}
    loc_major = 0
    for e in errors or []:
        cat = str(e.get("category") or "").upper()
        sev = str(e.get("severity") or "").lower()
        if cat in ("A", "D") and sev in ref:
            ref[sev] += 1
        elif cat == "C" and sev == "major":
            loc_major += 1
    major_threshold = 1 if strict else 2
    if ref["critical"] > 0 or ref["major"] >= major_threshold:
        return "fail"
    if loc_major >= 2:
        return "need_human_review"
    return "pass"


def dimension_counts(errors: list[dict[str, Any]]) -> dict[str, int]:
    """无参照维度的分项计数（单独报数，不进 Score）。"""
    out = {"fluency_major": 0, "fluency_minor": 0,
           "localization_major": 0, "localization_minor": 0}
    for e in errors or []:
        cat = str(e.get("category") or "").upper()
        sev = str(e.get("severity") or "").lower()
        if cat == "B" and sev in ("major", "minor"):
            out[f"fluency_{sev}"] += 1
        elif cat == "C" and sev in ("major", "minor"):
            out[f"localization_{sev}"] += 1
    return out


# ---------------------------------------------------------------- 聚合

def aggregate_scores(scores: list[int], *, sigma: float = OUTLIER_SIGMA) -> dict[str, Any]:
    """多次运行的分数聚合：剔除 >2σ 离群值后取均值。

    纪律 3 的实现。样本 < 3 时不做剔除（统计上无意义），直接均值。
    """
    vals = [float(s) for s in scores if s is not None]
    if not vals:
        return {"n": 0, "mean": None, "median": None,
                "kept": 0, "dropped": 0, "stdev": None}
    if len(vals) < 3:
        return {"n": len(vals), "mean": round(statistics.mean(vals), 2),
                "median": round(statistics.median(vals), 2),
                "kept": len(vals), "dropped": 0,
                "stdev": round(statistics.stdev(vals), 2) if len(vals) > 1 else 0.0}
    mu = statistics.mean(vals)
    sd = statistics.stdev(vals)
    if sd == 0:
        kept = vals
    else:
        kept = [v for v in vals if abs(v - mu) <= sigma * sd]
        if not kept:                 # 极端情况：全被判为离群 → 退回全量
            kept = vals
    return {
        "n": len(vals),
        "mean": round(statistics.mean(kept), 2),
        "median": round(statistics.median(kept), 2),
        "kept": len(kept),
        "dropped": len(vals) - len(kept),
        "stdev": round(sd, 2),
    }


def majority_vote(winners: list[str]) -> dict[str, Any]:
    """Pairwise 多数投票（纪律 3 对 Pairwise 的口径）。

    平票（A 与 B 数量相同且多于 tie）返回 `tie`——不强行选一个。
    """
    vals = [w for w in winners if w in ("A", "B", "tie")]
    if not vals:
        return {"winner": None, "votes": {}, "n": 0}
    counts: dict[str, int] = {}
    for w in vals:
        counts[w] = counts.get(w, 0) + 1
    top = max(counts.values())
    leaders = [k for k, v in counts.items() if v == top]
    winner = leaders[0] if len(leaders) == 1 else "tie"
    return {"winner": winner, "votes": counts, "n": len(vals)}


# ---------------------------------------------------------------- 裁判调用

#: 裁判调用签名：(prompt) -> 原始文本
JudgeFn = Callable[[str], str]


@dataclass
class EvalResult:
    """单条译文的评测结果。"""

    fact_id: int | None = None
    locale: str = ""
    source: str = ""
    translation: str = ""
    score: int | None = None
    verdict: str = ""
    errors: list[dict[str, Any]] = field(default_factory=list)
    dimension_counts: dict[str, int] = field(default_factory=dict)
    runs: list[int] = field(default_factory=list)
    aggregate: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id, "locale": self.locale,
            "source": self.source[:200], "translation": self.translation[:200],
            "score": self.score, "verdict": self.verdict,
            "errors": self.errors[:10], "error_count": len(self.errors),
            "dimension_counts": self.dimension_counts,
            "runs": self.runs, "aggregate": self.aggregate,
            "error": self.error,
        }


def eval_one(
    *, source: str, translation: str, locale: str,
    judge: JudgeFn, runs: int = DEFAULT_RUNS,
    scenario: str = "content", context: str = "",
    fact_id: int | None = None, strict: bool = True,
) -> EvalResult:
    """评测一条译文：跑 N 次裁判 → 解析 → 剔除离群 → 聚合。

    Args:
        judge: 裁判调用函数（`prompt -> 原始文本`）。**必须是独立模型**，
            见 `check_model_separation`。
        runs: 重复次数，默认 10（纪律 3）。
        strict: verdict 阈值。`True`（默认）→ 有参照维度 major≥1 即 fail，
            适合台账这类"一条事实一两句话"的场景；`False` → 提示词包原规则
            major≥2，适合长文本。
    """
    res = EvalResult(fact_id=fact_id, locale=locale,
                     source=source, translation=translation)
    prompt = P.build_gemba_prompt(
        source=source, translation=translation, locale=locale,
        scenario=scenario, context=context,
    )
    scores: list[int] = []
    last_errors: list[dict[str, Any]] = []
    last_dims: dict[str, int] = {}
    parse_fail = 0

    for _ in range(max(1, runs)):
        try:
            raw = judge(prompt)
        except Exception as exc:
            parse_fail += 1
            logger.warning("judge_call_failed", extra={"extra_fields": {"err": str(exc)}})
            continue
        data = parse_json(raw)
        if data is None:
            parse_fail += 1
            continue
        errors = data.get("errors") or []
        if not isinstance(errors, list):
            errors = []
        # 以本地公式重算，不信任模型自报的 score（防口径漂移）
        s = score_from_errors(errors)
        scores.append(s)
        last_errors = errors
        last_dims = dimension_counts(errors)

    if not scores:
        res.error = "ALL_JUDGE_RUNS_FAILED"
        return res

    agg = aggregate_scores(scores)
    res.runs = scores
    res.aggregate = agg
    res.score = int(round(agg["mean"])) if agg["mean"] is not None else None
    res.errors = last_errors
    res.dimension_counts = last_dims
    res.verdict = decide_verdict(last_errors, strict=strict)

    # 确定性补充检查：「该译而未译」裁判常漏判（实测 glm-4-flash 唯一漏项）。
    # 纯字符统计能 100% 判准，不该交给模型。
    if detect_untranslated(source, translation):
        res.errors = [
            {"span": translation[:40], "type": "omission", "severity": "critical",
             "category": "A", "explain": "译文未翻译（中文原文被原样保留）"},
            *last_errors,
        ]
        res.score = min(res.score if res.score is not None else 0, -25)
        res.verdict = "fail"
        res.error = (res.error + ";" if res.error else "") + "UNTRANSLATED_DETECTED"

    if parse_fail:
        res.error = (res.error + ";" if res.error else "") + f"PARTIAL_PARSE_FAIL({parse_fail}/{runs})"
    return res


def eval_pairwise(
    *, source: str, a: str, b: str, locale: str,
    judge: JudgeFn, runs: int = DEFAULT_RUNS,
    scenario: str = "content", context: str = "",
) -> dict[str, Any]:
    """A/B 对比评测：跑 N 次 → 多数投票。"""
    prompt = P.build_pairwise_prompt(
        source=source, a=a, b=b, locale=locale,
        scenario=scenario, context=context,
    )
    winners: list[str] = []
    reasons: list[str] = []
    for _ in range(max(1, runs)):
        try:
            raw = judge(prompt)
        except Exception:
            continue
        data = parse_json(raw)
        if data is None:
            continue
        w = str(data.get("winner") or "").strip()
        if w in ("A", "B", "tie"):
            winners.append(w)
        if data.get("reason"):
            reasons.append(str(data["reason"])[:200])
    vote = majority_vote(winners)
    vote["reasons"] = reasons[:3]
    return vote


def check_selfcheck(data: dict[str, Any]) -> dict[str, Any]:
    """解析裁判自检结果，判断能否担任裁判。

    `accuracy < 0.8` 或 `can_serve_as_judge != true` → 不可用。
    """
    acc = data.get("accuracy")
    try:
        acc_f = float(acc) if acc is not None else 0.0
    except (TypeError, ValueError):
        acc_f = 0.0
    can = bool(data.get("can_serve_as_judge")) and acc_f >= SELFCHECK_PASS
    return {"accuracy": acc_f, "can_serve_as_judge": can,
            "checks": data.get("checks") or []}


# ---------------------------------------------------------------- 纪律校验

def check_model_separation(judge_model: str, target_model: str) -> tuple[bool, str]:
    """纪律 2：裁判模型 ≠ 被评模型（自评虚高约 10%）。

    Returns:
        `(ok, 说明)`。ok=False 时调用方**不应**继续评测。
    """
    if not judge_model or not target_model:
        return False, "裁判或被评模型未指定"
    j = judge_model.strip().lower()
    t = target_model.strip().lower()
    if j == t:
        return False, f"裁判与被评模型相同（{judge_model}），自评虚高约 10%，不可用于验收"
    # 同系列不同版本仍可能高度相关，给出提醒但不阻断
    jfam = j.split("-")[0].split("/")[0]
    tfam = t.split("-")[0].split("/")[0]
    if jfam == tfam:
        return True, f"裁判与被评同属 {jfam} 系列，结果可能偏乐观，建议换厂商"
    return True, ""


def summarize(results: list[EvalResult]) -> dict[str, Any]:
    """汇总一批评测结果（给报告用）。"""
    ok = [r for r in results if r.score is not None]
    if not ok:
        return {"n": len(results), "scored": 0}
    scores = [r.score for r in ok if r.score is not None]
    verdicts: dict[str, int] = {}
    for r in ok:
        verdicts[r.verdict] = verdicts.get(r.verdict, 0) + 1
    dims: dict[str, int] = {}
    for r in ok:
        for k, v in (r.dimension_counts or {}).items():
            dims[k] = dims.get(k, 0) + int(v)
    return {
        "n": len(results),
        "scored": len(ok),
        "mean_score": round(statistics.mean(scores), 2),
        "median_score": round(statistics.median(scores), 2),
        "min_score": min(scores),
        "max_score": max(scores),
        "verdicts": verdicts,
        "dimension_totals": dims,
        "failed": [r.fact_id for r in ok if r.verdict == "fail"][:20],
        "need_human": [r.fact_id for r in ok if r.verdict == "need_human_review"][:20],
    }
