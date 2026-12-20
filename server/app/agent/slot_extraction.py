"""槽位规则抽取：不调 LLM 的确定性解析（从 fsm.py 拆出，2026-12-20）。

职责
----
从用户原话里**用正则/词典**解析槽位，不依赖任何 LLM 调用。这是追问阶段的
快速通道（<1ms），也是 LLM 不可用时的兜底。

对外接口
--------
| 函数 | 用途 |
|---|---|
| `extract_slots_rules(text, base, db)` | 主入口：解析出槽位 + `understood` 标志 |
| `apply_bare_answer(slots, text, pending)` | 用户只回裸数字/时刻时按当前追问项归属 |
| `looks_like_slot_answer(text, pending)` | 是否只答了当前追问项（决定能否跳过 LLM） |
| `find_supplement_pois(db, text, cities)` | 从补充话语里认出景点 |
| `city_options()` | 城市候选（给前端） |

设计约束
--------
- **纯函数**：不持有 FSM 状态，可单独测试（`tests/test_slot_extraction.py`）；
- 解析不出就返回 `understood=False`，由调用方决定追问还是走 LLM——**不猜**；
- 数字/日期/时刻的底层解析在 `slot_parsing.py`，本模块只做"字段归属"。
"""
from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy.orm import Session

from app.agent import slot_policy
from app.agent.slot_parsing import _CN_MONEY, _CN_NUM, _EN_NUM, _VI_NUM, _extract_hour, _extract_start_date
from app.models import Poi
from app.schemas.slots import OriginIn, SlotsIn


def get_poi(db: Any, *, name: str | None = None, poi_id: int | None = None) -> dict | None:
    """按名字或 id 查 POI（薄封装）。

    **为什么要包一层而不是直接 `from app.agent.tools import get_poi`**：
    本模块原先住在 `fsm.py`，大量测试用
    `monkeypatch.setattr("app.agent.fsm.get_poi", ...)` 打桩。
    拆分后若直接绑定 `tools.get_poi`，那些 patch 会失效 →
    测试里"应该返回 None"的桩不生效，真实查库返回数据，干扰解析结果
    （实测：`test_extract_days_and_budget_and_elders` 因 origin 被真实解析
    而连带 budget 解析失败）。

    现在改成**运行时**从 `app.agent.fsm` 取（`fsm.py` 里 re-export 了它），
    旧 patch 路径继续有效；新测试也可以 patch `slot_extraction.get_poi`。
    """
    from app.agent import fsm as _fsm

    impl = getattr(_fsm, "get_poi", None)
    if impl is None:                       # 极端情况：fsm 还没导入完
        from app.agent.tools import get_poi as impl  # type: ignore[no-redef]
    return impl(db, name=name, poi_id=poi_id)

logger = logging.getLogger("zhiyou.agent.slot_extraction")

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

    **2026-12-20 修复（真实死循环）**：原先只认纯数字，用户回答「09:00」
    或「9:30」这种**带冒号的时刻格式**匹配不上 → 抽取返回 None →
    判成"没听懂" → 再问一遍「几点出发？」→ 用户再答「09:00」→ 无限循环。
    实测连续 3 次回答「09:00」都在追问同一句。
    现在 `start_time` 额外接受 `HH:MM` / `H:MM` 格式。
    """
    if not pending or pending not in _BARE_ANSWER_UNITS:
        return False
    src = (text or "").strip()

    # start_time 的「时刻」格式优先：09:00 / 9:30 / ９：００（全角）
    if pending == "start_time":
        tm = re.fullmatch(r"\s*(\d{1,2})\s*[:：]\s*(\d{2})\s*", src)
        if tm:
            h, minute = int(tm.group(1)), int(tm.group(2))
            if 0 <= h <= 23 and 0 <= minute <= 59:
                slots.start_time = f"{h:02d}:{minute:02d}"
                return True
            return False

    m = re.fullmatch(
        rf"\s*([0-9]+|[一两二三四五六七八九十]+)\s*{_BARE_ANSWER_UNITS[pending]}?\s*",
        src,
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


def _city_options() -> list[dict]:
    """**已废弃（保留仅为兼容旧测试/外部引用）**：城市追问不再给按钮。

    为什么去掉按钮：14 个城市按钮把「自由说话」引导成「必须点一个」，
    用户实测反馈正是「无法沟通，必须固定选项才懂」。城市名从自由文本识别
    （`slot_policy.city_origin` + `place_aliases`）已经足够，问句保留即可。

    新代码请直接写 `options: []`。
    """
    return []
