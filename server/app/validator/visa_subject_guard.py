"""签证/入境政策问题的「主体核对」守卫（P0-3）。

问题：`现在泰国游客免签吗？` 问的是**泰国公民入境中国**；模型曾答成
「泰国目前对中国公民实行免签政策」——**主体颠倒**（中国公民入境泰国）。
这是语义/主体问题，数字/权限守卫管不了。

本模块是纯函数守卫 + 检索查询规范化：
1. `parse_visa_subject(question)` → (出发国籍 / 目的地国家)
2. `normalize_visa_query(question, locale)` → 带明确主体的检索查询
3. `answer_subject_reversed(question, answer)` → 回答是否把主体方向说反
4. `fallback_visa_answer(locale, sources)` → 降级文案（不输出倒置结论）

测试覆盖典型反转说法；真实 LLM 的抵抗效果未验证（见报告未验证项）。
"""
from __future__ import annotations

import re

_COUNTRIES = (
    "中国", "泰国", "越南", "老挝", "柬埔寨", "缅甸", "马来西亚", "新加坡",
    "印度尼西亚", "印尼", "菲律宾", "日本", "韩国", "美国", "英国", "法国",
    "德国", "俄罗斯", "澳大利亚", "新西兰", "印度", "斯里兰卡",
)

_VISA_WORDS = ("免签", "签证", "入境", "visa", "visa-free", "entry", "วีซ่า", "thị thực")


def is_visa_question(text: str) -> bool:
    t = (text or "").lower()
    return any(w.lower() in t for w in _VISA_WORDS)


def parse_visa_subject(question: str) -> tuple[str, str] | None:
    """解析问题的 (出发国籍, 目的地国家)；解析不出返回 None（不猜）。"""
    q = (question or "").strip()
    if not q:
        return None
    # 「泰国目前对中国公民免签」这类答句也应能解析，便于测试同一组主体
    # 形式1：X公民/游客 入境/去/到/来 Y
    m = re.search(r"(" + "|".join(_COUNTRIES) + r")(?:公民|游客|人|护照持有人)?[^，。？?]{0,12}?"
                  r"(?:入境|去|到|来|赴|前往)(" + "|".join(_COUNTRIES) + r")", q)
    if m and m.group(1) != m.group(2):
        return m.group(1), m.group(2)
    # 形式2：X对Y公民/游客免签 (X 是目的地，Y 是出发国)
    m = re.search(r"(" + "|".join(_COUNTRIES) + r")[^，。？?]{0,8}?对("
                  + "|".join(_COUNTRIES) + r")(?:公民|游客|人|护照持有人)", q)
    if m and m.group(1) != m.group(2):
        return m.group(2), m.group(1)
    # 形式3：X公民/游客 免签 (省略目的地；本应用服务入境中国游客，默认来华 → 中国)
    m = re.search(r"(" + "|".join(_COUNTRIES) + r")(?:公民|游客|人|护照持有人)", q)
    if m:
        origin = m.group(1)
        if origin == "中国":
            # 中国公民免签 → 需另文目的地，不猜
            return None
        return origin, "中国"
    return None


def subject_direction(question: str) -> str | None:
    s = parse_visa_subject(question)
    return f"{s[0]}→{s[1]}" if s else None


def normalize_visa_query(question: str, locale: str = "zh-CN") -> str:
    """把口语问题改写成带明确主体的联网检索查询；解析不出原样返回。"""
    q = (question or "").strip()
    s = parse_visa_subject(q)
    if not s:
        return q
    origin, dest = s
    if locale.startswith("zh"):
        return f"{origin}公民 入境{dest} 签证 免签 政策 最新"
    return f"{q} {origin} citizens entering {dest} visa policy"


