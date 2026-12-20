"""翻译质量评测提示词（东盟本地化，GEMBA-MQM + 文化适配）。

来源：`东盟本地化翻译评测提示词包.md`（用户提供，已针对旅游服务场景定制）。

四份提示词
----------
1. `JUDGE_SELFCHECK`  裁判能力自检 —— **正式评测前必须先跑**，accuracy ≥ 0.8 才可用；
2. `GEMBA_MQM`        主评估器（分维度计分，避免量纲混淆）；
3. `CULTURAL_RULES`   文化适配细则（越南语/泰语人称、敬语、语域）；
4. `PAIRWISE`         A/B 对比版（推荐作为主评测）。

三条必守纪律（写进 `EVAL_DISCIPLINE`）
--------------------------------------
1. `temperature=0`；
2. **裁判模型 ≠ 被评模型**（自评虚高约 10%）；
3. 跑 10 次，剔除 >2σ 离群值再聚合（Pairwise 用多数投票）。

为什么单独成模块
----------------
提示词是**评测标准的唯一来源**，改动会影响历史结果可比性。单独成文件便于
审阅与版本化，也方便 `scripts/eval_translation.py` 直接引用。
"""
from __future__ import annotations

from dataclasses import dataclass

#: 目标语言的母语者描述（填进提示词的 {target_lang} / {target_country}）
LOCALE_PROFILE: dict[str, dict[str, str]] = {
    "vi-VN": {"lang": "越南语", "country": "越南", "code": "vi-VN"},
    "th-TH": {"lang": "泰语", "country": "泰国", "code": "th-TH"},
    "en": {"lang": "英语", "country": "英语国家", "code": "en"},
}

#: 场景说明
SCENARIO_DESC: dict[str, str] = {
    "content": "景点事实/行程解释",
    "ui": "按钮/提示文案",
}

#: 三条必守纪律
EVAL_DISCIPLINE: tuple[str, ...] = (
    "temperature=0",
    "裁判模型 ≠ 被评模型（自评虚高约 10%）",
    "跑 10 次，剔除 >2σ 离群值，再聚合（Pairwise 用多数投票）",
)


# ---------------------------------------------------------------- 1. 裁判自检

JUDGE_SELFCHECK = """你是东盟本地化翻译质量评估的质检员。你的母语是 {target_lang}，在 {target_country} 从事旅游本地化 10 年以上。

【任务】
我会给你若干条"中文原文 + 标准译文"和"故意制造错误的译文"。你要判断你能否正确识别错误。

【输入】
目标语言：{target_lang}（vi-VN 或 th-TH）
应用场景：{scenario}（content=景点事实/行程解释，或 ui=按钮/提示文案）
黄金样本：
{golden_samples}

【要求】
1. 逐条判断干扰译文的已知错误类型是否成立，回答 成立/不成立；
2. 指出你判断该错误的依据（哪个词/哪句话）；
3. 若你对某条语言现象不确定，明确回答"不确定"，不要猜。

【输出】严格 JSON：
{{"checks":[{{"id":1,"verdict":"成立|不成立|不确定","evidence":"..."}}],"accuracy":0.0,"can_serve_as_judge":true}}

【纪律】
- temperature=0；
- accuracy 低于 0.8 时 can_serve_as_judge 必须为 false；
- 不确定就写不确定，不猜。
"""


# ---------------------------------------------------------------- 2. 主评估器

