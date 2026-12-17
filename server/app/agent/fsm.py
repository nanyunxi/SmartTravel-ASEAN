"""智能体编排状态机（设计文档 §5.2 / §5.7 / §7.4）。

显式状态：EXTRACT → SLOT_CHECK → ASK → RETRIEVE → SOLVE → VALIDATE →
CONFLICT / PLAN_READY → EXPLAIN → PERSIST → DONE；失败走 FAIL_SOFT。

编排器不排序、不产出数字：排序/时间/价格由 solver 与 fact_records 给出，解释文本由
受控模板 + 槽位渲染（§2.3 铁律 2）。LLM 不可用时走规则抽取兜底（§5.7）。
规约：async 编排层内禁止直接调用同步 DB/求解函数；必须经 anyio.to_thread.run_sync 移出事件循环。
滚动摘要（CompressionService）为后续项（蓝图 §9.3）：本迭代不实例化，启用时在 EXTRACT 上下文组装处接入。
"""
from __future__ import annotations

import functools
import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, AsyncIterator, cast

import anyio
from sqlalchemy.orm import Session

from app.agent import locale as locale_mod, slot_policy
from app.agent.context_builder import build_extract_prompt, record_bundle, reset_bundle
from app.agent.intent_router import IntentRouter
from app.agent.memory import MemoryService
from app.agent.prompts import templates
from app.agent.prompts.schema import ExtractOut
from app.agent.runner import Runner, ToolResult
from app.agent.tools import get_poi, render_explanation
from app.agent.tools.scope_guard import ScopeGuard, TravelScope
from app.agent.trip_object_decision import (
    TripObjectDecision,
    cities_in_text,
    city_of_place,
    decide_trip_object,
    resolve_place,
)
from app.core import clock
from app.core.config import get_settings
from app.models import Conversation
from app.schemas.slots import Locale, OriginIn, SlotsIn
from app.services import itinerary as svc

logger = logging.getLogger("zhiyou.agent.fsm")


# ---------------- 规则抽取兜底 ----------------

_CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_CN_MONEY = {"一百": 100, "两百": 200, "三百": 300, "四百": 400, "五百": 500, "六百": 600,
             "七百": 700, "八百": 800, "九百": 900, "一千": 1000, "两千": 2000}
_EN_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_VI_NUM = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5}

#: 菜系/口味 → diet 排除码（与前端 slot.dietVals.* 的 i18n 键一一对应）。
#: 触发词是「不喜欢/不吃/别推荐/避开… + 菜系词」（见 extract_slots_rules）；
#: 「辣」不在此表——不吃辣有专门分支（no_spicy），避免两个正则抢同一句。
_CUISINE_DIET: tuple[tuple[str, str], ...] = (
    ("东北", "no_dongbei"), ("川菜", "no_sichuan"), ("湘菜", "no_hunan"),
    ("粤菜", "no_cantonese"), ("西餐", "no_western"), ("日料", "no_japanese"),
    ("火锅", "no_hotpot"), ("海鲜", "no_seafood"), ("内脏", "no_offal"),
    ("羊肉", "no_lamb"), ("生冷", "no_cold"), ("油腻", "no_greasy"),
    ("香菜", "no_cilantro"),
)

# FIX-20：locale 白名单，用于把 conv.slots 里的任意值收窄成 Locale。
# 与 app.schemas.slots.Locale 的 Literal 取值保持一致（新增语种时两处同步）。
_LOCALES: tuple[Locale, ...] = ("zh-CN", "en", "vi-VN", "th-TH")

#: 校验器 error code → 模板 key。用户看到的是"哪一条没通过、该怎么改"，
#: 而不是笼统的「校验未通过」。code 取值与 validator/checker.py 保持一致。
_VALIDATOR_ERROR_TEMPLATE: dict[str, str] = {
    "WINDOW_VIOLATION": "warn.window_violation",
    "TIME_CHAIN_BROKEN": "warn.window_violation",   # 时间链断裂同样属于时段问题
    "CITATION_BROKEN": "warn.expired",              # 引用失效 = 事实已过期
    "WALK_CAP_EXCEEDED": "warn.walk_cap_exceeded",
    "BUDGET_EXCEEDED": "warn.budget_exceeded",
    "LOCK_MISSING": "warn.lock_missing",
    "EMPTY_PLAN": "warn.empty_plan",
    "EMPTY_DAY": "warn.empty_plan",
}


def _today_iso() -> str:
    """行程"今天"按项目时区（Asia/Shanghai）：部署在 UTC 容器里不会差一天。"""
    return clock.today_iso()


def _cn_int(raw: str) -> int | None:
    """中文数字 → int（支持 1–31：「十二」「二十一」「三十一」）。"""
    if raw.isdigit():
        return int(raw)
    digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
    if raw == "十":
        return 10
    if raw.startswith("十"):
        return 10 + digits.get(raw[1:], 0)
    if "十" in raw:
        left, _, right = raw.partition("十")
        return digits.get(left, 0) * 10 + (digits.get(right, 0) if right else 0)
    return digits.get(raw)


def _extract_start_date(text: str) -> str | None:
    import datetime as _dt

    def fmt(d: _dt.date) -> str:
        return d.strftime("%Y-%m-%d")

    def add_days(n: int) -> str:
        return (clock.today() + _dt.timedelta(days=n)).strftime("%Y-%m-%d")

    def month_day(month: int, day: int, *, next_month: bool = False) -> str | None:
        """「12月12号」→ ISO 日期。已过去的日期视为**明年**（用户不会订昨天的行程）。"""
        today = clock.today()
        year = today.year
        if next_month:
            month = today.month + 1
            if month > 12:
                month, year = 1, year + 1
        try:
            cand = _dt.date(year, month, day)
        except ValueError:
            return None
        if cand < today:
            try:
                cand = _dt.date(year + 1, month, day)
            except ValueError:
                return None
        return fmt(cand)

    if re.search(r"大后天", text):
        return add_days(3)
    if re.search(r"后天|ngày mốt|มะรืนนี้", text):
        return add_days(2)
    if re.search(r"明天|明日|tomorrow|ngày mai|พรุ่งนี้", text):
        return add_days(1)
    m = re.search(r"([一两二三四五\d]+)\s*(?:天|ngày|days?)\s*(?:后|後|sau|later)", text) or re.search(r"in\s*([一两二三四五\d]+)\s*days?", text)
    if m:
        n = _CN_NUM.get(m.group(1)) or int(m.group(1)) if m.group(1).isdigit() else _CN_NUM.get(m.group(1))
        if n and 1 <= n <= 30:
            return add_days(n)
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m:
        return fmt(_dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))

    # 「12月12号」「十二月十二日」「12月12」（中文口语最常见的说法）。
    # 缺这一段时，用户说了日期却被当成没说 → 摘要里仍显示「今天（默认）」。
    m = re.search(r"(\d{1,2}|[一二三四五六七八九十]{1,3})\s*月\s*"
                  r"(\d{1,2}|[一二三四五六七八九十]{1,3})\s*[日号]?", text)
    if m:
        mo, day = _cn_int(m.group(1)), _cn_int(m.group(2))
        if mo and day:
            hit = month_day(mo, day)
            if hit:
                return hit

    # 「下月5号」「下个月5号」
    m = re.search(r"下(?:个)?月\s*(\d{1,2}|[一二三四五六七八九十]{1,3})\s*[日号]", text)
    if m:
        day = _cn_int(m.group(1))
        if day:
            hit = month_day(0, day, next_month=True)
            if hit:
                return hit
    return None


#: 中文数字小时（含 11~23 的组合形式）。「九点」「十点半」「下午三点」都是口语常态。
_CN_HOUR = {
    "零": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
    "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12,
    "二十": 20, "二十一": 21, "二十二": 22, "二十三": 23,
}

#: 时段前缀（决定下午/晚上要不要 +12）
_HOUR_RE = re.compile(
    r"(上午|早上|早晨|中午|下午|晚上|傍晚)?\s*"
    r"(\d{1,2}|[一二两三四五六七八九十]{1,3})\s*[点點时時]"
    r"(\s*半|\s*(\d{1,2})\s*分?)?"
)


def _extract_hour(text: str) -> tuple[int, int] | None:
    """从文本里解析出发时刻 → (时, 分)；没提到具体时刻返回 None。

    为什么不用 `\\d` 一个正则了事：中文用户说「九点出发」，数字是**汉字**。
    旧实现只认阿拉伯数字，于是这句话被当成「没说时间」，继续追问「几点出发」。
    """
    m = _HOUR_RE.search(text or "")
    if not m:
        return None
    raw = m.group(2)
    h = int(raw) if raw.isdigit() else _CN_HOUR.get(raw)
    if h is None:
        return None
    minute = 0
    if m.group(3):
        minute = 30 if "半" in m.group(3) else int(m.group(4) or 0)
    part = m.group(1) or ""
    if part in ("下午", "晚上", "傍晚") and h < 12:
        h += 12
    if not (0 <= h <= 23 and 0 <= minute <= 59):
        return None
    return h, minute


#: 「还要补充」语境下切开用户句子的分隔符（意愿词也算切分点）
_SUPPLEMENT_SPLIT = re.compile(
    r"我还?想(?:去|加|看)|想(?:去|加|看)|再去|加个|顺便|再去|和|跟|还有|、|，|。|！|\s"
)

#: 地名里通用、不能当检索词的尾巴（「芦笛景区」→「芦笛」）——
#: 不剥的话「景区」两个字会命中库里所有景点，全被锁成必去。
_SUPPLEMENT_SUFFIXES = ("风景名胜区", "风景旅游区", "生态旅游区", "旅游度假区", "风景区", "旅游区", "景区")


def _find_supplement_pois(db: Any, text: str, cities: list[str] | None) -> list[tuple[int, str]]:
    """确认卡补充语境下，从用户句子里认出库内景点 → [(poi_id, 简名)]。

    为什么不用 LLM：这是「补充想去的景点」，关键词命中即正确，LLM 反而
    会把整句意译丢掉细节；也不需要坐标——锁 id 就够了。

    匹配策略：目的地城市的 active 景点做**包含匹配**（台账全名如
    「桂林市芦笛景区」，用户说「芦笛景区」/「芦笛」都该命中）。
    检索词剥掉通用后缀防止「景区」全库命中。命中数截断 5，防整句
    误匹配把半个城市的景点都锁进去。db 为 None（部分单测桩）返回空。
    """
    if db is None:
        return []
    tokens: list[str] = []
    _stripped_tokens: list[str] = []
    for tok in _SUPPLEMENT_SPLIT.split(text or ""):
        tok = tok.strip()
        if len(tok) < 2 or re.fullmatch(r"[了的话吧呢啊哦呦]+", tok):
            continue
        for suf in _SUPPLEMENT_SUFFIXES:
            if tok.endswith(suf) and len(tok) - len(suf) >= 2:
                if tok[: -len(suf)] not in _stripped_tokens:
                    _stripped_tokens.append(tok[: -len(suf)])
                break
        if tok and tok not in tokens:
            tokens.append(tok)
    if not tokens:
        return []
    # 两级匹配：先按**带后缀的原词**精确匹配（「芦笛景区」不会误中「芦笛岩」），
    # 一条都没中再降级用剥后缀的短词（「芦笛」）——避免「景区」通配全库。
    from app.models import Poi

    q = db.query(Poi).filter(Poi.category == "scenic", Poi.status == "active")
    if cities:
        q = q.filter(Poi.city.in_(cities))
    pois = q.all()

    def _scan(cands: list[str]) -> list[tuple[int, str]]:
        out: list[tuple[int, str]] = []
        for p in pois:
            nm = p.name_zh or ""
            if any(tok in nm for tok in cands):
                out.append((int(p.id), nm))
                if len(out) >= 5:
                    break
        return out

    hits = _scan(tokens)
    if hits:
        return hits
    stripped_tokens = [tok for tok in _stripped_tokens]
    return _scan(stripped_tokens) if stripped_tokens else []


