"""槽位解析的底层工具：数字/日期/时刻（从 fsm.py 原样搬出，2026-12-20）。

**这是纯搬运，不是重写**：函数体与原 `fsm.py` 完全一致，只改了模块位置。
重构时若按理解重写，行为必然漂移（实测导致 14 个既有测试失败）。

职责
----
| 名字 | 用途 |
|---|---|
| `CN_NUM` / `CN_MONEY` / `EN_NUM` / `VI_NUM` | 四语数字表 |
| `cn_int(raw)` | 中文数字转 int（「三」「十五」「二十三」） |
| `today_iso()` | 项目时区的今天 |
| `extract_start_date(text)` | 从原话解析出发日期 |
| `extract_hour(text)` | 从原话解析出发时刻 |

约定
----
- 全部是**纯函数**，无副作用、不碰 DB；
- 解析不出返回 `None`（**不猜**），由调用方决定追问还是走 LLM；
- 保留原下划线名（`_cn_int` 等）作为别名，既有调用点无需改动。
"""
from __future__ import annotations

import re

from app.core import clock

_CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


_CN_MONEY = {"一百": 100, "两百": 200, "三百": 300, "四百": 400, "五百": 500, "六百": 600,
             "七百": 700, "八百": 800, "九百": 900, "一千": 1000, "两千": 2000}


_EN_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


_VI_NUM = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5}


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

# ---------------------------------------------------------------- 别名
# 原 `fsm.py` 里的模块私有名，保留以便既有代码与测试直接引用。
CN_NUM = _CN_NUM
CN_MONEY = _CN_MONEY
EN_NUM = _EN_NUM
VI_NUM = _VI_NUM
CN_HOUR = _CN_HOUR
HOUR_RE = _HOUR_RE
cn_int = _cn_int
today_iso = _today_iso
extract_start_date = _extract_start_date
extract_hour = _extract_hour
