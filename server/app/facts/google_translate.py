"""Google 翻译客户端（非官方接口，带限流与重试）。

为什么用它
----------
实测对比（2026-12-20）：现用 `glm-4-flash` 机翻越南语会把
`遇龙河竹筏` 译成 `thuyền bamboo`（英文混入）、`鞋套` 译成 `túi chân`（脚袋），
而 Google 给出 `bè tre trên sông Ngọc Long` / `bao giày`（正确）。

专名的汉越音处理也是对的：`遇龙河=Sông Ngọc Long`、`西街=Phố Tây`、
`象鼻山=Đồi Vòi Voi`——与越南旅游站实际用法一致。

接口说明
--------
用 `clients5.google.com/translate_a/t`（Chrome 字典扩展接口）。
`translate.googleapis.com` 在本机不可达、`translate.google.com/translate_a`
返回 429，此端点实测可用。

**非官方接口**，有间歇性限流（返回空）。策略：
- 每次请求间隔 0.35s；
- 空返回重试 3 次（退避 0.8s / 1.6s / 2.4s）；
- 连续失败 5 次则中止整批（避免烧光配额）。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import httpx

_ENDPOINT = "https://clients5.google.com/translate_a/t"
_UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/120.0 Safari/537.36")
}

#: 中文 -> 目标语种代码
LANG = {"vi-VN": "vi", "th-TH": "th", "en": "en"}


@dataclass
class GoogleTranslator:
    """带限流与重试的 Google 翻译。"""

    interval: float = 0.05          # 请求间隔（秒）。实测单次延迟 2.5s 才是瓶颈，间隔不必大
    max_retries: int = 3
    max_consecutive_fail: int = 5
    _last_call: float = field(default=0.0, init=False)
    _fail_streak: int = field(default=0, init=False)
    _client: httpx.Client | None = field(default=None, init=False)

    def _throttle(self) -> None:
        wait = self.interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _client_or_new(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=12, headers=_UA,
                                        follow_redirects=True)
        return self._client

    def translate(self, text: str, target_locale: str) -> str | None:
        """翻译一段文本。失败返回 None（调用方决定跳过还是中止）。"""
        src = (text or "").strip()
        tl = LANG.get(target_locale)
        if not src or not tl:
            return None
        if self._fail_streak >= self.max_consecutive_fail:
            raise RuntimeError(
                f"连续失败 {self._fail_streak} 次，中止（可能被限流）")

        for attempt in range(self.max_retries + 1):
            self._throttle()
            try:
                r = self._client_or_new().get(
                    _ENDPOINT,
                    params={"client": "dict-chrome-ex", "sl": "zh-CN",
                            "tl": tl, "q": src},
                )
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                data = r.json()
                out = _extract(data)
                if out:
                    self._fail_streak = 0
                    return out
            except Exception:
                pass
            # 退避重试
            if attempt < self.max_retries:
                time.sleep(0.8 * (attempt + 1))

        self._fail_streak += 1
        return None

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


def _extract(data: object) -> str | None:
    """从 Google 的各种返回形态里取译文。

    实测返回可能是：
    - `["译文"]`
    - `[["译文", "原文", ...]]`
    - `[["译文"]]`
    """
    if not isinstance(data, list) or not data:
        return None
    first = data[0]
    if isinstance(first, str):
        return first.strip() or None
    if isinstance(first, list) and first:
        second = first[0]
        if isinstance(second, str):
            return second.strip() or None
        if isinstance(second, list) and second and isinstance(second[0], str):
            return second[0].strip() or None
    return None


#: 术语后处理：Google 仍会保留少量英文/错误译法，这里定点替换。
#: 只做**确定性**替换（中文术语 -> 已核实的本土说法），不猜。
POST_FIX_VI: dict[str, str] = {
    "Silver Beach": "Bãi biển Bạc",
    "West Street": "Phố Tây",
    "Yulong River": "Sông Ngọc Long",
    "Li River": "Sông Ly Giang",
    "bamboo": "tre",
    "WeChat": "WeChat",          # 品牌名保留
}

POST_FIX_TH: dict[str, str] = {
    "Silver Beach": "หาดเงิน",
    "West Street": "ถนนซีเจีย",
    "Yulong River": "แม่น้ำอวี้หลง",
    "Li River": "แม่น้ำหลีเจียง",
    "bamboo": "ไม้ไผ่",
}


def apply_post_fix(text: str, locale: str) -> str:
    """应用术语后处理 + 时间格式规范化。

    **2026-12-21 补时间格式**：Google 泰语会把 `10:00` 译成 `10.00`
    （泰语惯用点号分隔时分），数字守卫 `_normalize_numbers` 严格比对字符串，
    判为「数字不一致」→ 整条译文被拒。实测 98 条 hours 事实全部因此无法补齐。

    修法：把目标语种输出里的 `HH.MM` 还原成 `HH:MM`，与中文原文格式一致。
    **不改数字守卫**——守卫严格是对的，只让译文符合原文的书写格式。

    只匹配「1-2 位.2 位」且前后不是数字（避免误伤 `10.5 公里` 这类小数）。
    """
    out = text or ""
    table = POST_FIX_VI if locale == "vi-VN" else (
        POST_FIX_TH if locale == "th-TH" else {})
    for bad, good in table.items():
        if bad != good:
            out = out.replace(bad, good)
    if locale == "th-TH":
        # 10.00 -> 10:00；前后不能紧邻数字或小数点，避免改到 3.1415
        out = _TH_TIME_RE.sub(r"\1:\2", out)
    return out


#: 泰语时间 `HH.MM`（前后不接数字，避免误伤小数）
_TH_TIME_RE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{2})(?!\d)")