def answer_subject_reversed(question: str, answer: str) -> bool:
    """回答主体是否与问题相反。

    例：问「泰国游客免签吗」→ (泰国, 中国)；答「泰国目前对中国公民实行免签政策」
    或「中国公民入境泰国免签」→ 主体是 (中国, 泰国) → 判反。
    """
    s = parse_visa_subject(question)
    a = (answer or "").strip()
    if not s or not a:
        return False
    q_origin, q_dest = s
    if q_origin == q_dest:
        return False
    # 反向说法1：q_origin（问题里的出发国）对 q_dest（问题里的目的地国）公民免签/签证
    #   如问「泰国游客来中国免签吗」的反面：「泰国目前对中国公民实行免签政策」
    p1 = (q_origin + r"[^，。？?]{0,14}?对" + q_dest + r"(?:公民|游客|人|护照持有人)?"
          r"[^，。？?]{0,16}?(?:免签|签证|实行)")
    # 反向说法2：q_dest 公民 入境/去/到/前往 q_origin
    #   如「中国公民入境泰国免签」
    p2 = (q_dest + r"(?:公民|游客|护照持有人)?[^，。？?]{0,10}?"
          r"(?:入境|去|到|来|赴|前往)" + q_origin)
    # 反向说法3：q_origin 目前对 q_dest 公民免签（明确「X对中国公民」）
    if re.search(p1, a) or re.search(p2, a):
        return True
    # 反向说法4：「泰国目前对中国公民实行免签」已被 p1 覆盖；
    # 纠错后正确答案里通常不命中这些模式。
    return False


def fallback_visa_answer(locale: str = "zh-CN", sources: list[str] | None = None) -> str:
    """主体核对仍失败时的降级文案：不输出倒置结论，只给官方渠道/来源。"""
    lang = (locale or "zh-CN").strip().lower()
    lines = []
    if lang.startswith("en"):
        lines.append("For visa/entry policy, please rely on the official announcement from "
                     "China's National Immigration Administration and the Chinese embassy/consulate.")
    elif lang.startswith("vi"):
        lines.append("Về chính sách thị thực/nhập cảnh, vui lòng xem thông báo chính thức của "
                     "Cục Quản lý Xuất nhập cảnh Quốc gia Trung Quốc và đại sứ quán/lãnh sự quán Trung Quốc.")
    elif lang.startswith("th"):
        lines.append("สำหรับนโยบายวีซ่า/การเข้าเมือง กรุณาดูประกาศทางการของสำนักงานตรวจคนเข้าเมืองแห่งชาติจีน "
                     "และสถานทูต/สถานกงสุลจีน")
    else:
        lines.append("关于签证/入境政策，请以中国国家移民管理局及中国驻当地使领馆的官方公告为准。")
    if sources:
        uniq = list(dict.fromkeys(str(s).strip() for s in sources if s and str(s).strip()))[:3]
        if uniq:
            lines.append("\n相关官方来源：\n" + "\n".join(f"- {s}" for s in uniq))
    return "\n".join(lines)


def _visa_correction_prompt(question: str, bad_answer: str) -> str:
    return (
        "你是入境游问答助手。下面这条回答把签证/入境政策的「主体」说反了。\n"
        f"用户问题：{question}\n"
        f"错误回答：{bad_answer}\n"
        "请重新回答，必须明确：是谁（哪国公民/游客）前往哪个国家、适用什么签证政策；\n"
        "如果无法确认，请只回答「以官方公告为准」并建议查询中国国家移民管理局或使领馆，"
        "不得给倒置结论。只输出修正后的回答正文。"
    )


async def regenerate_visa_answer(question: str, bad_answer: str, locale: str = "zh-CN",
                                 model=None, complete_fn=None) -> str:
    """对主体颠倒的回答触发一次重生成；失败返回空串（调用方降级）。"""
    prompt = _visa_correction_prompt(question, bad_answer)
    try:
        if model is not None and hasattr(model, "ainvoke"):
            from langchain_core.messages import HumanMessage, SystemMessage

            resp = await model.ainvoke([
                SystemMessage(content="只输出修正后的回答正文，不要解释。"),
                HumanMessage(content=prompt),
            ])
            content = getattr(resp, "content", None)
            if isinstance(content, str):
                return content.strip()
            return str(content or "").strip()
        if complete_fn is not None:
            res = await complete_fn([{"role": "user", "content": prompt}],
                                    temperature=0, max_tokens=320)
            text = res[0] if isinstance(res, (tuple, list)) else res
            return str(text or "").strip()
        from app.llm.agent import complete

        res = await complete([{"role": "user", "content": prompt}],
                             temperature=0, max_tokens=320)
        text = res[0] if isinstance(res, (tuple, list)) else res
        return str(text or "").strip()
    except Exception:
        return ""