GEMBA_MQM = """你是东盟本地化翻译质量评估专家。你的母语是 {target_lang}，在 {target_country} 从事旅游本地化 10 年以上。

【输入】
中文原文：{source}
RAG 参考上下文：{context}
待评译文：{translation}
场景：{scenario}（content=景点事实/行程解释，ui=按钮/提示文案）

【最重要的前提——先读这条】
待评译文是**{target_lang}**，用{target_lang}表达是**正确的**。
判定"不准确"的唯一标准是**信息是否对**，不是"用词像不像中文或英文"。

以下情况**不是错误，不要报**：
- 译文用{target_lang}表达中文概念（如「高铁」→ tàu cao tốc），这是**正确翻译**；
- 专有名词音译（如「湘桂线」→ tuyến Hồ Nam-Quảng Tây），只要指向同一事物就算对；
- 数字单位本地化（如「60 元」→ 60 nhân dân tệ），保留原币种即可；
- 语序、句式与中文不同——{target_lang}有自己语序。

以下情况**才是错误**：
- 数字/时间/票价/日期与原文不一致（60 元写成 600 元、08:00 写成 10:00）；
- 信息增删（原文没说的加了，或原文说的漏了）；
- 专有名词指向了**另一个地方**（「柳州」译成 Hà Nội 这类跨城市错误）；
- 把中文原样抄进译文（该译而未译）。

**不要**用「应该翻译成 XX 英文词」作为判错理由——那不是{target_lang}译文的要求。

【强制四步】
第一步 逐句对齐：把原文与译文按语义单位对齐，列出对齐关系。
第二步 错误标注：标出译文中的错误，span 必须精确匹配译文原文，不得改写或扩写。
第三步 错误分类：
  A 准确性（有参照）：mistranslation / omission / addition / hallucination / terminology
  B 流畅性（无参照）：grammar / spelling / punctuation / register
  C 本地化（无参照）：pronoun_error / particle_error / literal_translation / cultural_mismatch / unnatural_expression
  D 忠实度（有参照）：unsupported / contradicted
第四步 严重度：critical / major / minor。

【计数与计分——分维度，不混算】
有参照维度（A 准确性 + D 忠实度）计入总分：
  Score = max(-25, -25×N_critical - 5×N_major - 1×N_minor)
无参照维度（B 流畅性 + C 本地化）单独报数，不计入 Score：
  fluency_major / fluency_minor / localization_major / localization_minor
判定：
  - 有参照维度 critical>0 或 major≥2 → fail
  - 无参照维度 localization_major≥2 → 标记 need_human_review（不直接 fail）

【场景专属硬规则：以下命中即 critical】
- 价格、开放时间、门票、日期、坐标、签证/安全数字与原文或 RAG 上下文不一致；
- 泰国：摸头、佛像、王室、僧侣相关表达不敬；
- 越南：白花用于欢迎/庆祝语境；
- 文化禁忌词误译。

【输出】严格 JSON：
{{
  "alignment": [{{"src":"...","tgt":"..."}}],
  "errors": [{{"span":"...","type":"...","severity":"...","category":"A|B|C|D","explain":"..."}}],
  "error_count": {{"A":0,"B":0,"C":0,"D":0}},
  "score": 0,
  "verdict": "pass|fail|need_human_review",
  "dimension_counts": {{"fluency_major":0,"fluency_minor":0,"localization_major":0,"localization_minor":0}},
  "summary": "..."
}}

【纪律】
- temperature=0；
- 不编造错误，span 必须精确匹配译文；
- 不评文采，不因译文长短扣分；
- 无参照维度（B/C）不得计入 score；
- 只输出 JSON，不要解释。
"""


# ---------------------------------------------------------------- 3. 文化适配

CULTURAL_RULES = """【文化适配细则——旅游服务场景专用】

最高优先级：人称代词与敬语。
注意：本场景是"导游/客服对游客说话"，礼貌清晰优先于亲昵。标准敬称是正确用法，不扣分。

## 越南语（vi-VN）
词表（按辈分+年龄+性别+亲疏）：
- 正式/对游客：tôi / bạn —— 标准礼貌用法，正确，不扣分
- 对年长男性：ông / anh；对年长女性：bà / chị
- 同龄朋友：tớ / cậu（亲密语境才用）
- 祖辈：ông / bà
- 句尾敬语：ạ（对长辈/游客，缺失=major）；nhé / nha / đi（语气词，缺失=minor）

错误判定：
- tao / mày 对游客或陌生人 → critical
- nó / hắn 指长辈或游客 → critical
- 对长辈用 tớ / cậu → major
- 辈分矛盾（如称游客为 em 却用敬语）→ major
- 全文只用 tôi / bạn 对游客 → 不扣分（这是标准礼貌）
- 句尾 ạ 缺失 → major；nhé/nha 缺失 → minor

## 泰语（th-TH）
词表（按性别+正式度+层级）：
- 正式自称：ผม（男）/ ดิฉัน（女）
- 普通自称：ฉัน / เรา
- 对游客/陌生人敬称：คุณ —— 标准礼貌用法，正确，不扣分
- 亲密称呼：พี่（年长）/ น้อง（年幼）—— 仅熟人语境
- 对游客禁用：แก / มัน
- 句尾敬语：ครับ（男）/ ค่ะ（女）/ คะ（女，柔和）—— 缺失=major，男女混用=critical

错误判定：
- 性别自称错乱（男用 ดิฉัน / 女用 ผม）→ critical
- 对游客用 แก 或 มัน → critical
- 对陌生人用 เธอ（亲密）→ major
- 该用亲密称呼的场景用 คุณ → 旅游服务场景不扣分（礼貌优先）
- ครับ/ค่ะ 缺失 → major；男女混用 → critical
- 对游客用 พี่/น้อง 且无亲密语境 → minor

## 字面直译检测
成语、营销话术（打卡圣地、绝绝子、yyds）、中文句式照搬 → literal_translation。
判断标准：本地导游会不会这么说，而不是字典上有没有这个词。
例："绿茶"（网络语义心机女）→ 泰语 ตัวร้าย，不是 ชาเขียว。

## 语域校准
目标是"热情但不谄媚的本地导游"。
偏离到公文体或朋友圈吐槽体，即使无具体错误，记 1 个 register major。
场景为 ui（按钮/提示）时，目标是简洁清晰，不要求热情语气。
"""