def extract_slots_rules(text: str, base: SlotsIn, db: Session) -> tuple[SlotsIn, bool]:
    """规则抽取（正则 + 词典），作为 LLM 结构化输出失败时的兜底（§5.7）。"""
    s = base.model_copy(deep=True)
    t = text.lower()
    understood = False

    m = re.search(r"([一两二三四五\d])\s*天(?!\s*[后後])", t) or re.search(r"(\d+|one|two|three|four|five)\s*day", t) \
        or re.search(r"(\d+|một|hai|ba|bốn|năm)\s*ngày", t) or re.search(r"(\d+)\s*วัน", t)
    if m:
        raw = m.group(1)
        n = _CN_NUM.get(raw) or _EN_NUM.get(raw) or _VI_NUM.get(raw)
        if n is None and raw.isdigit():
            n = int(raw)
        if n and 1 <= n <= 5:
            s.days = n
            understood = True
    if re.search(r"两天一晚|hai ngày một đêm|two days one night", t):
        s.days = 2
        understood = True

    # 预算：允许「预算改成/调整到/降到/是 500」这类中间动词，
    # 否则用户改口说「预算改成 500」时抽不到（实测漏抽）。
    m = re.search(r"预算[^\d一两二三四五六七八九]{0,6}(\d+|[一两二三四五六七八九][百千])", t) \
        or re.search(r"budget[^\d]{0,12}(\d+)", t) \
        or re.search(r"ngân sách[^\d]{0,12}(\d+)", t) \
        or re.search(r"งบประมาณ[^\d]{0,12}(\d+)", t) \
        or re.search(r"(\d+)\s*(?:元|块|rmb|cny)", t)
    if m:
        raw = m.group(1)
        n = _CN_MONEY.get(raw) or (int(raw) if raw.isdigit() else None)
        if n is not None:
            s.budget_cny = float(n)
            understood = True

    if re.search(r"父母|爸妈|爹妈|双亲|岳父|公婆", t):
        # 「带父母」= 两位老人。此前只把父母算成 1 位，行程按 1 位老人算体力与餐位，
        # 用户看到「老人 1 位」会认为没听懂。
        s.party.elders = max(2, s.party.elders)
        understood = True
    elif re.search(r"带老人|老人|elder|senior|người già|ผู้สูงอายุ", t):
        s.party.elders = max(1, s.party.elders)
        understood = True
    if re.search(r"小孩|孩子|child|kid|trẻ em|เด็ก", t):
        s.party.children = max(1, s.party.children)
        understood = True
    if re.search(r"两个人|两人|2人|couple|two of us|hai người|สองคน", t):
        s.party.adults = 2
        understood = True
    if re.search(r"一个人|独自|solo|alone|một mình|คนเดียว", t):
        s.party.adults = 1
        understood = True
    if re.search(r"一家人|family|gia đình|ครอบครัว", t):
        s.party.adults = 2
        s.party.children = max(1, s.party.children)
        understood = True

    # 通用「N 个大人 / N 位成人 / N 个人」：此前只认「两个人」这类固定说法，
    # 「2个大人」抽不出来 → 追问卡在 party 上反复问（实测）。
    # 只解析成人数；老人/孩子由上方的关键词单独处理。
    m_adults = (
        re.search(r"([一两二三四五六七八九十\d])\s*(?:个|位|名)?\s*(?:成人|大人)", t)
        or re.search(r"(\d+|one|two|three|four|five|six)\s*(?:adult|adults|people|person)", t)
        or re.search(r"(\d+|một|hai|ba|bốn|năm)\s*(?:người lớn|người)", t)
        or re.search(r"(\d+)\s*(?:ผู้ใหญ่|คน)", t)
    )
    if m_adults:
        raw = m_adults.group(1)
        n = _CN_NUM.get(raw) or _EN_NUM.get(raw) or _VI_NUM.get(raw)
        if n is None and raw.isdigit():
            n = int(raw)
        if n and 1 <= n <= 20:
            s.party.adults = n
            understood = True

    if re.search(r"不吃辣|不喜欢吃辣|不喜欢辣|怕辣|忌辣|不要辣|no spicy|không ăn cay|ไม่เผ็ด|ไม่กินเผ็ด", t):
        if "no_spicy" not in s.diet:
            s.diet.append("no_spicy")
        understood = True
    # 菜系/口味排除：「不喜欢东北口味」「不吃羊肉」。正面偏好（meal_pref）与
    # 排除（diet）相互独立；**只有排除也算回答**——否则问用餐偏好时用户只说
    # 排除词会被再问一遍，第 3 次静默跳过、答案直接丢（实测「不喜欢东北口味」）。
    for word, code in _CUISINE_DIET:
        # [^，。,]{0,2}：容忍「不喜欢**吃**羊肉」这类中间垫字
        if re.search(rf"(?:不喜欢|不想吃|不吃|别推荐|不要|避开|避免|排除)[^，。,]{{0,2}}{word}", t):
            if code not in s.diet:
                s.diet.append(code)
            understood = True
    if re.search(r"清真|halal", t):
        if "halal" not in s.diet:
            s.diet.append("halal")
        understood = True
    if re.search(r"素食|vegetarian|ăn chay|มังสวิรัติ", t):
        if "vegetarian" not in s.diet:
            s.diet.append("vegetarian")
        understood = True

    if re.search(r"山水|自然|nature|thiên nhiên|ธรรมชาติ|phong cảnh", t):
        if "nature" not in s.interests:
            s.interests.append("nature")
        understood = True
    if re.search(r"美食|小吃|food|ẩm thực|อาหาร|ăn uống", t):
        if "local_food" not in s.interests:
            s.interests.append("local_food")
        understood = True
    if re.search(r"古镇|文化|culture|văn hóa|วัฒนธรรม|cổ trấn", t):
        if "culture" not in s.interests:
            s.interests.append("culture")
        understood = True

    if re.search(r"特种兵|intensive|dày đặc|อัดแน่น", t):
        s.rhythm = "intensive"
        understood = True
    if re.search(r"休闲|慢慢|relaxed|thư giãn|từ từ|สบาย", t):
        s.rhythm = "relaxed"
        understood = True

    # 出发地解析（两级，都不猜）
    # ------------------------------------------------------------------
    # 1) **城市中心**优先：用户说「桂林」「从桂林出发」→ 用该市地理中心作出发点。
    #    这是主要路径：出发地不再弹候选卡（用户反馈"这么多景点让用户选择"），
    #    改为直接问、用户打字答城市名。
    # 2) 城市匹配不到时，才按 POI 名精确匹配（用户明确说了某个景区/站点，
    #    如「从桂林北站出发」）。
    #
    # 绝不按常见名称兜底猜：origin 错会让首段耗时、末班值、预算全部错位，
    # 而校验器会用同一个错误值校验通过（自洽但错误）——设计文档 §5.4 明令禁止默认值。
    # 两级都识别不到就留空，由 slot_policy 判为缺失并继续追问。
    if s.origin is None:
        hit = slot_policy.city_origin(text)
        if hit is not None:
            city_cn, lat, lng, label = hit
            s.origin = OriginIn(name=label, name_zh=label, lat=lat, lng=lng, poi_id=None)
            understood = True
            # 城市名同时作为目的地候选（用户说「去桂林」时二者一致）
            if not s.destination:
                s.destination = [city_cn]
                s.max_cities = 1
        else:
            for m in re.finditer(r"从(.{2,12}?)(?:出发|走|启程)", text):
                poi = get_poi(db, name=m.group(1))
                if poi:
                    s.origin = OriginIn(name=poi["name_zh"], name_zh=poi["name_zh"],
                                        lat=poi["lat"], lng=poi["lng"], poi_id=poi["id"])
                    understood = True
                    break

    if re.search(r"日出|sunrise|bình minh|พระอาทิตย์ขึ้น", t):
        if "sunrise_special" not in s.opt_in:
            s.opt_in.append("sunrise_special")
        understood = True

    # 时间：「9点」「九点」「九点半」「下午三点」都要认。
    # 中文数字此前完全不支持——用户说「每天早上九点出发」被当成没说过，
    # 于是继续追问「几点出发」（实测）。这是最典型的「它听不懂我说话」。
    hour_min = _extract_hour(text)
    if hour_min is not None:
        h, minute = hour_min
        s.start_time = f"{h:02d}:{minute:02d}"
        understood = True
    else:
        m = re.search(r"(\d{1,2})\s*(am|pm)", t)
        if m:
            h = int(m.group(1))
            if m.group(2) == "pm" and h < 12:
                h += 12
            if m.group(2) == "am" and h == 12:
                h = 0
            if 0 <= h <= 23:
                s.start_time = f"{h:02d}:00"
                understood = True

    start_date = _extract_start_date(text)
    if start_date:
        s.start_date = start_date
        understood = True

    # 目的地（多城）：用户答「桂林」「南宁市」这类城市名时直接写入。
    # 之前规则抽取完全没有 destination，导致快路径下用户答了城市也识别不到，
    # 只能反复追问同一项（实测：答「桂林市」后仍在问目的地）。
    if not s.destination:
        found = [cn for _code, cn in slot_policy.CITY_CHOICES if cn in text or cn[:2] in text]
        if found:
            s.destination = found[:3]
            s.max_cities = max(1, min(3, len(s.destination)))
            understood = True

    # 住宿区域：用户答「阳朔县」「桂林市区」「兴坪」等，直接写入。
    # 不补这段的话，用户答了区域仍会被反复追问同一项（实测卡在 lodging_area）。
    #
    # 边界：**只在文本里出现"住宿/住/酒店"等信号、或整句就是区域名时才算**。
    # 否则用户说「桂林」（出发地）会被误判成「桂林市区」（住宿区域），
    # 导致住宿区域被静默填上、用户根本没被问过（实测发生过）。
    if not s.lodging_area:
        explicit_lodging = re.search(r"住|酒店|宾馆|民宿|落脚|过夜", text) is not None
        stripped = text.strip()

        def _area_hit(area: str) -> bool:
            """文本是否指向这个住宿区域（支持「阳朔」↔「阳朔县」双向）。"""
            base = area
            for suf in ("县", "市", "区", "镇"):
                if base.endswith(suf) and len(base) > len(suf):
                    base = base[: -len(suf)]
            # 区域全名或去掉行政后缀的核心名出现即算命中
            return area in stripped or (len(base) >= 2 and base in stripped)

        for area in slot_policy.LODGING_AREAS:
            # 整句就是区域名（「阳朔县」「兴坪」）→ 视为答住宿
            if _area_hit(area) and len(stripped) <= len(area) + 3:
                s.lodging_area = area
                understood = True
                break
            # 有住宿信号且文本里提到该区域（「住在阳朔」「阳朔的酒店」）→ 才写入
            if explicit_lodging and _area_hit(area):
                s.lodging_area = area
                understood = True
                break

    # 用餐偏好：用户答「想吃本地菜」「清淡点」「带孩子」等，映射到合法枚举。
    # 维护纪律（语义归一层 §④）：正反语义必须**成对登记**——
    # 「不吃辣」登记了而「喜欢吃辣」没登记，就是下一个死循环（实测：爱吃辣连问两遍）。
    if not s.meal_pref:
        _MEAL_HINTS: tuple[tuple[str, str], ...] = (
            ("本地|特色|当地|招牌", "local"),
            # 偏好侧（辣）与忌口侧（不辣）语义相反，模式必须互不重叠：
            # 「不吃辣」含「辣」字，spicy 模式不能裸写「辣」，要写完整偏好短语。
            ("喜欢吃辣|爱吃辣|无辣不欢|能吃辣|嗜辣|辣一点|重口|偏辣", "spicy"),
            # 「不吃辣」是问用餐偏好时最常见的回答，但它同时落在 diet（忌口）里——
            # 不映射进 meal_pref 的话，用户答了照样再问一遍（实测死循环）。
            ("不吃辣|不要辣|不辣|忌口|微辣|清汤", "light"),
            ("清淡|少油|简单|素净", "light"),
            ("孩子|小孩|儿童|亲子", "kids_friendly"),
            ("快|不排队|不想排队|排队|随便吃|赶时间", "quick"),
        )
        picked = [code for pat, code in _MEAL_HINTS if re.search(pat, text)]
        if picked:
            s.meal_pref = picked[:2]
            understood = True

    return s, understood


#: 各追问项允许的「裸数字」量词后缀（可以没有，例如只回「3」）。
_BARE_ANSWER_UNITS: dict[str, str] = {
    "days": r"(?:天|日|days?|ngày|วัน)",
    "party": r"(?:个|位|名)?\s*(?:人|people|person)?",
    "budget_cny": r"(?:元|块|rmb|cny)",
    "start_time": r"(?:点|时)",
}


def apply_bare_answer(slots: SlotsIn, text: str, pending: str | None) -> bool:
    """用户只回了一个裸数字时，按**当前追问项**写入槽位，返回是否命中。

    为什么需要：`extract_slots_rules` 只认带量词的说法（「3 天」「2 个人」）。
    用户看到「打算玩几天？」直接回「3」时一条规则都命中不了 → 判成
    「理解可能不准」→ 原样再问一遍，形成死循环（实测截图）。
    追问项是已知上下文，裸数字在这里没有歧义，可以安全归属。
    """
    if not pending or pending not in _BARE_ANSWER_UNITS:
        return False
    m = re.fullmatch(
        rf"\s*([0-9]+|[一两二三四五六七八九十]+)\s*{_BARE_ANSWER_UNITS[pending]}?\s*",
        text or "",
        re.IGNORECASE,
    )
    if not m:
        return False
    raw = m.group(1)
    n = _CN_NUM.get(raw)
    if n is None and raw.isdigit():
        n = int(raw)
    if n is None:
        return False
    if pending == "days" and 1 <= n <= 30:
        slots.days = n
        return True
    if pending == "party" and 1 <= n <= 20:
        slots.party.adults = n
        return True
    if pending == "budget_cny" and n > 0:
        slots.budget_cny = float(n)
        return True
    if pending == "start_time" and 0 <= n <= 23:
        slots.start_time = f"{n:02d}:00"
        return True
    return False


# 当前 FSM 实例上下文：让模块级 _extract_with_llm 保持三参数签名（测试可直接 monkeypatch），
# 同时在运行时拿到 runner 预算/trace 与记忆召回能力（落地设计 §4/§9）。
_fsm_context: ContextVar["AgentFSM | None"] = ContextVar("fsm_context", default=None)

# 最近一次 LLM 抽取的附加信息（provided / confidence）。
# 之所以走模块级变量而不是改 _extract_with_llm 的返回类型：该函数的三参数签名与
# 「返回 SlotsIn | None」契约被 6 个测试直接 monkeypatch，改签名会让它们全部失效。
_last_extraction: Extraction | None = None


@dataclass
class Extraction:
    """一次抽取的结果：槽位 + 本轮明确提供的字段 + 各字段置信度。

    `provided` 为空表示模型没报（老模型/桩件），由调用方按语义推断兜底；
    `confidence` 缺失的字段按 1.0 处理（不因模型没给分就反复追问）。
    """

    slots: SlotsIn
    provided: set[str]
    confidence: dict[str, float]


#: 快速通道允许的最大输入长度。用户答追问通常是「两天」「4 个人」「早上 9 点」这种短句；
#: 超过这个长度说明是在描述需求（含多个字段、可能有歧义），必须走 LLM。
_FASTPATH_MAX_CHARS = 24

#: 首轮也走规则的最大长度。首句需求（「从桂林出发去阳朔玩两天，2个大人」）往往
#: 在 40 字内且字段格式固定，规则抽取足够；超过则交给 LLM。
_FASTPATH_FIRST_MAX_CHARS = 40


def _looks_like_slot_answer(text: str, pending: str | None) -> bool:
    """这句话能否用规则抽取代替 LLM。

    为什么需要：LLM 抽取实测 **10-13 秒/次**（`glm-4-flash` + 7k 字符 prompt 的
    固有延迟，最小请求基线仅 0.75s，说明慢在 prompt 处理），而规则抽取 **<1 毫秒**。

    两种命中场景：
    1. **答追问**（`pending` 非空）：用户答「两天」「2 个人」「早上 9 点」，格式固定；
    2. **首轮短需求**（`pending` 为空）：如「从桂林出发去阳朔玩两天，2个大人」，
       规则能覆盖天数/人数/预算/出发地，且不超过 `_FASTPATH_FIRST_MAX_CHARS`。

    全部满足才走快路径，否则交给 LLM：
    - 文本不为空且不超长；
    - 不含「从…出发」时仍可走规则（origin 由规则里的 get_poi 解析）；
    - 不含改需求信号（「还有」「另外」「改成」「重新」等），那需要理解上下文。
    """
    t = (text or "").strip()
    if not t:
        return False
    limit = _FASTPATH_MAX_CHARS if pending else _FASTPATH_FIRST_MAX_CHARS
    if len(t) > limit:
        return False
    # 改需求/追加信息的信号 → 需要 LLM 理解上下文
    if re.search(r"还有|另外|改成|改到|重新|换个|不过|但是|顺便", t):
        return False
    return True


async def _extract_with_llm(text: str, base: SlotsIn, locale: str) -> SlotsIn | None:
    """LLM 结构化抽取（pydantic-ai Agent，输出校验失败由框架自动重试）。

    保留三参数签名与「返回 SlotsIn」的契约供测试 monkeypatch；额外把本轮
    `provided` / `confidence` 记到 `_last_extraction`，由 `_run_inner` 取用。
    任何失败 → log WARNING 后返回 None，由调用方走规则抽取兜底（§5.7）。

    **快速通道**：追问阶段用户只答一个短句（「两天」「2 个人」）时，
    直接返回 None 让调用方走规则抽取（<1ms），省掉 11-13 秒的 LLM 往返。
    见 `_looks_like_slot_answer`。
    """
    global _last_extraction
    _last_extraction = None
    # 同一轮里若走快速通道（不构造 prompt），审计必须看到「本轮没有上下文」，
    # 而不是读到上一轮残留的 bundle。
    reset_bundle()
    fsm = _fsm_context.get()
    # 快速通道：只答当前追问项时不必调 LLM
    if fsm is not None:
        pending = fsm._pending_ask_slot()
        if _looks_like_slot_answer(text, pending):
            return None
    # 预算守卫：剩余预算不足一次有意义的 LLM 往返时跳过，不烧计费请求
    if fsm is not None and fsm.runner.budget.budget_exhausted():
        return None
    # LLM 日预算预检（FIX-08）：超限直接走规则兜底，不硬失败
    try:
        from app.llm.agent import llm_budget_exhausted, record_llm_call

        anon = bool(getattr(fsm, "anon", False)) if fsm is not None else False
        uid = getattr(fsm, "user_id", None) if fsm is not None else None
        if llm_budget_exhausted(anon=anon, user_id=uid):
            return None
    except Exception:
        pass
    try:
        from app.llm.agent import run_extract

        # 结构化状态上下文（app/agent/context_builder.py）：
        # 不再手写 prompt 拼接，也不喂完整历史。只给 7 段必要状态，按 P0→P6 优先级
        # 确定性裁剪到 `TRAVEL_EXTRACT_CONTEXT_MAX_CHARS`（默认 2500 字符）。
        # P0（本轮用户输入）永不截断；若 P0 自身超预算，bundle.used_fallback=True，
        # 这里直接返回 None 让调用方走规则抽取，而不是静默截断用户话。
        bundle = build_extract_prompt(
            db=fsm.db if fsm is not None else None,
            conv=fsm.conv if fsm is not None else None,
            base_slots=base,
            text=text,
            pending_ask=fsm._pending_ask_slot() if fsm is not None else None,
            locale=locale,
            memory_service=fsm.memory if fsm is not None else None,
        )
        record_bundle(bundle)
        if bundle.used_fallback:
            logger.warning(
                "extract_context_over_budget",
                extra={"extra_fields": {"chars": bundle.estimated_chars}},
            )
            return None

        result = await run_extract(bundle.prompt)
        # 计费口径归位：仅在真实 LLM 调用成功后计数（FIX-08）
        try:
            from app.llm.agent import record_llm_call

            record_llm_call(anon=bool(getattr(fsm, "anon", False)) if fsm is not None else False,
                            user_id=getattr(fsm, "user_id", None) if fsm is not None else None)
        except Exception:
            pass
        if fsm is not None:
            u = getattr(result, "usage", None)
            tokens = 0
            if u is not None:
                tokens = int(getattr(u, "total_tokens", 0) or 0) or (
                    int(getattr(u, "input_tokens", 0) or 0) + int(getattr(u, "output_tokens", 0) or 0))
            fsm.runner.trace.record_llm("deepseek", "extract", tokens, "EXTRACT")
        out = result.output
        if not isinstance(out, ExtractOut):
            return None
        _last_extraction = Extraction(
            slots=out.slots,
            provided=slot_policy.normalize_provided(out.provided),
            confidence={str(k): float(v) for k, v in (out.confidence or {}).items()
                        if isinstance(v, (int, float))},
        )
        return out.slots
    except Exception as exc:
        logger.warning("llm_extract_failed", extra={"extra_fields": {"err": str(exc)}})
        return None


