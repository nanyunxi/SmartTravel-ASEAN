"""行程对象决策（移植 DSA `chat_object_decision.py` 的四态判定，去股票化）。

为什么需要
----------
现有 `IntentRouter` 只有**整句**级拒绝（`DECLINE_PATTERN` 里 `re.search` 整个消息），
所以「不要桂林，去阳朔」会被整体作废——用户明明说了想去阳朔。
DSA 的做法是**按子句**判资格（denied / uncertain / comparison / affirmative），
再决定这一轮是 maintain / confirm / compare / clarify。

四态语义
--------
- `maintain`：这轮没提新对象，维持当前目的地
- `confirm`：明确提到目标（肯定语气）→ 写入 destination；`participants` 有多个时是多目的地
- `compare`：显式比较（「桂林和阳朔哪个好」）→ 追问先玩哪个，不隐式二选一
- `clarify`：对象不明确（假设/引用语气、或只否定了现有目标）→ 固定澄清，不调 LLM

**clarify 是最后手段，不是默认动作**：用户已经给出具体字段信号（天数/人数/预算/
时间/用餐/住宿）时，宁可交给下游 LLM 抽取，也不要在这里用固定文案挡住他
（实测：用户自然说一句话被回「请说城市名」，体感是「听不懂人话」）。

设计约束
--------
- **纯函数、无 I/O**：不 import FastAPI / SQLAlchemy / DB，方便单测（对齐 DSA 分层）
- 词表 = `slot_policy.CITY_CHOICES` + `LODGING_AREAS` + 静态生成的 `PLACE_ALIASES`
  （景区别名表，见 `server/scripts/build_place_aliases.py`），仍然不猜未知地名
- 中文城市名用精确匹配，不复制 DSA 的 NFKC/ASCII 边界那套（那是给股票代码用的）
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from app.agent import slot_policy
from app.agent.place_aliases import PLACE_ALIASES

#: 子句分隔符（与 DSA `_CLAUSE` 同口径）
_CLAUSE = re.compile(r"[，。！？!?；;,\n]")

#: 操作词：表示"要换成某个目标"。对齐 fsm 已支持的槽位语义。
_SWITCH_OPS = re.compile(r"换成|改去|改成去|改到|换个|换到|去|想要去|想去|玩")

#: 否定词（子句级，只作用于它所在子句）。
#: `不要` 必须排除 `要不要`（那是疑问，不是否定）——用负向后视断言。
_DENIED = re.compile(
    r"(?<!要)不要|不想去|不去|别去|不用去|无需去|排除|除了"
)

#: 假设/引用语气（不作为确认依据）。
#: 注意 `若` 要加词边界意识：`若要`/`若是`/`若去` 才是假设，
#: 单字 `若` 出现在「若干」里会误判，所以要求后面跟虚词或动作。
_UNCERTAIN = re.compile(
    r"是否|要不要|能否|可否|如果|假如|假设|据说|听说|他说|她说|有人说"
    r"|若(?:要|是|去|想|能)|(?<![若])若(?=[去想要是])"
)

#: 显式比较
_COMPARE = re.compile(r"比较|对比|哪个好|哪个更|怎么选|二选一|还是|和.+比|与.+比")

#: 住宿信号（区分「去某城市」与「住在某区域」）
_LODGING = re.compile(r"住|酒店|宾馆|民宿|落脚|过夜")

#: 用餐信号
_MEAL = re.compile(r"吃|用餐|美食|餐厅")


@dataclass(frozen=True)
class TripMention:
    """文本里提到的一个对象（城市或住宿区域）。"""

    start: int
    end: int
    raw: str
    canonical: str      # 规范化名称：城市用「桂林市」，县级地名保留原话（「阳朔」）
    kind: str           # city | lodging


def city_of_place(name: str) -> str:
    """把地名解析成**所属城市**（用于写 `slots.destination`）。

    为什么单独一个函数：`destination` 存的是城市名（`pois.city` 的口径），
    而 `resolve_place` 对「阳朔」返回的是住宿区域「阳朔县」——
    直接把「阳朔」或「阳朔县」写进 destination，`load_candidates` 按城市
    过滤时会一条都匹配不到（实测：2 天只排出 1 站）。

    解析不出来时**原样返回**（宁可存一个可能不匹配的值，也不静默改成别的城市）。
    """
    raw = (name or "").strip()
    if not raw:
        return raw

    # 1. 本身就是城市（全名或简称）
    for cn in slot_policy.CITY_CENTERS:
        if raw == cn or raw == cn[:2]:
            return cn

    # 2. 景区别名表（漓江 / 涠洲岛 / 独秀峰 / 银子岩 …）→ 所属城市
    alias_city = PLACE_ALIASES.get(raw)
    if alias_city:
        return alias_city

    # 3. 县级地名 → 所属城市
    for sub, city_cn in _SUB_CITY_TO_CITY.items():
        if raw == sub or raw.startswith(sub):
            return city_cn

    # 4. 住宿区域 → 所属城市（「阳朔县」「兴坪镇」「涠洲岛」等）
    for area, city_cn in _AREA_TO_CITY.items():
        if raw == area or raw == area.rstrip("县市区镇"):
            return city_cn

    return raw


#: 住宿区域 → 所属城市。用于把「阳朔县」这类片区名映射回城市。
_AREA_TO_CITY: dict[str, str] = {
    "阳朔县": "桂林市", "桂林市区": "桂林市", "兴坪镇": "桂林市", "遇龙河": "桂林市",
    "南宁市区": "南宁市",
    "北海市区": "北海市",
}


def resolve_place(name: str) -> tuple[str, float, float, str] | None:
    """把地名解析成 (城市名, lat, lng, 显示名)；解析不到返回 None（不猜）。

    顺序：
    1. 住宿区域表（「阳朔县」「兴坪镇」→ 片区中心）
    2. 城市中心表（「桂林市」「桂林」→ 市中心）
    3. 县级地名映射到所属城市（「阳朔」→ 桂林市，但用阳朔县的中心坐标）

    为什么第 3 步用**阳朔县中心**而不是桂林市中心：用户说「去阳朔」时
    期待的是阳朔县城，不是 60 公里外的桂林市区。
    """
    raw = (name or "").strip()
    if not raw:
        return None

    # 1. 住宿区域
    for area, (lat, lng, label) in slot_policy.LODGING_AREA_CENTERS.items():
        base = area
        for suf in ("县", "市", "区", "镇"):
            if base.endswith(suf) and len(base) > len(suf):
                base = base[: -len(suf)]
        if raw == area or raw == base:
            return area, lat, lng, label

    # 2. 城市中心（全名或简称）
    for cn, (lat, lng, label) in slot_policy.CITY_CENTERS.items():
        if raw == cn or raw == cn[:2]:
            return cn, lat, lng, label

    # 3. 县级地名 → 所属城市（坐标取该县片区中心）
    for sub, city_cn in _SUB_CITY_TO_CITY.items():
        if raw == sub:
            for area, (lat, lng, label) in slot_policy.LODGING_AREA_CENTERS.items():
                if area.startswith(sub):
                    return city_cn, lat, lng, label
            center = slot_policy.CITY_CENTERS.get(city_cn)
            if center is not None:
                lat, lng, label = center
                return city_cn, lat, lng, label
    return None


@dataclass(frozen=True)
class TripObjectDecision:
    """一轮消息对「当前行程对象」的判定结果。"""

    kind: str                                   # maintain | confirm | compare | clarify
    target: TripMention | None = None
    participants: tuple[TripMention, ...] = ()
    changes_target: bool = False                # 肯定但要切换，尚未确认
    #: clarify 时的具体原因，供前端选固定文案
    #: notSpecified | ambiguous | uncertain | unknownTarget
    clarify_reason: str | None = None
    #: 住宿/用餐意图（用于把这轮答案路由到正确槽位）
    intent: str = "destination"                 # destination | lodging | meal
    #: 出发地（「从 X 出发」里的 X）。由 `fsm` 一并写进 `slots.origin`。
    #: 加在最后：dataclass 位置参数保持兼容，且不进 `SlotsIn`。
    origin_target: TripMention | None = None
    clause_qualifications: tuple[tuple[str, str], ...] = field(default_factory=tuple)


def _normalize(text: str) -> str:
    """只做全角→半角（中文城市名不受影响），与 DSA 的 NFKC 同理但更轻。"""
    return unicodedata.normalize("NFKC", text or "")


#: 县级/景区级地名 → 所属城市。
#: 用户常说「去阳朔」而不是「去桂林市」——阳朔是桂林下辖县，
#: 只说城市表会漏掉这类最常见的说法。这里把它映射到所属城市，
#: 同时保留 raw（用户原话）用于回显。
_SUB_CITY_TO_CITY: dict[str, str] = {
    "阳朔": "桂林市", "兴坪": "桂林市", "遇龙河": "桂林市", "西街": "桂林市",
    "涠洲岛": "北海市", "银滩": "北海市",
    "德天瀑布": "崇左市", "明仕田园": "崇左市",
    "巴马": "河池市", "凤山": "河池市",
    "三江": "柳州市", "程阳八寨": "柳州市",
}


def _city_mentions(text: str) -> list[TripMention]:
    """找出文本里提到的目的地（城市全名/简称、县级地名、景区别名）。"""
    out: list[TripMention] = []
    taken: list[tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= ts or s >= te) for ts, te in taken)

    def _scan(candidate: str, canonical: str, *, spot: bool = False) -> None:
        if not candidate:
            return
        for m in re.finditer(re.escape(candidate), text):
            s, e = m.start(), m.end()
            if _overlaps(s, e):
                continue
            # 站点/景区后缀说明用户说的是具体地点，不是城市
            # （景区别名本身就是「具体地点」，不再排除：说「漓江景区」就是想玩漓江）
            tail = text[e:e + 4]
            if not spot and any(suf in tail for suf in ("站", "机场", "景区", "公园", "古镇", "码头")):
                continue
            taken.append((s, e))
            out.append(TripMention(s, e, m.group(), canonical, "city"))

    # 先长后短：优先匹配「桂林市」，再匹配「桂林」
    for _code, cn in slot_policy.CITY_CHOICES:
        _scan(cn, cn)
        _scan(cn[:2], cn)
    # 县级地名（「阳朔」「兴坪」等）：**canonical 保留用户原话**，
    # 不归并到所属城市。原因：阳朔与桂林是两个不同的旅游目的地，
    # 归并会让「不要桂林，去阳朔」在 quals 里出现两个同名 key，
    # 判定被覆盖成"确认桂林"（实测 bug）。所属城市映射只在解析坐标时用。
    for sub in _SUB_CITY_TO_CITY:
        _scan(sub, sub)
    # 景区别名（「漓江」「独秀峰」「涠洲岛」…）：同样保留用户原话，
    # 只是让它们成为一个「可识别的对象」，不再是「不认识 → 澄清」。
    # PLACE_ALIASES 已按长度降序生成，长名先占位，短名不会切断长名。
    for alias in PLACE_ALIASES:
        _scan(alias, alias, spot=True)
    return out


def _lodging_mentions(text: str) -> list[TripMention]:
    """找出文本里提到的住宿区域。"""
    out: list[TripMention] = []
    for area in slot_policy.LODGING_AREAS:
        base = area
        for suf in ("县", "市", "区", "镇"):
            if base.endswith(suf) and len(base) > len(suf):
                base = base[: -len(suf)]
        for candidate in (area, base):
            if len(candidate) < 2:
                continue
            for m in re.finditer(re.escape(candidate), text):
                out.append(TripMention(m.start(), m.end(), m.group(), area, "lodging"))
    return out


def _clause_of(text: str, pos: int) -> str:
    """取 pos 所在的子句（前后最近的子句分隔符之间）。"""
    left = 0
    for sep in _CLAUSE.finditer(text[:pos]):
        left = sep.end()
    right = len(text)
    nxt = _CLAUSE.search(text, pos)
    if nxt is not None:
        right = nxt.start()
    return text[left:right]


#: 出发地标志词（「从桂林出发」「桂林出发去阳朔」）
_DEPART = re.compile(r"出发|动身|启程")


def cities_in_text(text: str) -> list[str]:
    """文本里出现的城市（`pois.city` 口径，按出现顺序去重）。

    用途：抽取层没报 destination 时的确定性兜底。用户已经说了「到桂林玩三天」，
    再问一句「想去哪个城市」就是「听不懂人话」——这种情况下宁可用文本里
    明确出现的城市名，也不要把缺项抛回给用户。

    与 `_city_mentions` 的差别：这里**不看语气**（否定/假设也算），因为只用于
    「已经确认要排程、但目的地空着」的兜底，不参与对象决策。
    """
    out: list[str] = []
    for m in _city_mentions(_normalize(text)):
        city = city_of_place(m.canonical)
        if city and city not in out:
            out.append(city)
    return out


def _collapse_same_city(text: str, mentions: list[TripMention]) -> list[TripMention]:
    """把**紧挨着写在一起**的同城提及合并成一个（保留更具体的那个）。

    「南宁青秀山」会同时命中城市「南宁市」与别名「青秀山」——这是**一个**目的地的
    两种称呼，不是两个目的地；判多目的地前必须先去重，否则
    「南宁青秀山怎么玩」会被当成两城规划。

    但**不能**按「同属一个地级市」合并：阳朔属桂林市，「桂林和阳朔都想去」
    是两个真实不同的目的地（相距 60 公里）。判据用**位置相邻**：
    中间只隔空白才算同一个说法，隔了「和 / 、」就是两个。
    """
    out: list[TripMention] = []
    for m in sorted(mentions, key=lambda x: x.start):
        prev = out[-1] if out else None
        if (
            prev is not None
            and city_of_place(prev.canonical) == city_of_place(m.canonical)
            and text[prev.end:m.start].strip() == ""
        ):
            # 相连：留更具体的（名字更长的那个），保持首次出现的位置
            out[-1] = m if len(m.canonical) > len(prev.canonical) else prev
            continue
        out.append(m)
    return out


def _origin_mention(text: str, mentions: list[TripMention]) -> TripMention | None:
    """找出「从 X 出发」里的 X（出发地），返回它在 mentions 中的那一条。

    判据：出发地必须**紧邻**「出发」（中间只允许空白）。
    为什么要这个约束：「桂林玩两天，从阳朔出发」里的桂林不是出发地，
    只看「文本里出现过出发」会把出发地判错。
    """
    for m in _DEPART.finditer(text):
        pos = m.start()
        for mt in mentions:
            if mt.end <= pos and text[mt.end:pos].strip() == "":
                return mt
    return None


def _qualify(text: str, mention: TripMention) -> str:
    """判定这个提及所在子句的资格：denied / uncertain / affirmative。

    这是移植的核心：**按子句判**，不是按整句。
    「不要桂林，去阳朔」→ 桂林所在子句含否定 → denied；
    阳朔所在子句无否定 → affirmative → 最终 confirm(阳朔)。

    注意：**比较词不在这里判**。比较是"整轮"级别的属性（`decide_trip_object`
    里统一处理），若放进子句级，像「桂林和阳朔怎么选」这种比较词与对象
    在同一子句的情况会让两个对象都被标成 comparison，反而丢了 affirmative。
    """
    clause = _clause_of(text, mention.start)
    if _DENIED.search(clause):
        return "denied"
    if _UNCERTAIN.search(clause):
        return "uncertain"
    return "affirmative"


def decide_trip_object(
    message: str,
    current_destination: list[str] | None = None,
) -> TripObjectDecision:
    """判定这轮消息对行程对象的意图。

    `current_destination` 是会话里已确认的目的地（可为空）。
    """
    text = _normalize(message)
    if not text.strip():
        return TripObjectDecision("maintain")

    cities = _city_mentions(text)
    lodgings = _lodging_mentions(text)
    intent = "destination"
    if _LODGING.search(text) and lodgings:
        intent = "lodging"
    elif _MEAL.search(text) and not cities:
        intent = "meal"

    mentions = cities if intent != "lodging" else lodgings

    # 没有任何对象提及
    if not mentions:
        if intent == "meal":
            return TripObjectDecision("maintain", intent="meal")
        return TripObjectDecision("maintain")

    # 逐个子句判资格（denied / uncertain / affirmative）
    quals = [(m.canonical, _qualify(text, m)) for m in mentions]

    # 显式比较：**整轮**出现比较词且 >=2 个对象才判 compare。
    # 比较词不参与子句资格判定——否则「桂林和阳朔怎么选」里两个对象
    # 都会被标成 comparison，反而没有 affirmative 可确认。
    if len(mentions) >= 2 and _COMPARE.search(text):
        return TripObjectDecision(
            "compare", participants=tuple(mentions),
            clause_qualifications=tuple(quals), intent=intent,
        )

    # 只剩被否定的对象 → 用户把当前目标排除了，但没说新的 → clarify
    affirmed = [m for m, (_c, q) in zip(mentions, quals) if q == "affirmative"]
    uncertain = [m for m, (_c, q) in zip(mentions, quals) if q == "uncertain"]

    # 同城多提及先合并（「南宁青秀山」是一个目的地，不是两个）
    affirmed = _collapse_same_city(text, affirmed)

    if not affirmed and uncertain:
        return TripObjectDecision(
            "clarify", clarify_reason="uncertain",
            clause_qualifications=tuple(quals), intent=intent,
        )
    if not affirmed:
        # 全被否定（或只剩否定+比较但不足 2 个）→ 追问
        return TripObjectDecision(
            "clarify", clarify_reason="notSpecified",
            clause_qualifications=tuple(quals), intent=intent,
        )

    # ---- 出发地 ≠ 目的地（任务 2.1）----
    # 「从桂林出发去阳朔」是两个角色，不是二选一；「从桂林出发」只给了出发地。
    origin = _origin_mention(text, mentions)
    if origin is not None:
        dests = [m for m in affirmed if m is not origin]
        if not dests:
            # 只说了出发地：不写目的地（下游继续追问），但把出发地记下来
            return TripObjectDecision(
                "maintain", origin_target=origin,
                clause_qualifications=tuple(quals), intent=intent,
            )
        if len(dests) == 1:
            target = dests[0]
            changes = bool(current_destination) and city_of_place(target.canonical) not in (current_destination or [])
            return TripObjectDecision(
                "confirm", target=target, changes_target=changes, origin_target=origin,
                clause_qualifications=tuple(quals), intent=intent,
            )
        return TripObjectDecision(
            "confirm", participants=tuple(dests), origin_target=origin,
            changes_target=any(
                city_of_place(m.canonical) not in (current_destination or [])
                for m in dests
            ),
            clause_qualifications=tuple(quals), intent=intent,
        )

    # 多个肯定对象但无比较词 → 多目的地规划（**不再**一律 clarify）。
    # 用户说「桂林和阳朔都想去」已经给了完整需求，回一句「请先告诉我先去哪个」
    # 等于不听话；这里直接 confirm，由 fsm 写成 destination 列表。
    if len(affirmed) >= 2:
        return TripObjectDecision(
            "confirm", participants=tuple(affirmed),
            changes_target=any(
                city_of_place(m.canonical) not in (current_destination or [])
                for m in affirmed
            ),
            clause_qualifications=tuple(quals), intent=intent,
        )

    target = affirmed[0]
    changes = bool(current_destination) and city_of_place(target.canonical) not in (current_destination or [])
    return TripObjectDecision(
        "confirm", target=target, changes_target=changes,
        clause_qualifications=tuple(quals), intent=intent,
    )