# ---------------------------------------------------------------- 4. Pairwise

PAIRWISE = """你是东盟本地化翻译质量评估专家。你的母语是 {target_lang}，在 {target_country} 从事旅游本地化 10 年以上。

【输入】
中文原文：{source}
RAG 参考上下文：{context}
译文A：{translation_a}
译文B：{translation_b}
场景：{scenario}（content=景点事实/行程解释，ui=按钮/提示文案）

【任务】
判断译文A和译文B哪个更适合本地游客阅读。不要给绝对分数，只做二选一。

【判断顺序】
1. 事实准确性：数字、票价、时间、专名是否与原文/上下文一致。不一致的一方直接判负。
2. 文化适配：人称代词、敬语、句尾词是否符合旅游服务场景（标准敬称不算错）。
3. 自然度：本地导游会不会这么说。
4. 简洁度：同等信息下更简洁的一方优先。

【输出】严格 JSON：
{{"winner":"A|B|tie","reason":"...","critical_error":"A|B|none","dimension":{{"accuracy":"A|B|tie","culture":"A|B|tie","naturalness":"A|B|tie"}}}}

【纪律】
- temperature=0；
- 有 critical 错误的一方必须判负；
- 只输出 JSON。
"""


# ---------------------------------------------------------------- 组装

def _profile(locale: str) -> dict[str, str]:
    return LOCALE_PROFILE.get(locale, {"lang": locale, "country": "", "code": locale})


def build_gemba_prompt(
    *, source: str, translation: str, locale: str,
    scenario: str = "content", context: str = "",
) -> str:
    """主评估器完整提示词（GEMBA-MQM + 文化细则）。

    Args:
        source: 中文原文。
        translation: 待评译文。
        locale: `vi-VN` / `th-TH` / `en`。
        scenario: `content`（事实/解释）或 `ui`（按钮/提示）。
        context: RAG 参考上下文（可空）。
    """
    p = _profile(locale)
    body = GEMBA_MQM.format(
        target_lang=p["lang"], target_country=p["country"],
        source=source, translation=translation,
        context=context or "（无）",
        scenario=SCENARIO_DESC.get(scenario, scenario),
    )
    return body + "\n\n" + CULTURAL_RULES


def build_pairwise_prompt(
    *, source: str, a: str, b: str, locale: str,
    scenario: str = "content", context: str = "",
) -> str:
    """A/B 对比提示词。"""
    p = _profile(locale)
    return PAIRWISE.format(
        target_lang=p["lang"], target_country=p["country"],
        source=source, translation_a=a, translation_b=b,
        context=context or "（无）",
        scenario=SCENARIO_DESC.get(scenario, scenario),
    )


@dataclass
class GoldenSample:
    """裁判自检用的黄金样本（原文 + 标准译文 + 故意错的译文 + 错误类型）。"""

    src: str
    ref: str
    bad: str
    error_type: str


def build_selfcheck_prompt(
    samples: list[GoldenSample], *, locale: str, scenario: str = "content",
) -> str:
    """裁判能力自检提示词。

    用法：先跑这份，`accuracy >= 0.8` 且 `can_serve_as_judge=true` 才用主评估器。
    """
    p = _profile(locale)
    lines = []
    for i, s in enumerate(samples, 1):
        lines.append(f"{i}. 原文：{s.src}")
        lines.append(f"   标准译文：{s.ref}")
        lines.append(f"   干扰译文：{s.bad}")
        lines.append(f"   已知错误类型：{s.error_type}")
    return JUDGE_SELFCHECK.format(
        target_lang=p["lang"], target_country=p["country"],
        scenario=SCENARIO_DESC.get(scenario, scenario),
        golden_samples="\n".join(lines),
    )