@dataclass
class _LightSnapshot:
    """意图路由用的轻量快照：只暴露 itinerary_id 与 slots，供调整类判定。"""

    itinerary_id: int | None
    slots: dict


def _city_options() -> list[dict]:
    """**已废弃（保留仅为兼容旧测试/外部引用）**：城市追问不再给按钮。

    为什么去掉按钮：14 个城市按钮把「自由说话」引导成「必须点一个」，
    用户实测反馈正是「无法沟通，必须固定选项才懂」。城市名从自由文本识别
    （`slot_policy.city_origin` + `place_aliases`）已经足够，问句保留即可。

    新代码请直接写 `options: []`。
    """
    return []


# ---------------- 状态机 ----------------

class AgentFSM:
    """一次对话轮的编排器。产出 SSE 事件 dict（§7.4）。"""

    def __init__(self, db: Session, conversation: Conversation, *, anon: bool = False,
                 user_id: int | None = None, guest_id: str | None = None) -> None:
        self.db = db
        self.conv = conversation
        self.anon = anon
        self.user_id = user_id
        self.guest_id = guest_id
        raw_slots = getattr(conversation, "slots", None) or {}
        raw_locale = raw_slots.get("locale") if isinstance(raw_slots, dict) else None
        # FIX-20：显式收窄为 Locale（而非让 mypy 推断成 Any | str | None）。
        # 这个字段被 7 处下游调用当 str/Literal 用（templates.render、locale_mod.compare、
        # SlotsIn(locale=...)），不标注就会连锁产生 7 个 arg-type 噪声。
        self.locale: Locale = raw_locale if raw_locale in _LOCALES else "vi-VN"
        self._state = "EXTRACT"
        #: 上一句说了住宿但没认出来 → 追问时把可选项摊开（不复读同一句）
        self._lodging_unrecognised = False
        #: 本轮已经在答住宿（pending=lodging_area）→ 不再走推荐分支
        self._lodging_answered = False

        # 智能体落地模块（落地设计 §4/§6/§9）：全部防御性接线，配置关闭时不改变现有行为
        self.runner = Runner()                      # 执行预算 / trace
        self.memory = MemoryService()               # 长期记忆召回
        self.scope_guard = ScopeGuard()             # 作用域守卫
        self._scope = self._build_scope()

    # -- 事件 --

    @staticmethod
    def _ev(event: str, data: dict) -> dict:
        return {"event": event, "data": data}

    def _state_ev(self, state: str) -> dict:
        self._state = state
        return self._ev("state", {"state": state})

    #: 切换目标时要清掉的旧状态（对齐 DSA 的 SWITCH_CLEANUP_KEYS）。
    #: **不清 origin**：住宿区域切换会由 lodging_area 分支专门改 origin；
    #: 目的地切换时 origin 仍由用户单独确认（保留"显式才切"的纪律）。
    _SWITCH_CLEANUP: tuple[str, ...] = (
        "lodging_area", "meal_pref", "max_cities",
        "_compare_targets", "_awaiting_ask",
    )

    def _resolve_lodging(self, text: str, base: SlotsIn, pending: str | None) -> SlotsIn | None:
        """把「住宿」这句话落进槽位；返回新的 base（未命中返回 None）。

        语义归一层（§③ 值域三态）落地：
        - enum_hit / semantic_map → 写枚举值（必要时回显）；
        - unmappable（说了具体住处但映射不出）→ **带保留的接受**：原文写入
          `lodging_area`（自由文本），回显说明，继续推进——绝不报错重问；
          下游只需要坐标或区域：自由文本走高德搜索兜底，搜不到降级区域中心。
        - 「还没定 / 你推荐」→ 真推荐：给 2-3 个带理由的候选，**不写槽位**，
          用户表态（按你推荐的/第一个/随便）后才落第一个（见 `_pending_lodging_reco`）。
        """
        from app.agent import lodging_resolve

        intent = lodging_resolve.classify(text, pending)
        if intent is None:
            return None

        confirmed = set(self._confirmed())

        if intent.kind == "any":
            # 用户明确说不限住宿：记成已确认，不再追问（值保持空 = 不限定）
            confirmed.add("lodging_area")
            self._save_confirmed(confirmed)
            return base

        if intent.kind == "undecided":
            # 本轮刚完成推荐表态（_maybe_adopt_lodging_reco 已采纳第一个候选）→
            # 不再发新一轮推荐：「按你推荐的来」含「你推荐」，会再命中 undecided，
            # 不挡的话采纳结果会被丢弃、候选列表无限循环（实测）。
            if self._lodging_answered:
                return None
            # 规范 A：不再静默代选。置推荐待发标记，由主循环发真实候选列表。
            # 槽位只在用户表态后写（本轮不写，也不标 confirmed）。
            self._lodging_reco_pending = True
            return None

        if intent.kind == "area":
            return self._locate_area(base, intent.area, confirmed, reason="stated")

        if intent.kind == "named":
            from app.services import lodging as lodging_svc

            dest = (base.destination or [None])[0]
            hit = lodging_svc.locate(intent.name, dest)
            if not hit and intent.anchor:
                # 名称搜不到 → 按锚点搜（「象鼻山」高德可查）：以锚点坐标为起点，
                # 区域按锚点归一（象鼻山 → 桂林市区）。
                hit = lodging_svc.locate(intent.anchor, dest)
            if hit:
                area = (lodging_resolve.area_of_district(hit.get("district") or "", hit.get("city"))
                        or lodging_resolve.area_of_place(intent.name)
                        or lodging_resolve.anchor_area(intent.anchor))
                # 起点标签用高德返回的规范店名（「城市便捷酒店(桂林象山店)」），
                # 而不是用户的口语碎片（「象鼻山附近的城市便捷」）；查不到时才用原话
                label = (hit.get("name") or "").strip() or intent.name
                update: dict = {"origin": OriginIn(
                    name=label, name_zh=label,
                    lat=hit["lat"], lng=hit["lng"], poi_id=None)}
                if area:
                    update["lodging_area"] = area
                    self._lodging_echo = templates.render("lodging.mapped", self.locale,
                                                          raw=intent.name, area=area)
                else:
                    self._lodging_echo = templates.render("lodging.accepted", self.locale,
                                                          raw=label)
                confirmed.update({"origin", "lodging_area"} if area else {"origin"})
                self._save_confirmed(confirmed)
                return base.model_copy(update=update)
            # 店搜不到 → 先按名字/锚点推断区域（仍以用户的说法为准）
            area = lodging_resolve.area_of_place(intent.name) or lodging_resolve.anchor_area(intent.anchor)
            if area:
                self._lodging_echo = templates.render("lodging.inferred", self.locale,
                                                      raw=intent.name, area=area)
                return self._locate_area(base, area, confirmed, reason="inferred")
            # unmappable：说了具体住处但映射不出 → 保留原文继续推进（§③ 带保留的接受）
            return self._accept_lodging_free_text(base, confirmed, intent.name)

        # unknown：明显在说住宿但规则认不出 → 先试 LLM 归一（§5 骨架），
        # LLM 不可用/失败时按「认真的回答」处理：保留原文继续推进。
        norm = self._normalize_slot_with_llm(
            text, "lodging_area",
            question_key="ask.lodging_area",
            enum_values=list(slot_policy.LODGING_AREAS),
        )
        if norm is not None:
            status = norm.get("status")
            if status == "mapped" and norm.get("value") in slot_policy.LODGING_AREAS:
                confirmed = set(self._confirmed())
                self._lodging_echo = templates.render("lodging.mapped", self.locale,
                                                      raw=text, area=str(norm["value"]))
                return self._locate_area(base, str(norm["value"]), confirmed, reason="stated")
            if status == "free":
                return self._accept_lodging_free_text(base, set(self._confirmed()),
                                                      str(norm.get("value") or text),
                                                      note=str(norm.get("note") or ""))
            # off_topic / ask：不当住宿处理，交给主流程（意图路由/闲聊口径）
            if status == "off_topic":
                return None

        return self._accept_lodging_free_text(base, set(self._confirmed()), text)

    def _accept_lodging_free_text(self, base: SlotsIn, confirmed: set[str], raw: str,
                                  *, note: str = "") -> SlotsIn:
        """§③ unmappable → 带保留的接受：原文写入 lodging_area，回显，继续推进。

        为什么天塌不下来：lodging_area 在下游只用于住宿推荐的搜索关键词与摘要展示，
        行程起点走 origin（未指定时由用户/区域中心兜底），求解器不消费这个字段。
        """
        value = (raw or "").strip()
        if not value:
            return base
        self._lodging_echo = templates.render("lodging.accepted", self.locale, raw=value) + note
        confirmed = set(confirmed)
        confirmed.add("lodging_area")
        self._save_confirmed(confirmed)
        return base.model_copy(update={"lodging_area": value})

    # ---------------- 规范 A：住宿真推荐（候选 + 理由 + 表态后写槽） ----------------

    #: 目的地城市 → 区域级候选（静态中心点，绝不编造具体酒店）。排序即推荐顺序。
    _CITY_AREA_CANDIDATES: dict[str, tuple[tuple[str, str], ...]] = {
        "桂林市": (
            ("桂林市区", "市中心，交通与餐饮选择多，离象鼻山、两江四湖近"),
            ("阳朔县", "西街夜生活与遇龙河骑行的大本营，适合住两晚"),
            ("兴坪镇", "漓江精华段（兴坪码头）就在门口，适合看日出"),
        ),
        "南宁市": (("南宁市区", "市中心，中山路夜市与高铁枢纽都方便"),),
        "北海市": (
            ("北海市区", "银滩与老街都在半小时圈内"),
            ("北海市区", "侨港片区，海鲜排档集中"),
        ),
        "阳朔县": (("阳朔县", "西街周边，吃喝与接驳最方便"),),
    }

    def _lodging_reco_candidates(self) -> list[dict]:
        raw = getattr(self.conv, "slots", None)
        if isinstance(raw, dict):
            cands = raw.get("_lodging_reco")
            if isinstance(cands, list) and cands:
                return [c for c in cands if isinstance(c, dict)]
        return []

    def _save_lodging_reco(self, candidates: list[dict]) -> None:
        raw = getattr(self.conv, "slots", None)
        raw = dict(raw) if isinstance(raw, dict) else {}
        raw["_lodging_reco"] = candidates
        self.conv.slots = raw

    def _clear_lodging_reco(self) -> None:
        raw = getattr(self.conv, "slots", None)
        if isinstance(raw, dict) and "_lodging_reco" in raw:
            raw = dict(raw)
            raw.pop("_lodging_reco", None)
            self.conv.slots = raw

    _ADOPT_RECO_RE = re.compile(
        r"按你推荐|按推荐|第一个|第1个|随便|就按你|听你的|你决定|都可以|都行|还没定|没想好|无所谓"
    )

    def _maybe_adopt_lodging_reco(self, text: str, base: SlotsIn) -> SlotsIn | None:
        """上一轮推荐待表态 + 这轮是表态话术 → 采纳第一个候选（此刻才写槽位）。"""
        cands = self._lodging_reco_candidates()
        if not cands or not self._ADOPT_RECO_RE.search(text or ""):
            return None
        c = cands[0]
        confirmed = set(self._confirmed())
        dest = (base.destination or [None])[0]
        area = str(c.get("area") or "")
        label = str(c.get("label") or "")

        # 具体酒店候选优先：定位写起点（查不到就退回区域中心）
        if label:
            from app.agent import lodging_resolve
            from app.services import lodging as lodging_svc

            hit = lodging_svc.locate(label, dest)
            if hit:
                hotel_label = (hit.get("name") or "").strip() or label
                hit_area = lodging_resolve.area_of_district(hit.get("district") or "",
                                                            hit.get("city")) or area
                update: dict = {"origin": OriginIn(name=hotel_label, name_zh=hotel_label,
                                                   lat=hit["lat"], lng=hit["lng"], poi_id=None)}
                confirmed.add("origin")
                if hit_area and hit_area in slot_policy.LODGING_AREAS:
                    update["lodging_area"] = hit_area
                    confirmed.add("lodging_area")
                self._save_confirmed(confirmed)
                self._clear_lodging_reco()
                self._lodging_echo = templates.render("lodging.reco.adopted", self.locale,
                                                      raw=hotel_label)
                return base.model_copy(update=update)
            area = ""  # 定位失败：只按区域走；连区域都没有就放弃本次推荐

        # 区域级候选：走 _locate_area（区域中心点作为行程起点）
        if area and area in slot_policy.LODGING_AREAS:
            updated = self._locate_area(base, area, confirmed, reason="recommended")
            self._clear_lodging_reco()
            self._lodging_echo = templates.render("lodging.reco.adopted", self.locale, raw=area)
            return updated

        self._clear_lodging_reco()
        return None

    def _lodging_candidates(self, dest: str) -> list[dict]:
        """规范 A 第 4 点：候选来自 services/lodging 的真实数据，不临时编造。

        优先高德真实酒店（评分降序）；高德不可用/结果不足时退回区域级候选
        （静态中心点 + 一句理由）。候选里带 `area`（归一后的住宿区域，
        表态时写 lodging_area 用）。
        """
        from app.agent import lodging_resolve
        from app.services import lodging as lodging_svc

        out: list[dict] = []
        if lodging_svc.available() and dest:
            try:
                for h in lodging_svc.recommend(dest, limit=3):
                    area = (lodging_resolve.area_of_district(h.area) or
                            lodging_resolve.area_of_district("", h.area))
                    out.append({
                        "label": h.name, "area": area or "",
                        "reason": f"公开评分 {h.rating:g}，{(h.address or h.area or '').strip()}",
                    })
            except Exception:
                out = []
        if len(out) >= 2:
            return out[:3]
        # 区域级候选：按目的地给 2-3 个片区（有 amap 结果时补足到 3 个）
        for city, areas in self._CITY_AREA_CANDIDATES.items():
            if not dest or city[:2] != dest[:2]:
                continue
            for a, reason in areas:
                if any(c.get("area") == a for c in out):
                    continue
                out.append({"label": "", "area": a, "reason": reason})
                if len(out) >= 3:
                    break
            break
        return out[:3]

    async def _send_lodging_recommendations(self, base: SlotsIn) -> AsyncIterator[dict]:
        """规范 A：输出 2-3 个带理由的候选 + 兜底话术；本轮不写槽位、不进抽取。"""
        dest = (base.destination or [None])[0] or ""
        candidates = self._lodging_candidates(dest)
        self._save_awaiting_ask("lodging_area")
        if not candidates:
            yield self._ev("explain_delta", {
                "text": templates.render("lodging.reco.none", self.locale)
            })
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})
            return
        self._save_lodging_reco(candidates)
        yield self._ev("explain_delta", {
            "text": templates.render("lodging.reco.head", self.locale)
        })
        for i, c in enumerate(candidates, 1):
            label = str(c.get("label") or c.get("area") or "")
            yield self._ev("explain_delta", {
                "text": templates.render("lodging.reco.item", self.locale,
                                         n=str(i), label=label, reason=str(c.get("reason") or ""))
            })
        yield self._ev("explain_delta", {
            "text": templates.render("lodging.reco.footer", self.locale)
        })
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})

    # ---------------- 语义归一层 §⑤：LLM 归一化（规则失败后的 fallback） ----------------

    def _normalize_slot_with_llm(self, text: str, slot: str, *,
                                 question_key: str,
                                 enum_values: list[str]) -> dict | None:
        """按提示词 §5 骨架调 LLM 把用户原话归一到值域；失败返回 None（走规则兜底）。

        temperature=0、JSON 输出；三态：mapped（写枚举+回显）/ free（保留原文）/
        off_topic（不当本槽位回答）。LLM 任何失败都静默降级——归一层是增强，
        不能成为新的故障点。
        """
        raw = getattr(self.conv, "slots", None)
        confirmed_slots = {k: v for k, v in (raw or {}).items()
                           if isinstance(k, str) and not k.startswith("_")} if isinstance(raw, dict) else {}
        # 任务 7：归一结果缓存。只缓存 mapped / free 的确定结果；
        # off_topic 与需澄清（ask/value=null）不缓存——它们依赖上下文，不该跨轮复用。
        from app.agent.qa_router import normalize_question as _norm_q
        from app.core import kv as _kv

        cache_key = f"norm:v1:{self.locale}:{slot}:{_norm_q(text)}"
        cached = _kv.get(cache_key)
        if isinstance(cached, dict) and cached.get("status") in ("mapped", "free"):
            return cached
        prompt = (
            "你是旅行规划助手的槽位归一器。用户正在回答我们的提问，把他的话归一"
            "到给定的值域。不要聊天，只输出 JSON。\n"
            f"当前问题：{templates.render(question_key, self.locale)}\n"
            f"值域（封闭枚举）：{enum_values}\n"
            f"用户原话：{text}\n"
            f"已确认槽位：{confirmed_slots}\n"
            "规则：\n"
            "1. 先剥离修饰词（定了/住在/附近的X/旁边），只归一实义名称；\n"
            '2. 能映射到枚举值 → {"status":"mapped","value":"<枚举值>","display":"<回显语>"}\n'
            '3. 映射不出但确实是认真回答 → {"status":"free","value":"<原文实义部分>",'
            '"note":"<一句话说明将如何使用>"}\n'
            '4. 是闲聊/拒绝/跑题 → {"status":"off_topic"}\n'
            "5. 禁止编造不存在的酒店/地名；禁止输出枚举之外的 mapped 值；\n"
            '6. 地标归属不确定时用 {"status":"mapped","value":null,"ask":"<需要澄清的一点>"}'
        )
        import asyncio as _asyncio

        async def _call() -> str:
            from app.llm.agent import complete

            txt, _u = await complete([{"role": "user", "content": prompt}],
                                     json_mode=True, temperature=0.0, max_tokens=300)
            return txt

        try:
            import concurrent.futures as _cf
            import json as _json

            # _resolve_lodging 是同步方法，LLM 出口是异步：放到独立线程里跑
            # 独立事件循环（外层循环正在跑 SSE 生成器，不能 run_until_complete）。
            def _run() -> str:
                return _asyncio.run(_call())

            with _cf.ThreadPoolExecutor(max_workers=1) as _pool:
                body = _pool.submit(_run).result(timeout=15)
            body = body.strip()
            if body.startswith("```"):
                body = body.strip("`")
                body = body[body.find("{"):body.rfind("}") + 1]
            data = _json.loads(body)
            if isinstance(data, dict) and data.get("status") in ("mapped", "free"):
                _kv.set_ex(cache_key, data, 3600)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _locate_area(self, base: SlotsIn, area: str, confirmed: set[str], *, reason: str) -> SlotsIn:
        """把住宿区域写进槽位，并把行程起点挪到该片区中心。"""
        update: dict = {"lodging_area": area}
        center = slot_policy.lodging_area_origin(area)
        if center is not None:
            label, lat, lng = center
            update["origin"] = OriginIn(name=label, name_zh=label, lat=lat, lng=lng, poi_id=None)
            confirmed.add("origin")
        confirmed.add("lodging_area")
        self._save_confirmed(confirmed)
        return base.model_copy(update=update)

    def _apply_origin_target(self, origin) -> None:  # noqa: ANN001 - TripMention
        """把「从 X 出发」的 X 写进 `slots.origin`（解析不到坐标就不写，不猜）。

        为什么单独一个方法：出发地是**确定信息**，与「这一轮确认了哪个目的地」
        无关——「从桂林出发，还没想好去哪」也该立刻记住桂林。
        """
        if origin is None:
            return
        place = resolve_place(origin.canonical)
        if place is None:
            return
        _cn, lat, lng, label = place
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            raw = {}
        raw["origin"] = {"name": label, "name_zh": label,
                         "lat": lat, "lng": lng, "poi_id": None}
        confirmed = {str(x) for x in (raw.get("_confirmed") or [])}
        confirmed.add("origin")
        raw["_confirmed"] = sorted(confirmed)
        self.conv.slots = raw

    def _apply_trip_target(self, trip) -> None:  # noqa: ANN001 - TripObjectDecision
        """把对象决策的 confirm 结果写进会话槽位。

        - intent=destination → 写 destination（单目标 1 个城市；多目标为城市列表）
        - intent=lodging → 写 lodging_area，并把 origin 改成该片区中心
        - trip.origin_target 非空 → 顺带写 slots.origin
        """
        target = trip.target
        participants = tuple(getattr(trip, "participants", ()) or ())
        if target is None and not participants:
            return
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            raw = {}
        confirmed = {str(x) for x in (raw.get("_confirmed") or [])}
        update: dict = {}

        if trip.intent == "lodging":
            if target is None:
                return
            update["lodging_area"] = target.canonical
            confirmed.add("lodging_area")
            place = resolve_place(target.canonical)
            if place is not None:
                _cn, lat, lng, label = place
                update["origin"] = {"name": label, "name_zh": label,
                                    "lat": lat, "lng": lng, "poi_id": None}
                confirmed.add("origin")
        else:
            # destination 必须存**城市名**（`pois.city` 的口径），不能存用户原话。
            # 用户说「阳朔」时 canonical 是「阳朔」（保留原话便于回显），
            # 但阳朔是桂林下辖县——直接把「阳朔」写进 destination 会让
            # `load_candidates` 按城市过滤时一条都匹配不到，行程只剩 1 个站点
            # （实测：destination=['阳朔'] → 2 天只排出 1 站）。
            # `city_of_place` 知道行政归属，用它把县级/景区级地名映射到所属城市。
            marks = [target] if target is not None else list(participants)
            dests: list[str] = []
            for m in marks:
                city = city_of_place(m.canonical)
                if city and city not in dests:
                    dests.append(city)
            if not dests:
                return
            update["destination"] = dests[:3]
            update["max_cities"] = max(1, len(update["destination"]))
            confirmed.add("destination")
            # 切换目标 → 清掉旧目标相关的偏好，避免「改成北海」还带着阳朔的住宿区域
            if trip.changes_target:
                for key in self._SWITCH_CLEANUP:
                    if key in raw:
                        raw.pop(key, None)
                for key in ("lodging_area", "meal_pref"):
                    confirmed.discard(key)

        # 出发地（「从桂林出发去阳朔」）：与目的地同轮落地，下游首次追问就不再问它
        origin_target = getattr(trip, "origin_target", None)
        if origin_target is not None and "origin" not in update:
            place = resolve_place(origin_target.canonical)
            if place is not None:
                _cn, lat, lng, label = place
                update["origin"] = {"name": label, "name_zh": label,
                                    "lat": lat, "lng": lng, "poi_id": None}
                confirmed.add("origin")

        raw.update(update)
        raw["_confirmed"] = sorted(confirmed)
        raw["_trip_decision"] = {
            "kind": trip.kind,
            "target": target.canonical if target is not None else None,
            "targets": list(update.get("destination") or []),
            "intent": trip.intent,
            "changes_target": trip.changes_target,
        }
        self.conv.slots = raw

    def _current_destination(self) -> list[str]:
        """会话里已确认的目的地（供对象决策判断"是否在切换目标"）。"""
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return []
        dest = raw.get("destination")
        if isinstance(dest, list):
            return [str(x) for x in dest]
        return []

    def _pending_ask_slot(self) -> str | None:
        """当前正在等用户回答的追问项（无则 None）。

        用途：`_extract_with_llm` 判断"这句话是不是只答了当前追问项"，
        是则走规则快速通道，省掉 11-13 秒的 LLM 往返。

        优先读实例字段（同一请求内），否则读会话槽位里的 `_awaiting_ask`
        （跨请求持久化，用户答上一轮追问时命中）。
        """
        slot = getattr(self, "_last_ask_slot", None)
        if isinstance(slot, str) and slot:
            return slot
        raw = getattr(self.conv, "slots", None)
        if isinstance(raw, dict):
            persisted = raw.get("_awaiting_ask")
            if isinstance(persisted, str) and persisted:
                return persisted
        return None

    # -- 主流程 --

    async def run(self, input: dict) -> AsyncIterator[dict]:
        # 注入当前实例上下文（供模块级 _extract_with_llm 拿到预算/trace/记忆，测试 monkeypatch 不受影响）
        _ctx_token = _fsm_context.set(self)
        try:
            async for ev in self._safe_run(input):
                yield ev
        finally:
            try:
                _fsm_context.reset(_ctx_token)
            except ValueError:
                # FIX-19：客户端断开时本生成器被孤儿化，事件循环的 asyncgen finalizer 会
                # 在**另一个 Context** 里执行这段 finally，此时 reset(token) 必抛
                # ValueError（token 由原 Context 创建），并被 asyncio 记成
                # "Task exception was never retrieved"。断开路径本就不需要精确还原 token，
                # 直接置回默认值即可（ContextVar 是 per-Context 的，不会污染其他请求）。
                _fsm_context.set(None)

    async def _safe_run(self, input: dict) -> AsyncIterator[dict]:
        """run 的全局兜底：任何未捕获异常都转成 error 事件 + done，不让 SSE 断流。

        为什么必须有：SOLVE 阶段已有局部兜底，但**它之前的所有阶段**（RETRIEVE /
        choice 处理 / 槽位合并……）一旦抛异常，SSE 直接断流，用户只看到
        「生成中断，请重试」——既不知道原因，也不知道该重试还是该改需求（实测）。
        """
        try:
            async for ev in self._run_inner(input):
                yield ev
        except Exception as exc:
            from app.core.errors import ApiError as _ApiError

            logger.exception("fsm_unhandled", extra={"extra_fields": {"conv_id": getattr(self.conv, "id", None)}})
            if isinstance(exc, _ApiError):
                yield self._ev("error", {"code": exc.code, "message": exc.message})
            else:
                yield self._ev("error", {"code": "INTERNAL", "message": "服务内部错误，请重试；若持续失败请重启后端"})
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})

    async def _run_inner(self, input: dict) -> AsyncIterator[dict]:
        self._lodging_unrecognised = False
        self._lodging_answered = False
        # 语义归一层：住宿回显（映射命中的说明）与「还没定」真推荐的待发标记
        self._lodging_echo = ""
        self._lodging_reco_pending = False
        if input.get("conflict_choice"):
            self._clear_awaiting_ask()
            async for ev in self._run_conflict_choice(input["conflict_choice"]):
                yield ev
            return

        if input.get("choice"):
            # 已用选择器作答，清掉「等待裸数字归属」的上下文，避免下一句自由输入被误判。
            self._clear_awaiting_ask()
            async for ev in self._apply_choice_and_continue(input["choice"]):
                yield ev
            return

        # 结构化入口（首页五入口）：只有 action、没有自然语言文本。
        # 必须在「empty input」判空**之前**分派——否则点了入口只会拿到 VALIDATION_ERROR，
        # 用户看到的是「出错了」而不是推荐卡。
        action = input.get("action") if isinstance(input.get("action"), dict) else None
        if action is not None:
            async for ev in self._run_recommend(action, None, ""):
                yield ev
            return

        text = (input.get("text") or "").strip()
        if not text:
            yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "empty input"})
            return

        # 记下"上一轮在等哪个槽位"，供 _extract_with_llm 判断能否走规则快速通道。
        # 注意：**这里只读不清**——清空要等抽取结束后再做，否则快速通道判断时
        # 已经读不到 pending 值（实测：清了之后每轮仍走 LLM，慢 10 秒）。
        self._last_ask_slot = self._pending_ask_slot()
        # 确认卡的**文本**回答：点按钮走 choice，打字「就按这个生成」走这里。
        # 旧实现只会把它当普通文本再抽一遍槽位 →「理解可能不准」+ 确认卡复读（实测）。
        if self._pending_ask_slot() in ("confirm", "add_more"):
            if re.search(r"就按这个|按这个生成|直接生成|生成吧|开始生成|可以生成|就这么排|确定|确认|可以了|没问题", text):
                self._clear_awaiting_ask()
                async for ev in self._continue_after_slots(force=True):
                    yield ev
                return
            if re.search(r"还要补充|还要加|再加|补充一下|先不加|我再想想|再改改|改一下|还要改", text) \
                    and self._pending_ask_slot() == "confirm":
                # 点「还要补充」按钮后回到这里的话术由 choice 分支发；纯文本也要同样接住
                self._save_awaiting_ask("add_more")
                yield self._ev("explain_delta", {"text": templates.render("confirm.addMore.hint", self.locale)})
                yield self._ev("done", {"message_id": 0, "latency_ms": 0,
                                        "awaiting_user": True, "await": "add_more"})
                return
            # 补充内容：把认得出的景点锁进 must_visit，再重出**更新后**的确认卡。
            # 旧实现把「我还想去芦笛景区」当普通文本抽取 → 什么都没写 → 原卡
            # 原样重弹（用户看起来是死循环，实测）。
            _dest = (self._base_slots().destination or [])
            supplement = _find_supplement_pois(self.db, text, cities=_dest)
            if supplement:
                base = self._base_slots()
                merged = sorted(set(base.must_visit) | {pid for pid, _nm in supplement})
                self._save_slots(base.model_copy(update={"must_visit": merged}))
                self._save_confirmed(self._confirmed() | {"must_visit"})
                self._clear_awaiting_ask()
                yield self._ev("explain_delta", {
                    "text": templates.render(
                        "confirm.supplement.ok", self.locale,
                        names="、".join(nm for _pid, nm in supplement)),
                })
                async for ev in self._continue_after_slots():
                    yield ev
                return
            if re.search(r"想去|想加|还想|加个|顺便|再去", text):
                # 有补充意图但没认出点位 → 引导，而不是静默重弹同一张卡
                self._save_awaiting_ask("add_more")
                yield self._ev("explain_delta", {"text": templates.render("confirm.supplement.unknown", self.locale)})
                yield self._ev("done", {"message_id": 0, "latency_ms": 0,
                                        "awaiting_user": True, "await": "add_more"})
                return

        base = self._base_slots()

        # 住宿推荐表态（规范 A 第 3 点）：上一轮给了候选，这轮「按你推荐的/第一个/随便」
        # → 采纳第一个候选并回显；槽位此刻才写。必须在 _resolve_lodging 之前：
        # 「随便/你推荐」会被 classify 判成 undecided → 又发一轮推荐（死循环）。
        _adopted = self._maybe_adopt_lodging_reco(text, base)
        if _adopted is not None:
            base = _adopted
            self._lodging_answered = True

        # 住宿：用户说了具体酒店 → 以用户为准（查坐标作为行程起点）；说「还没定」→
        # 给真实推荐候选（不写槽位）；说不上来 → 保留原文继续推进（三态 unmappable）。
        # 必须在意图路由之前：
        # ① 抽取只认 6 个封闭区域，具体酒店名永远对不上（实测「定了象山酒店」被反复追问）；
        # ② 「你推荐」会命中推荐意图，把一句住宿回答带进推荐卡分支（实测）。
        _lodging = self._resolve_lodging(text, base, self._pending_ask_slot())
        if _lodging is not None:
            base = _lodging
            self._lodging_answered = True
        # 语义归一层 §④：映射/归一命中要回显，让用户知道系统理解成了什么
        if self._lodging_echo:
            yield self._ev("explain_delta", {"text": self._lodging_echo})
            self._lodging_echo = ""
        # 规范 A：还没定 → 发真实推荐列表，本轮不写槽位、不进抽取、不计追问轮次
        if self._lodging_reco_pending:
            self._lodging_reco_pending = False
            async for ev in self._send_lodging_recommendations(base):
                yield ev
            return

        # ---- 问答轨早判定（改造任务 6）----
        # 必须在行程对象决策之前：decide_trip_object 会把问句里的地名（如「西街」）
        # 误判成新目的地并写进 slots。问答轨纪律要求不写槽位、不计轮次，
        # 因此先用 IntentRouter 识别 fact_query / plan_chitchat 并短路。
        # 住宿回答优先（上面已处理），不被问答轨抢走。
        if not self._lodging_answered:
            from app.agent import qa_router

            _early_intent = IntentRouter().resolve(text, self._snapshot())
            _early_kind = str(_early_intent.payload.get("kind") or "")
            # 复合问法：推荐信号 + 其他工具信号（如「天气怎么样，顺便推荐景点」）
            # → 送进多步图，让规划器同时处理，而不是被推荐快路径整体抢走丢掉另一半。
            _compound = _early_intent.intent == "recommend" and qa_router.has_other_tool_signal(text)
            if _early_intent.intent == "fact_query" or _compound or (
                _early_intent.intent == "general_chat"
                and _early_kind in ("plan_chitchat", "travel_chat")
            ):
                async for ev in self._run_qa(text, _early_intent):
                    yield ev
                return

        # 意图路由（落地设计 §5）：拒绝词结算优先，作废上轮待确认任务
        # ---- 行程对象决策（移植 DSA 子句级四态）----
        # 必须在 IntentRouter.declined **之前**判：整句拒绝会把
        # 「不要桂林，去阳朔」整体作废，而用户明明说了想去阳朔。
        # 子句级判定能给出 confirm(阳朔)，这才是用户想要的。
        trip = decide_trip_object(text, self._current_destination())
        if trip.kind == "clarify":
            # clarify 是**最后手段**（任务 2.3）：用户已经说了任何具体字段
            # （天数 / 人数 / 预算 / 时间 / 用餐 / 住宿 / 偏好）就说明他不是在
            # 「随便说说一个地名」，此时用固定文案挡住他，体感就是「听不懂人话」。
            # 放行成 maintain，交给下游抽取（LLM / 规则）理解。
            if slot_policy.has_any_slot_signal(text):
                trip = TripObjectDecision("maintain")
            else:
                # 固定澄清短路：零 LLM、零工具、零求解（对齐 DSA clarification）
                yield self._ev("done", {
                    "message_id": 0, "latency_ms": 0, "awaiting_user": True,
                    "clarification": True,
                    "clarification_key": f"clarify.trip.{trip.clarify_reason or 'notSpecified'}",
                })
                return
        if trip.kind == "compare":
            # 显式比较：不隐式二选一，追问先玩哪个。
            # 选项直接用 participants 的原话构造（不能用 CITY_CHOICES 过滤：
            # 「阳朔」不在城市表里，过滤会把用户说的选项漏掉）。
            compare_opts = []
            for m in trip.participants[:3]:
                code = next((c for c, cn in slot_policy.CITY_CHOICES
                             if cn == m.canonical or cn[:2] == m.canonical), None)
                label_key = f"ask.city.opt.{code}" if code else "ask.city.opt.any"
                compare_opts.append({"label_key": label_key, "value": [m.canonical]})
            yield self._ev("ask", {
                "slot": "destination",
                "question_key": "clarify.trip.compare",
                "options": compare_opts,
            })
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})
            return

        # confirm：明确提到目标 → 先写进槽位（不等 LLM 抽）。
        # 为什么必须先写：LLM 抽取在 glm-4-flash 上要 10 秒，
        # 而「去桂林」这种话的意图是确定的；先写进去能让后续追问直接用上，
        # 也避免"判定出 confirm 却没生效"的空转。
        # 多目的地（participants 非空、target 为空）同样要先写，否则
        # 「桂林和阳朔都想去」被判成 confirm 却什么都没落下。
        if trip.kind == "confirm" and (trip.target is not None or trip.participants):
            self._apply_trip_target(trip)
        elif trip.origin_target is not None:
            # 只给了出发地（「从桂林出发」）：目的地下游继续追问，出发地先落地
            self._apply_origin_target(trip.origin_target)

        router = IntentRouter()
        intent = router.resolve(text, self._snapshot())
        if intent.declined:
            yield self._ev("done", {"message_id": 0, "latency_ms": 0,
                                    "awaiting_user": False, "settled": "declined"})
            return

        # 话题边界（语义归一层 规范 B）：三类跑题短路返回。
        # 不走抽取、不走 _ask_or_wait 的轮次计数、不动 slots——否则问一句
        # 「你是什么模型」就会触发「理解可能不准」并消耗住宿追问的轮次（规范 B 实测缺陷）。
        # 口径（i18n 四语在前端 clarify.chat.*）：
        # - identity：统一口径，不透露内部实现，答完拉回；
        # - plan_chitchat：**问答轨**——一跳工具路由 → 工具执行 → 带出处回答 / 兜底；
        # - off_topic：一句婉拒 + 拉回。
        # 拉回不重发问句：上一轮的 ask 卡仍挂在会话里（awaiting），用户直接回答即可接上。
        chat_kind = str(intent.payload.get("kind") or "")
        # 问答轨已在行程对象决策前短路（见上方早判定）；这里只处理 identity/off_topic/greeting。
        # 问候必须走**普通助手气泡**（explain_delta → 前端 cw__say），与其它回答同一种
        # 呈现；旧实现把它塞进 clarification 气泡，样式与开场问候不一致（实测反馈）。
        if intent.intent == "general_chat" and chat_kind == "greeting" and not self._lodging_answered:
            yield self._ev("explain_delta", {"text": templates.render("chat.greeting", self.locale)})
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})
            return
        if intent.intent == "general_chat" and chat_kind and not self._lodging_answered:
            yield self._ev("done", {
                "message_id": 0, "latency_ms": 0, "awaiting_user": True,
                "clarification": True,
                "clarification_key": f"clarify.chat.{chat_kind}",
            })
            return

        if intent.needs_clarify:
            yield self._ev("warning", {"code": "INTENT_UNCERTAIN",
                                       "message": templates.render("warn.understanding", self.locale),
                                       "refs": []})

        # 结构化推荐（自然语言路径）：首页「景点 / 文化 / 住宿 / 美食」入口即使不走 action，
        # 「推荐桂林必去景点」这类话也该走推荐而不是排程。
        # 此前 intent.intent 从未被读取——不管用户说「推荐景点」还是「帮我排行程」，
        # 走的都是同一条排程链路，点入口等于点「开始规划」。
        #
        # 例外（实测缺陷）：用户正在回答某个追问，「你推荐 / 还没定」被推荐信号命中 →
        # 整轮被带去景点推荐流，追问上下文直接丢失，再答「按你推荐的来」仍重复推同一份。
        # 这类「把决定权交给助手」的应答必须留在当前追问上，由下面的 assumed 机制处理。
        _defer_to_pending = bool(self._pending_ask_slot()) and slot_policy.is_defer_answer(text)
        if intent.intent == "recommend" and not self._lodging_answered and not _defer_to_pending:
            async for ev in self._run_recommend(None, intent, text):
                yield ev
            return

        yield self._state_ev("EXTRACT")
        declared = self.locale
        detected, confidence = locale_mod.detect(text)
        if locale_mod.should_auto_switch(detected, declared, confidence, text):
            # 用户整句在用另一门语言说话 → **这个会话就切过去**，后续追问、确认卡、
            # 解释文本都用他的语言。旧行为只发一个 retry_once 事件（没有消费方），
            # 于是中文用户永远收到越南语追问——体感是「它听不懂我说话」。
            yield self._ev("locale", {"detected": detected, "declared": declared,
                                      "action": "auto_switch"})
            if detected in _LOCALES:
                self.locale = cast(Locale, detected)
                raw = dict(getattr(self.conv, "slots", None) or {})
                raw["locale"] = detected
                self.conv.slots = raw
                # base 在本段之前创建：不跟着切的话，merge 会把旧语种写回去（实测 vi-VN 复活）
                base = base.model_copy(update={"locale": detected})
            declared = self.locale
        else:
            act = locale_mod.compare(detected, declared, confidence)
            if act["action"] != "none":
                yield self._ev("locale", {"detected": detected, "declared": declared,
                                          "action": act["action"]})

        # ---- 抽取：增量合并，绝不整体覆盖会话已有槽位 ----
        # base 已在住宿解析处创建（可能已带上用户指定的酒店/区域），这里不再重读——
        # 重读会把刚解析出的住宿结果丢掉（那时 conv.slots 只落了 _confirmed，没有槽位值）。
        # 「上一轮在等哪个槽位」必须在抽取**之前**读出来：`_clear_awaiting_ask()` 会清掉它。
        awaiting_slot = self._pending_ask_slot()
        slots, provided = await self._extract(text, base, declared)
        # 抽取已完成，上一轮的"待答槽位"标记到此失效（无论成功与否）
        self._clear_awaiting_ask()
        # 用户只是在应答（「是的 / 好的 / 先用默认」）时，抽取本来就抽不出字段——
        # 这不是"没听懂"，不该弹「理解可能不准」的警告（截图里那条黄条就是这么来的）。
        plain_agreement = slot_policy.is_agreement(text)
        # 「还没定 / 你推荐」同样不是"没听懂"：这是把决定权交给助手的应答。
        defer_to_pending = slot_policy.is_defer_answer(text) and bool(awaiting_slot)
        if slots is None:
            # 本轮已经在答住宿（并成功落定）→ 不算「没听懂」
            if not plain_agreement and not defer_to_pending and not self._lodging_answered:
                yield self._ev("warning", {"code": "UNDERSTANDING_UNCERTAIN",
                                           "message": templates.render("warn.understanding", declared),
                                           "refs": []})
            slots, provided = base, set()
        else:
            slots = slot_policy.merge_extraction(base, slots, provided, locale=declared)
        if self.anon:
            slots = slots.model_copy(update={"days": 2})
            provided = provided | {"days"}

        # 「问一次可跳过」的附加项：用户回「是的 / 好的 / 先用默认」= 同意采用当前值。
        #
        # 为什么必须有这段：附加项（start_time 等）的问句是「几点出发？」，
        # 用户回「是的」时规则抽取理解不了、LLM 也常返回空 → missing 里仍有该项
        # → 同一个问题被无限重复（实测「09:00」被连问两遍，用户答「是的」还在问）。
        # 这里把「同意」翻译成「采用当前值 + 记入 assumed」，让流程往前走。
        agreed_slot: str | None = None
        if awaiting_slot in slot_policy.ASSUMED_EXTRA and not self._lodging_answered and (
            slot_policy.is_agreement(text) or defer_to_pending
        ):
            slots = slot_policy.apply_assumption(slots, awaiting_slot, today_iso=_today_iso())
            agreed_slot = awaiting_slot
            provided = provided - {awaiting_slot}

        # start_time 是「问一次可跳过」的附加项：只有用户**文本里真的提到时间**才算已确认。
        # 不这么做的话，LLM 看到 slots 里已有默认值 09:00 就会把它报进 provided，
        # 追问永远不触发（实测：真实链路下确认卡直接出现，用户没被问过几点出发）。
        # 例外：上一句「是的」已经把它记进 assumed（上面那段），那是用户显式同意。
        if "start_time" in provided and not slot_policy.mentions_time(text) \
                and agreed_slot != "start_time":
            provided = provided - {"start_time"}

        # 低置信字段不静默采用：并入未确认集合，交给完整性判定转追问
        low = self._low_confidence(provided)
        confirmed = (self._confirmed() | provided) - low
        if low:
            yield self._ev("warning", {"code": "SLOT_LOW_CONFIDENCE",
                                       "message": templates.render("warn.understanding", declared),
                                       "refs": sorted(low)})

        # 兜底：这句话里已经出现了城市/片区名，就不该再问「想去哪个城市」。
        # 空转的成因是两个写入口都没落：对象决策判成 lodging 时只写 lodging_area，
        # 而 LLM 又可能不报 destination —— 于是缺项里冒出一个用户刚说过的东西
        # （实测：说「到桂林玩三天」，下一句问「你想去哪个城市」）。
        if not slots.destination:
            named = cities_in_text(text)
            if named:
                slots = slots.model_copy(update={
                    "destination": named[:3],
                    "max_cities": max(1, min(3, len(named))),
                })
                confirmed = confirmed | {"destination"}

        self._save_slots(slots)
        self._save_confirmed(confirmed)
        # 必须在 `conv.slots = ...` **之后**写 assumed：那一步会用 SlotsIn 的 dump
        # 整体替换字典，先写会被覆盖掉（实测「是的」之后仍被重复追问，就是这个顺序问题）。
        # 只记 assumed、不记 confirmed：用户说的是"就按你说的"，不是"我要 9 点"。
        if agreed_slot is not None:
            self._mark_assumed(agreed_slot)

        missing = slot_policy.missing_slots(slots, confirmed, anon=self.anon,
                                            assumed=self._assumed())
        # assumed：本次结果用到了哪些默认值（前端据此标注「按默认假设生成」）
        assumed = slot_policy.assumed_slots(slots, confirmed, assumed=self._assumed())

        if missing:
            # 信息不完整（含 start_time 这类附加追问项）：只追问，**不发 slots 需求卡**。
            # 需求卡是「确认」用的，每轮都弹会让用户觉得被反复打断（本次改造的核心）。
            # 追问本身已带上已识别的槽位摘要（ask 事件的 slot 上下文），信息不会丢。
            # 附加项（start_time）也走这里：问一次 → 用户答了或选「先用默认」→ 才进确认卡。
            async for ev in self._ask_or_wait(missing, slots=slots, assumed=assumed):
                yield ev
            return

        # 信息齐备（含附加项已答/已跳过）：出唯一一张需求确认卡，再询问「是否还要补充」。
        # 此时 missing 必然为空，SlotCard 会正常渲染。
        yield self._ev("slots", {"slots": slots.model_dump(), "missing": [], "assumed": assumed})
        async for ev in self._confirm_or_add(slots):
            yield ev

    async def _confirm_or_add(self, slots: SlotsIn) -> AsyncIterator[dict]:
        """信息齐备后的收尾：出确认卡 + 主动询问「还需要添加吗」。

        即使用户之后随时可以再补充，这里也必须问一次——
        否则用户不知道「现在给的是完整的」，也不知道下一步会发生什么。
        """
        # 持久化等待项：下一轮用户打字「就按这个生成」也能认出来（点按钮走 choice，打字走文本）
        self._save_awaiting_ask("confirm")
        yield self._ev("ask", self._confirm_ask_payload())
        yield self._ev("done", {"message_id": 0, "latency_ms": 0,
                                "awaiting_user": True, "await": "confirm"})

    def _confirm_ask_payload(self) -> dict:
        """确认卡：让用户明确选择「就按这个生成」还是「还要补充」。

        i18n key 命名必须与前端 locale 结构严格一致，否则 `$t(label_key)` 查不到，
        按钮会显示原始 key（用户看起来像"点了没反应"）：
        - `ask.confirmQ`          → 问句（字符串）
        - `ask.confirm.opt.*`     → 两个选项（confirm 是对象，承载 .opt.*）
        """
        return {
            "slot": "confirm",
            "question_key": "ask.confirmQ",
            "options": [
                {"label_key": "ask.confirm.opt.generate", "value": {"__confirm__": True}},
                {"label_key": "ask.confirm.opt.add", "value": {"__add_more__": True}},
            ],
        }

    async def _extract(self, text: str, base: SlotsIn, locale: str) -> tuple[SlotsIn | None, set[str]]:
        """跑一次抽取并返回 (槽位, 本轮明确提供的字段)。

        LLM 路径优先；失败或未标注 `provided` 时退回规则抽取并推断字段。
        """
        global _last_extraction
        # 每次抽取前清空，避免读到上一轮的残留（含测试 monkeypatch 掉
        # _extract_with_llm、不会写该变量的情况）。
        _last_extraction = None
        slots = await _extract_with_llm(text, base, locale)
        if slots is not None:
            info = _last_extraction
            if info is not None and info.provided:
                return slots, set(info.provided)
            return slots, slot_policy.infer_confirmed(slots, text, base=base)

        slots, understood = extract_slots_rules(text, base, self.db)
        if not understood:
            # 追问阶段用户只回一个裸数字（「3」「2」「500」）：规则抽取命中不了，
            # 按当前追问项归属后返回，否则会被判成「理解不准」并原地重问（死循环）。
            filled = base.model_copy(deep=True)
            pending = self._pending_ask_slot()
            if pending and apply_bare_answer(filled, text, pending):
                return filled, {pending}
            return None, set()
        return slots, slot_policy.infer_confirmed(slots, text, base=base)

    def _low_confidence(self, provided: set[str]) -> set[str]:
        """从最近一次抽取里挑出置信度低于阈值的字段（未给分的字段视为可信）。"""
        info = _last_extraction
        if info is None or not info.confidence:
            return set()
        threshold = getattr(get_settings(), "slot_confidence_threshold", 0.6)
        return {name for name in provided
                if info.confidence.get(name) is not None and info.confidence[name] < threshold}

    def _base_slots(self) -> SlotsIn:
        raw = getattr(self.conv, "slots", None)
        if raw is None:
            return SlotsIn(locale=self.locale, start_date=_today_iso())
        if isinstance(raw, SlotsIn):
            return raw
        return SlotsIn(**raw)

    def _snapshot(self):
        """构造意图路由所需的轻量快照（携带当前行程 id，供 itinerary_adjust 判定）。"""
        slots = self._base_slots()
        itinerary_id = None
        raw = getattr(self.conv, "slots", None)
        if isinstance(raw, dict) and raw.get("itinerary_id") is not None:
            itinerary_id = int(raw["itinerary_id"])
        return _LightSnapshot(itinerary_id=itinerary_id, slots=slots.model_dump())

    def _build_scope(self) -> TravelScope:
        """构建本轮 TravelScope（落地设计 §6.2）。"""
        slots = self._base_slots()
        allowed = set(int(x) for x in (slots.must_visit or []))
        return TravelScope(
            active_origin=slots.origin.model_dump() if slots.origin else None,
            allowed_pois=allowed,
            locked_pois=set(int(x) for x in (slots.must_visit or [])),
            confirmed_slots=slots.model_dump(),
            strict=True,
        )

    def _recall_memory(self) -> list[dict]:
        """召回长期记忆并标注"仅作参考"；无 DB 或未开启时安全返回空。

        注意：抽取 prompt **不再**调用本方法（改由 `context_builder` 内部按 P5 规则
        取 ≤2 条并过滤行程参数摘要）。这里保留给排障/后续模块使用。
        """
        try:
            if self.db is None or self.user_id is None:
                return []
            return self.memory.recall(self.db, self.user_id, keywords=[])
        except Exception:
            return []

    # ---- 槽位确认状态：存在会话 slots 的两个保留键里，随会话快照一起持久化 ----
    #
    # `_confirmed`：用户已明确提供的槽位名（跨轮累积，解决「第二轮把天数冲掉」）。
    # `_assumed`  ：用户显式同意「先用默认值」的槽位名（用于界面标注，不再追问）。
    # 用下划线前缀避免与业务槽位名冲突，也不会被 SlotsIn 校验拒绝（extra 默认忽略）。

    def _confirmed(self) -> set[str]:
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return set()
        return {str(x) for x in (raw.get("_confirmed") or [])}

    def _assumed(self) -> set[str]:
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return set()
        return {str(x) for x in (raw.get("_assumed") or [])}

    def _known_slots_text(self) -> str:
        """把已确认槽位渲染成一行行中文（诊断用，**不再进抽取 prompt**）。

        抽取上下文改由 `app/agent/context_builder.py` 构造（带预算与优先级裁剪），
        这里保留一个只读快照，供排障时快速看清「系统认为已经知道什么」。
        """
        slots = self._base_slots()
        confirmed = self._confirmed()
        lines: list[str] = []
        if "days" in confirmed or slots.days != 1:
            lines.append(f"- days（天数）：{slots.days}")
        if slots.origin is not None:
            lines.append(f"- origin（出发地）：{slots.origin.name_zh or slots.origin.name}")
        p = slots.party
        if "party" in confirmed or p.adults > 1 or p.elders > 0 or p.children > 0:
            lines.append(f"- party（同行人）：成人 {p.adults} / 老人 {p.elders} / 儿童 {p.children}")
        if slots.start_date:
            lines.append(f"- start_date（出发日期）：{slots.start_date}")
        if slots.start_time:
            lines.append(f"- start_time（出发时间）：{slots.start_time}")
        if slots.budget_cny is not None:
            lines.append(f"- budget_cny（预算）：{slots.budget_cny}")
        if slots.diet:
            lines.append(f"- diet（忌口）：{', '.join(slots.diet)}")
        if slots.interests:
            lines.append(f"- interests（兴趣）：{', '.join(slots.interests)}")
        if slots.must_visit:
            lines.append(f"- must_visit（必去点位 id）：{', '.join(str(x) for x in slots.must_visit)}")
        lines.append(f"- rhythm（节奏）：{slots.rhythm}")
        return "\n".join(lines)

    def _save_confirmed(self, confirmed: set[str]) -> None:
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return
        raw["_confirmed"] = sorted(confirmed)
        self.conv.slots = raw

    def _save_awaiting_ask(self, slot: str) -> None:
        """把「正在等哪个槽位」写进会话槽位（跨请求持久化）。

        下一轮用户短答时，`_pending_ask_slot()` 读它决定是否走规则快速通道。
        与 `_confirmed` / `_assumed` 同一存放方式，不额外加表。
        """
        self._last_ask_slot = slot
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return
        raw["_awaiting_ask"] = slot
        self.conv.slots = raw

    def _clear_awaiting_ask(self) -> None:
        self._last_ask_slot = None
        raw = getattr(self.conv, "slots", None)
        if isinstance(raw, dict) and "_awaiting_ask" in raw:
            raw.pop("_awaiting_ask", None)
            self.conv.slots = raw

    def _mark_assumed(self, slot: str) -> None:
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return
        assumed = {str(x) for x in (raw.get("_assumed") or [])}
        assumed.add(slot)
        raw["_assumed"] = sorted(assumed)
        self.conv.slots = raw

    #: 不参与 `SlotsIn` 校验、但必须跨轮保留的会话保留键。
    #: `slots.model_dump()` 只会输出 SlotsIn 的字段，直接赋值会把它们**整体冲掉**
    #: （实测：答完 start_time 再答 lodging_area，`_assumed` 里的 start_time 消失，
    #: 于是 start_time 又被判成缺失 → 与 lodging_area 交替反复追问，死循环）。
    _RESERVED_KEYS: tuple[str, ...] = (
        "_confirmed", "_assumed", "_awaiting_ask", "_ask_counts",
        "_last_task", "_trip_decision", "_active_trip",
        # 语义归一层（规范 A）：待用户表态的住宿推荐候选
        "_lodging_reco",
    )

    def _save_slots(self, slots: SlotsIn) -> None:
        """写入业务槽位，同时保留所有 `_` 前缀的会话保留键。"""
        raw = getattr(self.conv, "slots", None)
        reserved = {k: v for k, v in raw.items() if k in self._RESERVED_KEYS} \
            if isinstance(raw, dict) else {}
        merged = slots.model_dump()
        merged.update(reserved)
        self.conv.slots = merged

    async def _ask_or_wait(self, missing: list[str], *,
                           slots: SlotsIn | None = None,
                           assumed: list[str] | None = None) -> AsyncIterator[dict]:
        """按 ASK_ORDER 追问第一个缺失项：**直接问，不弹候选卡**。

        用户两次反馈合并后的口径：
        1. 「不要给出选项，而是直接问」——普通追问的选项卡全部去掉；
        2. 「为什么还是这么多景点让用户选择？直接去掉」——**出发地候选卡也去掉**。

        第 2 点尤其重要：出发地原先会列出全库 active POI（最多 200 条景区）
        让用户点选，列表本身就是负担。现在改成问「你从哪出发？」，用户打字答
        「桂林」即可，由 `slot_policy.city_origin()` 解析成该市地理中心坐标。

        边界：
        - 出发地仍**不给默认值**（§5.4 禁止）——问句照问，答不出就继续问；
        - 硬必填（origin/days/party）追问不设轮次上限；
        - **附加项最多问 2 次**：它们不阻塞求解，问第三遍就是骚扰。
          实测「几点出发？」被连问两遍、用户答「是的」还在问——那种死循环比
          「静默采用默认值」糟得多，所以第 3 次直接采用默认值并标注 assumed。
        - `ask` 事件保留 `slot`/`question_key`/`summary`；附加项额外带一个
          「先用默认」选项（见 `_ask_payload`）。
        """
        slot = missing[0]

        # 附加项问够 2 次仍没答上 → 采用默认值继续，不再重复追问（防死循环）
        if slot in slot_policy.ASSUMED_EXTRA and self._ask_round_for(slot) >= 2:
            base = slots if slots is not None else self._base_slots()
            updated = slot_policy.apply_assumption(base, slot, today_iso=_today_iso())
            self._save_slots(updated)
            self._mark_assumed(slot)
            # 不写 confirmed：这是系统代选的默认值，不是用户给的值。
            async for ev in self._continue_after_slots():
                yield ev
            return
        self._ask_round_bump()
        self._ask_round_for_bump(slot)
        # 追问纪律（语义归一层 §⑤）：同一槽位**逐字原句最多出现一次**。
        # 第 2 问必须换策略：换问句（摊开可选项 + 明确说可直接打字/可跳过），
        # 且**不再发任何警告条**——「没认出 + 原句复读」在用户眼里就是一次纯否定。
        # 复读的判定不是「内容相同」而是「用户没有获得任何新信息」。
        is_retry = self._ask_round_for(slot) >= 2  # 刚 bump 过：首问=1，第 2 问=2
        if slot == "lodging_area" and self._lodging_unrecognised and not is_retry:
            yield self._ev("warning", {"code": "LODGING_NOT_RECOGNISED",
                                       "message": templates.render("warn.lodging", self.locale),
                                       "refs": []})
        summary = self._slot_summary(slots, assumed or []) if slots is not None else None
        ask = self._ask_payload(slot)
        if is_retry:
            # 前端 i18n 键空间：ask.<slot> 是字符串，retry 文案放 ask.retry.<slot>（避免同键冲突）
            ask["question_key"] = f"ask.retry.{slot}"
        if summary is not None:
            ask["summary"] = summary
        # 记下"正在等哪个槽位"：下一轮用户短答时据此走规则快速通道（省 11-13 秒）
        self._last_ask_slot = slot
        self._save_awaiting_ask(slot)
        yield self._ev("ask", ask)
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})

    @staticmethod
    def _slot_summary(slots: SlotsIn, assumed: list[str]) -> dict:
        """追问时随附的「已了解」摘要（只放已确认的非空项，前端做轻量展示）。

        为什么要有它：多轮追问时用户每轮都像从零开始——不知道系统记住了什么。
        这条摘要让每轮都能看到「已了解：桂林 · 2 天 · 2 成人」，形成连续感。

        只放**非空**项：空值放进去会让前端渲染出「天数：1」这种默认值，
        用户会误以为那是自己说过的。
        """
        party = slots.party
        out: dict = {
            "days": slots.days,
            "party": {"adults": party.adults, "elders": party.elders, "children": party.children},
        }
        if slots.origin is not None:
            out["origin"] = slots.origin.name_zh or slots.origin.name
        if slots.budget_cny is not None:
            out["budget_cny"] = slots.budget_cny
        if slots.start_date:
            out["start_date"] = slots.start_date
        if slots.start_time:
            out["start_time"] = slots.start_time
        # 多城/住宿/用餐：这三项是后续追问的主体，必须回显，
        # 否则用户答完城市后下一轮问住宿时看不到"已经知道城市了"
        if slots.destination:
            out["destination"] = list(slots.destination)
        if slots.lodging_area:
            out["lodging_area"] = slots.lodging_area
        if slots.meal_pref:
            out["meal_pref"] = list(slots.meal_pref)
        if assumed:
            out["assumed"] = list(assumed)
        return out

    def _ask_round(self) -> int:
        return int(getattr(self.conv, "ask_round", 0) or 0)

    def _ask_round_bump(self) -> None:
        self.conv.ask_round = self._ask_round() + 1

    def _ask_round_for(self, slot: str) -> int:
        """某个槽位**已经被问过几次**（跨轮累计，存在会话 slots 的保留键里）。

        用途：附加项（可跳过）问够 2 次就不再问，直接采用默认值。
        为什么不复用 `ask_round`：那是"本轮问了几次"的计数器（每轮重置），
        判断不了"同一个问题被重复了几遍"。
        """
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return 0
        counter = raw.get("_ask_counts")
        if not isinstance(counter, dict):
            return 0
        try:
            return int(counter.get(slot, 0) or 0)
        except (TypeError, ValueError):
            return 0

    def _ask_round_for_bump(self, slot: str) -> None:
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return
        counter = raw.get("_ask_counts")
        if not isinstance(counter, dict):
            counter = {}
        counter[slot] = self._ask_round_for(slot) + 1
        raw["_ask_counts"] = counter
        self.conv.slots = raw

    def _ask_payload(self, slot: str) -> dict:
        """构造单个槽位的追问载荷：**只给问句，不给选项**。

        用户明确反馈过「不要给出选项，而是直接问」：
        - 选项把简单问题变成"读 4 个按钮再点一个"，认知成本高于直接打字；
        - 前端渲染选项是一次额外点击，交互链更长；
        - 用户本来就会自然语言回答（"两天""4 个人""早上 9 点"）。

        `options` 保留为空数组（不是删字段）：前端 `AskCard` 用 `v-for` 渲染，
        空数组即只显示问句，无需改前端协议。

        **附加项（可跳过）怎么退出？** 不靠按钮，靠文本：
        用户说「是的 / 好的 / 先用默认 / 不用了」由 `slot_policy.is_agreement`
        识别为同意采用当前值（见 `_run_inner`）；连问 2 次仍未答则自动采用默认值
        （见 `_ask_or_wait`）。这样既守住了「不给选项」，又不会把用户困在
        同一个问题里——截图里那个「09:00」问两遍的死循环就是这么来的。

        例外是**确认卡**（`_confirm_ask_payload`）：那是二选一的决策
        （生成 / 还要补充），选项本身就是答案，保留。
        """
        return {"slot": slot, "question_key": f"ask.{slot}", "options": []}

    async def _apply_choice_and_continue(self, choice: dict) -> AsyncIterator[dict]:
        # 作用域守卫：choice 只允许 slot/value 两个键；其余顶层键（如直接塞 days/origin/party）
        # 视为试图绕过用户确认流程改写槽位，拒绝（落地设计 §6.2 规则 2）
        if set(choice.keys()) - {"slot", "value"}:
            yield self._ev("error", {"code": "SCOPE_VIOLATION", "message": "不得直接修改已确认槽位"})
            return
        slot, value = choice.get("slot"), choice.get("value")
        base = self._base_slots()
        confirmed = self._confirmed()

        # 「确认生成」：用户看过需求卡后明确同意 → 进入求解（跳过追问）。
        if slot == "confirm":
            if isinstance(value, dict) and value.get("__confirm__"):
                async for ev in self._continue_after_slots(force=True):
                    yield ev
                return
            # 「还要补充」：不出行程，回到对话继续等用户输入。
            # 旧实现只发一个 done（前端对 await:add_more 无渲染）→ 看起来卡死；
            # 且不清等待项 → 下一句补充文本被当成确认卡的答案再抽一遍。
            # 现在显式切换到 add_more 等待态 + 给出引导话术。
            if isinstance(value, dict) and value.get("__add_more__"):
                self._save_awaiting_ask("add_more")
                yield self._ev("explain_delta", {"text": templates.render("confirm.addMore.hint", self.locale)})
                yield self._ev("done", {"message_id": 0, "latency_ms": 0,
                                        "awaiting_user": True, "await": "add_more"})
                return
            yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "确认项无效"})
            return

        # 用户显式选择「先用默认值」：写默认值 + 记入 assumed（origin 不允许）
        if isinstance(value, dict) and value.get(slot_policy.ASSUME_FLAG):
            if slot not in slot_policy.ASSUMABLE:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "该项必须由你确认，不能使用默认值"})
                return
            updated = slot_policy.apply_assumption(base, slot, today_iso=_today_iso())
            self._save_slots(updated)
            self._mark_assumed(slot)
            self._save_confirmed(confirmed | {slot})
            async for ev in self._continue_after_slots():
                yield ev
            return

        if slot == "origin":
            p = get_poi(self.db, poi_id=value)
            if p:
                self._save_slots(base.model_copy(update={
                    "origin": OriginIn(name=p["name_zh"], name_zh=p["name_zh"], lat=p["lat"], lng=p["lng"], poi_id=p["id"])
                }))
                confirmed.add("origin")
            else:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "出发地无效，请重新选择"})
                return
        elif slot == "party":
            self._save_slots(base.model_copy(update={"party": value}))
            confirmed.add("party")
        elif slot == "days":
            # FIX-20：value 来自客户端 choice.value，可能是 None / 非数字。
            # 原先 int(value) 遇到 None 会抛 TypeError 冒到 500，这里转成业务错误事件。
            try:
                days_value = int(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "days 必须是整数"})
                return
            self._save_slots(base.model_copy(update={"days": days_value}))
            confirmed.add("days")
        elif slot == "budget_cny":
            try:
                budget_value = float(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "budget_cny 必须是数字"})
                return
            self._save_slots(base.model_copy(update={"budget_cny": budget_value}))
            confirmed.add("budget_cny")
        elif slot == "start_date":
            date_value = self._resolve_date_choice(value)
            if date_value is None:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "出发日期无效"})
                return
            self._save_slots(base.model_copy(update={"start_date": date_value}))
            confirmed.add("start_date")
        elif slot == "start_time":
            time_value = self._resolve_time_choice(value)
            if time_value is None:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "出发时间无效（需 HH:MM）"})
                return
            self._save_slots(base.model_copy(update={"start_time": time_value}))
            confirmed.add("start_time")
        elif slot == "destination":
            cities = self._resolve_destination(value)
            if cities is None:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "目的地无效"})
                return
            # max_cities 跟随实际选择数量，避免用户选了 2 城但 max_cities 仍是 1
            self._save_slots(base.model_copy(update={
                "destination": cities, "max_cities": max(1, min(3, len(cities))),
            }))
            confirmed.add("destination")
        elif slot == "recommend_city":
            # 推荐流之后的「你想去哪个城市」：写入 destination **并同时写入 origin**。
            #
            # 为什么必须一起写 origin（修死循环）：
            # 原先只写 destination，接着 `_continue_after_slots` 发现缺 origin 就追问；
            # 用户答「两天」填的是 days、不是 origin → 又问 origin → 死循环，
            # 表现就是「显示已确认之后就没反应」（实测：首页景点→选城市→答两天，一直问 origin）。
            # 用户从推荐流选了要玩的城市，该城市就是此行的目的地兼出发地，
            # 用该市中心坐标作 origin 是合理的（名称标明「市中心」，不伪装成精确站点）。
            cities = self._resolve_destination(value)
            if cities is None:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "目的地无效"})
                return
            update: dict = {
                "destination": cities, "max_cities": max(1, min(3, len(cities))),
            }
            # 只在用户还没明确说过出发地时，才用所选城市中心兜底 origin。
            # 若已说过（如"从南宁出发"），尊重用户原值，不覆盖。
            if base.origin is None:
                # 用不同变量名，避免与下方 lodging_area 分支的 `center`
                # （lodging_area_origin 返回 (label, lat, lng)）混淆类型
                city_center = slot_policy.CITY_CENTERS.get(cities[0])
                if city_center is not None:
                    c_lat, c_lng, c_label = city_center
                    update["origin"] = {
                        "name": c_label, "name_zh": c_label,
                        "lat": c_lat, "lng": c_lng, "poi_id": None,
                    }
                    confirmed.add("origin")
            self._save_slots(base.model_copy(update=update))
            confirmed.add("destination")
        elif slot == "lodging_area":
            area = str(value or "").strip()
            if not area:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "住宿区域无效"})
                return
            # 决策 D3-A：住宿区域 → 行程起点。
            # 只写 lodging_area 的话，「按酒店规划起点」就只是一句口号：求解器仍用
            # 原来的出发地。这里把区域中心点写进 slots.origin（poi_id 留空——它不是 POI）。
            center = slot_policy.lodging_area_origin(area)
            if center is None:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": f"未知住宿区域：{area}"})
                return
            label, lat, lng = center
            self._save_slots(base.model_copy(update={
                "lodging_area": area,
                "origin": OriginIn(name=label, name_zh=label, lat=lat, lng=lng, poi_id=None),
            }))
            # 用户已经用「住宿区域」表达了出发位置，视为 origin 已确认，避免又问一遍出发地
            confirmed.add("lodging_area")
            confirmed.add("origin")
        elif slot == "meal_pref":
            prefs = self._resolve_meal_pref(value)
            if prefs is None:
                yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "用餐偏好无效"})
                return
            self._save_slots(base.model_copy(update={"meal_pref": prefs}))
            confirmed.add("meal_pref")
        else:
            yield self._ev("error", {"code": "VALIDATION_ERROR", "message": f"不支持追问项 {slot}"})
            return

        self._save_confirmed(confirmed)
        async for ev in self._continue_after_slots():
            yield ev

    @staticmethod
    def _resolve_destination(value: Any) -> list[str] | None:
        """把目的地选项卡的值解析成城市列表。

        只接受 `CITY_CHOICES` 里的城市名——用户点选就是这些；
        自由文本（LLM 抽取）走 `_extract` 的 `provided` 路径，不经过这里。
        """
        if isinstance(value, dict):
            return None
        names = value if isinstance(value, list) else [value]
        valid = {cn for _code, cn in slot_policy.CITY_CHOICES}
        out = [str(n).strip() for n in names if str(n).strip() in valid]
        return out or None

    @staticmethod
    def _resolve_meal_pref(value: Any) -> list[str] | None:
        """把用餐偏好选项卡的值解析成合法偏好列表（只接受 MEAL_PREFS 里的值）。"""
        if isinstance(value, dict):
            return None
        items = value if isinstance(value, list) else [value]
        valid = set(slot_policy.MEAL_PREFS)
        out = [str(x).strip() for x in items if str(x).strip() in valid]
        return out or None

    @staticmethod
    def _resolve_date_choice(value: Any) -> str | None:
        """把日期选项卡的值解析成 YYYY-MM-DD（支持 today / tomorrow / 直接日期串）。"""
        import datetime as _dt

        if isinstance(value, dict):
            key = str(value.get("__date__") or "").strip()
            if key == "today":
                return _today_iso()
            if key == "tomorrow":
                return (clock.today() + _dt.timedelta(days=1)).strftime("%Y-%m-%d")
            return None
        text = str(value or "").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return text
        return None

    @staticmethod
    def _resolve_time_choice(value: Any) -> str | None:
        """把时间选项卡的值解析成 HH:MM。非法值返回 None（由调用方转业务错误）。

        接受 "08:00" / "8:00" 两种写法；只做格式与范围校验，不做时区换算
        （start_time 是本地出发时间，由 solver 按项目时区解释）。
        """
        if isinstance(value, dict):
            return None
        text = str(value or "").strip()
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
        if not m:
            return None
        h, mi = int(m.group(1)), int(m.group(2))
        if not (0 <= h <= 23 and 0 <= mi <= 59):
            return None
        return f"{h:02d}:{mi:02d}"

    def _lodging_recommendation(self, slots: SlotsIn) -> dict | None:
        """住宿推荐（只推荐、不下单）。失败一律返回 None，不阻断行程生成。

        城市取 `slots.destination` 的第一个；没指定则用出发地所在城市
        （出发地 name_zh 里通常含城市名，如「桂林北站」→ 桂林市）。
        """
        try:
            from app.services import lodging as lodging_svc

            city = (slots.destination[0] if slots.destination else None)
            if not city and slots.origin is not None:
                raw = slots.origin.name_zh or slots.origin.name or ""
                city = next((cn for _c, cn in slot_policy.CITY_CHOICES if cn[:2] in raw), None)
            if not city:
                return None
            result = lodging_svc.summarize(city, slots.lodging_area)
            # 无推荐时也给出去重后的原因，前端可如实提示「暂无推荐」
            return result if result.get("items") or result.get("unavailable_reason") else None
        except Exception as exc:  # 推荐失败绝不能阻断行程
            logger.warning("lodging_recommend_failed",
                           extra={"extra_fields": {"err": str(exc)}})
            return None

    def _budget_warning(self) -> dict:
        """执行预算耗尽的 warning（非错误，不入 ERROR_CATALOG）。"""
        return self._ev("warning", {"code": "BUDGET_EXHAUSTED",
                                    "message": "执行预算不足，已跳过剩余步骤", "refs": []})

    async def _continue_after_slots(self, *, force: bool = False) -> AsyncIterator[dict]:
        """求解前的最后一道闸门。

        `force=True` 只在用户点「就按这个生成」时传入：表示用户已看过需求卡并确认，
        可以进入求解；否则信息刚齐备时先出卡 + 询问「还要补充吗」。
        """
        raw = self.conv.slots
        slots = SlotsIn(**raw) if isinstance(raw, dict) else (raw or SlotsIn(locale=self.locale))

        # 求解前最后一道完整性闸门：任何路径（自然语言 / 选项卡 / 恢复重跑）
        # 只要还缺**硬必填**信息，就回到追问，绝不带着默认值出报告。
        hard_missing = slot_policy.missing_slots(
            slots, self._confirmed(), anon=self.anon,
            assumed=self._assumed(), include_extra=False,
        )
        assumed = slot_policy.assumed_slots(slots, self._confirmed(), assumed=self._assumed())
        if hard_missing:
            async for ev in self._ask_or_wait(hard_missing, slots=slots, assumed=assumed):
                yield ev
            return

        # 附加追问（start_time / destination / lodging_area / meal_pref）：
        # 只在**还没确认**时问一次。force=True（用户已点确认）时不再拦——
        # 那时用户已经明确表示"就按这个生成"，再问就是打断。
        if not force:
            extra_missing = slot_policy.missing_slots(
                slots, self._confirmed(), anon=self.anon, assumed=self._assumed(),
            )
            extra_missing = [m for m in extra_missing if m in slot_policy.ASKABLE_EXTRA]
            if extra_missing:
                async for ev in self._ask_or_wait(extra_missing, slots=slots, assumed=assumed):
                    yield ev
                return

        # 信息已齐备。两种进入方式：
        # - force=True（用户点了确认卡「就按这个生成」）→ 直接求解；
        # - 否则（刚补完最后一个字段）→ 先出需求卡 + 问「还要补充吗」，等用户确认。
        if not force:
            yield self._ev("slots", {"slots": slots.model_dump(), "missing": [], "assumed": assumed})
            async for ev in self._confirm_or_add(slots):
                yield ev
            return

        # ---- RETRIEVE：真实执行 search_facts，恒 ok 占位事件已删除 ----
        if self.runner.budget.budget_exhausted():
            yield self._budget_warning()
            yield self._state_ev("PERSIST")
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return

        yield self._state_ev("RETRIEVE")
        # 作用域守卫与真实执行必须用同一份参数，否则守卫放行的内容与实际查的不同。
        search_keywords = " ".join(
            [str(x) for x in (slots.interests or [])] + [str(x) for x in (slots.diet or [])]
        ).strip()
        guard = self.scope_guard.check_tool_call(
            "search_facts", {"keywords": search_keywords}, self._scope
        )
        if not guard.allowed:
            yield self._ev("tool", {"name": "search_facts", "status": "rejected", "code": guard.code})
        elif self.db is None:
            # 测试/无 DB 场景：不能声称检索成功（禁止恒 ok 占位），如实标记 skipped
            yield self._ev("tool", {"name": "search_facts", "status": "skipped", "code": "NO_DB"})
        else:
            from app.agent.tools import search_facts as _search_facts

            # 真实工具执行含 DB 查询：与 P0-1 同口径，经 to_thread 移出事件循环。
            # 关键词为空时不能传空串（会退化成"全表前 50 条"，与用户诉求无关）；
            # RETRIEVE 在 SOLVE 之前、尚无行程，故按出发地所在城市兜底检索。
            t0 = time.monotonic()
            if search_keywords:
                rows = await anyio.to_thread.run_sync(
                    functools.partial(_search_facts, self.db, keywords=search_keywords)
                )
            else:
                rows = await anyio.to_thread.run_sync(
                    functools.partial(_search_facts, self.db, limit=50)
                )
            ms = int((time.monotonic() - t0) * 1000)
            self.runner.trace.record_tool(ToolResult(name="search_facts", status="ok", data=len(rows)))
            yield self._ev("tool", {"name": "search_facts", "status": "ok", "ms": ms, "count": len(rows)})

        # ---- SOLVE ----
        if self.runner.budget.budget_exhausted():
            yield self._budget_warning()
            yield self._state_ev("PERSIST")
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return
        yield self._state_ev("SOLVE")

        try:
            itinerary, detail = await self._solve(slots)
        except Exception as exc:
            # 求解阶段任何未捕获异常都不能让 SSE 断流——用户只会看到"生成中断"，
            # 既不知道原因也不知道怎么办。这里转成 error 事件 + 可读文案。
            # 注意：ApiError 是业务错误，走原有通道（services/chat.py 的 except ApiError）。
            from app.core.errors import ApiError as _ApiError

            if isinstance(exc, _ApiError):
                raise
            logger.exception("solve_failed", extra={"extra_fields": {"conv_id": self.conv.id}})
            yield self._ev("error", {"code": "SOLVER_ERROR",
                                     "message": templates.render("warn.solver_error", slots.locale)})
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return

        if detail.get("conflict_options"):
            yield self._state_ev("VALIDATE")
            yield self._ev("conflict", {"options": detail["conflict_options"],
                                        "reason_key": "explain.conflict.reason.budget"})
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})
            return

        yield self._state_ev("VALIDATE")
        report = detail.get("validator_report") or {}
        for w in report.get("warnings", []):
            if w.get("code") == "FACT_EXPIRED":
                yield self._ev("warning", {"code": "FACT_EXPIRED",
                                           "message": templates.render("warn.expired", slots.locale), "refs": w.get("refs", [])})
            if w.get("code") == "MEAL_UNCOVERED":
                yield self._ev("warning", {"code": "MEAL_UNCOVERED",
                                           "message": templates.render("warn.meal", slots.locale), "refs": []})
        if report.get("unverified_segments"):
            yield self._ev("warning", {"code": "MAP_QUOTA_EXCEEDED",
                                       "message": templates.render("warn.estimate", slots.locale), "refs": []})
        # 校验失败的**具体原因**：原先只把 status 置成 failed，用户只看到「校验未通过」
        # 这个红标，不知道是哪一条、该怎么改。这里把 errors[] 逐条映射成 warning。
        for e in report.get("errors", []):
            code = str(e.get("code") or "").strip()
            if not code:
                continue
            tpl_key = _VALIDATOR_ERROR_TEMPLATE.get(code)
            if tpl_key is None:
                # 未知 code 也要让用户看到（而不是静默），用通用文案 + code 作 refs
                yield self._ev("warning", {"code": code,
                                           "message": templates.render("warn.empty_plan", slots.locale),
                                           "refs": e.get("refs", [])})
                continue
            yield self._ev("warning", {"code": code,
                                       "message": templates.render(tpl_key, slots.locale),
                                       "refs": e.get("refs", [])})

        # C1：候选池不足时只输出排得满的天（days_filled < days_requested）。
        # 必须明确告诉用户「为什么少了一天」，而不是让他自己对着一个 2 天的行程
        # 想不通「我要的 3 天呢」。文案前端按 code 映射（chat.emptyDayWarn）。
        plan_json = itinerary.plan_json or {}
        if plan_json.get("days_filled") is not None \
                and plan_json.get("days_filled", 0) < (plan_json.get("days_requested") or 0):
            yield self._ev("warning", {"code": "EMPTY_DAY",
                                       "message": templates.render("warn.empty_plan", slots.locale),
                                       "refs": []})

        yield self._state_ev("PLAN_READY")
        # 住宿推荐作为 plan 事件的**附加字段**（不新增 SSE 事件名）。
        # 决策：只推荐、不下单，基于公开评分（≥4.5），每城前 5 家。
        # 放在 plan 事件里而不是写进 plan_json：它不参与排程，只是展示信息。
        lodging = self._lodging_recommendation(slots)
        plan_payload: dict = {"itinerary_id": itinerary.id, "plan": itinerary.plan_json}
        if lodging is not None:
            plan_payload["lodging"] = lodging
        yield self._ev("plan", plan_payload)

        # ---- EXPLAIN ----
        if self.runner.budget.budget_exhausted():
            yield self._budget_warning()
            yield self._state_ev("PERSIST")
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return
        yield self._state_ev("EXPLAIN")
        # render_explanation 含 DB 查询（事实/中文名），属同步重活。
        # SQLAlchemy Session 非线程安全：这里只把对该 Session 的使用串行移到工作线程，
        # await 期间事件循环不会并发使用同一 self.db（当前结构天然满足，勿改）。
        rendered = await anyio.to_thread.run_sync(
            functools.partial(render_explanation, self.db, itinerary.plan_json, slots, slots.locale,
                              itinerary.status)
        )
        for chunk in _chunk(rendered["text"], 6):
            yield self._ev("explain_delta", {"text": chunk})

        yield self._state_ev("PERSIST")
        self._reset_task_state()
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})

    def _reset_task_state(self) -> None:
        """一轮行程交付完成：清空「已确认/已默认」标记，让下一次需求重新完整收集。

        不重置会让长会话永久处于「什么都已确认」状态——这正是旧实现里
        `ask_round` 只写一次 0 导致的追问失效问题的同源缺陷。

        注意：本轮的确认快照另存到 `_last_task`，用于事后诊断/审计
        （清空后仍能回答「这一版行程是基于哪些已确认信息生成的」）。
        """
        raw = getattr(self.conv, "slots", None)
        if isinstance(raw, dict):
            raw["_last_task"] = {"confirmed": sorted(self._confirmed()),
                                 "assumed": sorted(self._assumed())}
            raw["_confirmed"] = []
            raw["_assumed"] = []
            self.conv.slots = raw
        self.conv.ask_round = 0

    async def _solve(self, slots: SlotsIn) -> tuple[Any, dict]:
        owner = {"user_id": self.user_id, "guest_id": self.guest_id}
        # svc.generate_itinerary 是同步重活（台账全量查询 + 路径矩阵 + OR-Tools 求解 +
        # 校验器复算，冲突方案最坏串行约 10 次求解），跑在事件循环上会阻塞整个 worker。
        # 通过 anyio.to_thread.run_sync 移入工作线程执行。
        # Session 非线程安全，此处只把该 Session 的使用整体移进工作线程串行执行，
        # 事件循环期间不再使用该 Session（同一请求内不并发访问），勿拆散使用。
        itinerary, detail = await anyio.to_thread.run_sync(
            functools.partial(svc.generate_itinerary, self.db, slots, slots.locale,
                              owner=owner, conversation_id=self.conv.id, persist=True)
        )
        if itinerary is None:
            return None, detail
        return itinerary, detail

    async def _run_qa(self, text: str, intent: Any) -> AsyncIterator[dict]:
        """问答轨总装（LangChain ReAct 智能体）：LLM 每轮自主决定调工具还是直接回答。

        硬纪律：整条问答轨**不抽槽、不计 _ask_or_wait 轮次、不写 slots、不发 warning**；
        答完只发 explain_delta（正文 + 出处）+ done（拉回语复用 clarify.chat.plan_chitchat）。
        不新增 SSE 事件类型——11 种契约不动。

        走 `qa_graph.run_qa`（create_react_agent）：LLM 在 agent↔tool 循环中自主决策，
        把工具取到的事实综合成自然语言回答，并携带多轮历史供指代消解。
        预算耗尽时退化为规则单跳，保证不烧钱、总有可用回答。
        """
        import time

        started = time.monotonic()
        from app.agent import qa_graph, qa_router

        # 旅行常识闲聊（穿衣 / 季节 / 带什么 / 支付 / 入境 / 安全）：走对话轨，
        # 不选工具、不查台账。上下文与实时天气在 chat_qa 内注入，模型只负责组织语言。
        if str((intent.payload or {}).get("kind") or "") == "travel_chat":
            async for ev in self._run_travel_chat(text, started):
                yield ev
            return

        # 只读上下文（目的地/城市/日期），供规划与指代消解。
        context = qa_router._context(self._snapshot())
        # 规则单跳快路径：能直接命中工具时跳过规划 LLM，兼顾延迟与成本。
        # 但**复合问法不设快路径**：推荐 + 其他工具信号时，单跳只能取一个工具、
        # 会丢掉另一半（如「天气怎么样，顺便推荐景点」只取天气），交给规划器多步处理。
        _is_compound = intent.intent == "recommend" and qa_router.has_other_tool_signal(text)
        fast_tool = None if _is_compound else qa_router._rule_route(text)
        fast_args = qa_router._build_args(fast_tool, text, context) if fast_tool else {}

        # ① ReAct 智能体（LangChain create_react_agent）：LLM 每轮自主决定调工具或直接回答。
        outcome = await qa_graph.run_qa(
            text=text,
            locale=self.locale,
            db=self.db,
            context=context,
            pending_ask=self._pending_ask_slot(),
            fast_tool=fast_tool,
            fast_args=fast_args,
            budget_exhausted=lambda: self.runner.budget.budget_exhausted(),
            conv_id=getattr(self.conv, "id", None),
        )

        latency_ms = int((time.monotonic() - started) * 1000)
        if outcome.text:
            # 正文（事实全部来自工具，LLM 只做理解/规划/综合，不生成事实）。
            yield self._ev("explain_delta", {"text": outcome.text})
            # 出处：只取工具返回的引用，经 i18n 常量渲染，不允许各语言自由发挥。
            label = templates.render("qa.citation.label", self.locale)
            for quote in outcome.citations:
                if quote:
                    yield self._ev("explain_delta", {"text": f"\n[{label}] {quote}"})
            if outcome.source:
                yield self._ev("explain_delta", {
                    "text": "\n" + templates.render("qa.citation.source", self.locale, source=outcome.source),
                })
            if outcome.fresh_at:
                yield self._ev("explain_delta", {
                    "text": "\n" + templates.render("qa.citation.updated",
                                                    self.locale, date=outcome.fresh_at[:10]),
                })
            yield self._ev("explain_delta", {
                "text": "\n" + templates.render("qa.continue", self.locale),
            })
            answer_source = outcome.answer_source
            cache_hit = outcome.cache_hit
        else:
            # 无命中 / 工具失败 / 低置信度 → 静态兜底，**这是可靠性设计不是缺陷**。
            answer_source = "none"
            cache_hit = False
            yield self._ev("done", {
                "message_id": 0, "latency_ms": latency_ms, "awaiting_user": True,
                "clarification": True,
                "clarification_key": "clarify.chat.plan_chitchat",
                "answer_source": answer_source, "cache_hit": cache_hit,
            })
            return

        # 任务 8：轻量 trace（复用 runner.trace，不新增事件类型）。
        self.runner.trace.record_tool(ToolResult(
            name=f"qa:{outcome.answer_source}", status="ok",
            data={"latency_ms": latency_ms, "cache_hit": cache_hit,
                  "plan": outcome.plan, "source": answer_source},
        ))
        yield self._ev("done", {
            "message_id": 0, "latency_ms": latency_ms, "awaiting_user": True,
            "answer_source": answer_source, "cache_hit": cache_hit,
        })

    async def _run_travel_chat(self, text: str, started: float) -> AsyncIterator[dict]:
        """旅行常识对话（穿衣 / 季节 / 带什么 / 支付 / 入境 / 安全等）。

        与问答轨同一纪律：**不抽槽、不计轮次、不写 slots、不发 warning**；
        答完只发 explain_delta + done（awaiting_user，保留上一轮追问卡）。
        LLM 超时/超预算/返回空 → 静态兜底文案，保证总有可执行的回答。
        """
        import time

        from app.agent import chat_qa

        if self.runner.budget.budget_exhausted():
            yield self._ev("explain_delta", {"text": templates.render("chat.travel.fallback", self.locale)})
            yield self._ev("done", {"message_id": 0,
                                    "latency_ms": int((time.monotonic() - started) * 1000),
                                    "awaiting_user": True, "answer_source": "none"})
            return

        over_budget = False
        try:
            from app.llm.agent import llm_budget_exhausted

            over_budget = llm_budget_exhausted(anon=bool(self.anon), user_id=self.user_id)
        except Exception:
            over_budget = False

        result = None
        if not over_budget:
            result = await chat_qa.answer_travel_question(
                text, locale=self.locale, snapshot=self._snapshot(),
                pending_ask=self._pending_ask_slot(),
            )
        if result is not None and result[0]:
            answer, usage = result
            try:
                from app.llm.agent import record_llm_call

                record_llm_call(anon=bool(self.anon), user_id=self.user_id)
                total = int(getattr(usage, "total_tokens", 0) or 0)
                self.runner.trace.record_llm("deepseek", "chat", total, "CHAT")
            except Exception:
                pass
            yield self._ev("explain_delta", {"text": answer})
            yield self._ev("done", {
                "message_id": 0, "latency_ms": int((time.monotonic() - started) * 1000),
                "awaiting_user": True, "answer_source": "llm_chat",
            })
            return

        yield self._ev("explain_delta", {"text": templates.render("chat.travel.fallback", self.locale)})
        yield self._ev("done", {
            "message_id": 0, "latency_ms": int((time.monotonic() - started) * 1000),
            "awaiting_user": True, "answer_source": "none",
        })

    async def _run_recommend(self, action: dict | None, intent: Any, text: str) -> AsyncIterator[dict]:
        """结构化推荐：查台账出推荐卡，再问用户想去哪个城市（不进求解器）。

        事件序列固定为 `state(RETRIEVE) → tool → ask{slot:recommend} → done{awaiting_user}`：
        **没有 SOLVE、没有 plan**，这是「点景点不进入排程」的判定依据（验收 #1）。
        推荐内容只来自 `fact_records`（门票 / 营业时间），取不到就是 None，
        由前端显示「暂无公开数据」——不允许模型编（硬约束 §5.2）。
        """
        from app.services import recommend as rec_svc

        scope = "sights"
        city: str | None = None
        if action is not None:
            # 结构化入口（首页五个按钮经 pendingInput 传入）：以它为准，不解析文本
            scope = str(action.get("scope") or "sights")
            city = action.get("city")
            city = str(city) if isinstance(city, str) and city else None
        elif intent.intent == "recommend":
            scope = str((intent.payload or {}).get("scope") or "sights")

        # 线路入口（scope=route）：直接进排程，但先问城市，不立刻追问天数/同行人
        if scope == "route":
            async for ev in self._ask_city_then_plan():
                yield ev
            return

        yield self._state_ev("RETRIEVE")
        payload = await anyio.to_thread.run_sync(
            functools.partial(rec_svc.recommend, self.db, scope=scope, city=city, locale=self.locale)
        )
        items = payload.get("items") or []
        yield self._ev("tool", {"name": "recommend", "status": "ok", "count": len(items)})

        # 推荐卡复用 ask 事件承载（不新增 SSE 事件名）：slot='recommend'，data 带 items。
        # items 为空时如实给出原因，前端显示「暂无公开数据」而不是空白。
        yield self._ev("ask", {
            "slot": "recommend",
            "question_key": f"recommend.{scope}.title",
            "options": [],
            "scope": scope,
            "city": city,
            "items": items,
            "unavailable_reason": payload.get("unavailable_reason"),
        })
        # 追问城市：**不给按钮**（任务 2.5）。城市名能从自由文本识别，
        # 摆 14 个按钮等于告诉用户「必须按我们的格式说」，正是实测抱怨的来源。
        yield self._ev("ask", {
            "slot": "recommend_city",
            "question_key": "recommend.askCity",
            "options": [],
        })
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})

    async def _ask_city_then_plan(self) -> AsyncIterator[dict]:
        """线路入口：先问城市（打字即可，不给按钮），答完再进排程链路。"""
        yield self._ev("ask", {
            "slot": "recommend_city",
            "question_key": "recommend.askCity",
            "options": [],
        })
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})

    async def _run_conflict_choice(self, choice: dict) -> AsyncIterator[dict]:
        key = choice.get("key")
        options = choice.get("options") or []
        opt = next((o for o in options if o.get("key") == key), None)
        if opt is None:
            yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "unknown conflict option"})
            return
        yield self._state_ev("SOLVE")
        plan = opt.get("plan")
        slots = self._base_slots()
        # 无可行方案守卫：conflict_options 的兜底项 plan 是 None（两套放宽都不可行）。
        # 必须在校验/落库之前拦住——否则会拿 None/{} 去 run_validate，
        # 空 plan 校验必然通过，最终创建一条 plan_json 为空的假行程。
        if not plan:
            yield self._ev("warning", {"code": "NO_FEASIBLE_PLAN",
                                       "message": templates.render("warn.no_feasible", slots.locale),
                                       "refs": []})
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return
        # run_validate 是同步 DB 复算，移出事件循环。
        # SQLAlchemy Session 非线程安全：这里只把对该 Session 的使用串行移到工作线程，
        # await 期间事件循环侧不会并发使用 self.db（当前结构天然满足，保持）。
        report = await anyio.to_thread.run_sync(
            functools.partial(svc.run_validate, plan, slots, self.db)
        )
        status = svc.status_from_report(report)
        from app.models import Itinerary

        it = Itinerary(
            user_id=self.user_id, guest_id=self.guest_id, conversation_id=self.conv.id, locale=slots.locale,
            title=svc.default_title(slots), request_json=slots.model_dump(), plan_json=plan, status=status,
            solver_stats={"feasible": True, "optimal": False, "solve_ms": 0, "dropped": [],
                          "relaxations": opt.get("stats", {}).get("relaxations", [])},
            # FIX-14：与 svc.generate_itinerary 一致，创建时不签发分享令牌
            validator_report=report, facts_snapshot=svc.fact_ids_of(plan), share_token=None, version=1,
        )
        self.db.add(it)
        self.db.flush()
        yield self._state_ev("PLAN_READY")
        yield self._ev("plan", {"itinerary_id": it.id, "plan": plan})
        yield self._state_ev("EXPLAIN")
        # render_explanation 含 DB 查询，线程安全口径同上：仅串行移入工作线程，
        # await 期间事件循环侧不触碰 self.db。
        rendered = await anyio.to_thread.run_sync(
            functools.partial(render_explanation, self.db, plan, slots, slots.locale, status)
        )
        for chunk in _chunk(rendered["text"], 6):
            yield self._ev("explain_delta", {"text": chunk})
        yield self._state_ev("PERSIST")
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})


def _chunk(text: str, size: int) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [text]
