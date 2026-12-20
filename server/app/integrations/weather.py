"""天气工具——问答轨唯一真正新增的数据源（改造任务 4）。

接高德天气（v3/weather/weatherInfo），与 integrations/amap.py 同生态，复用现有
`AMAP_KEY`，无需新增 pip 依赖（httpx 已在 requirements 中）。

纪律：
- **不写进 fact_records**：天气是实时数据，valid_until 那套管不了几小时就变的数据。
- 独立键空间：weather:v1:{city}:{日期粒度}，TTL 900s（15 分钟）。
- 无 key / 调用失败 / 超时 → 返回 None（调用方走降级文案），**不编造温度或天气现象**。
- 今天走实况（lives）；明天/后天走高德 3 天预报（forecasts），不拿今天的实况冒充明天。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.core import clock, kv
from app.core.config import get_settings

logger = logging.getLogger("zhiyou.integrations.weather")

WEATHER_URL = "https://restapi.amap.com/v3/weather/weatherInfo"
_TIMEOUT_S = 3.0
_CACHE_TTL_S = 900
CITY_ADCODE = {
    "桂林市": "450300", "桂林": "450300", "阳朔县": "450321", "阳朔": "450321",
    "南宁市": "450100", "南宁": "450100", "柳州市": "450200", "柳州": "450200",
    "北海市": "450500", "北海": "450500",
}


@dataclass
class WeatherResult:
    city: str
    date: str
    observed_at: str
    text: str
    temp_c: str
    condition: str
    source: str
    #: 雨情严重度（0=无雨 1=小雨 2=中雨 3=大雨及以上 4=极端天气）。
    #: 由 `severity_of(condition)` 从天气现象文字推导（方案 B：高德不返回降水概率，
    #: 用现象做确定性近似，不做概率猜测）。
    rain_severity: int = 0


#: 天气现象 → 雨情严重度。**只做确定性映射**，不推断概率。
#: 高德 `weather` 字段是中文现象词（如「小雨」「中雨」「暴雨」「多云」）。
_RAIN_SEVERITY_RULES: tuple[tuple[tuple[str, ...], int], ...] = (
    (("特大暴雨", "大暴雨", "暴雨", "雷阵雨", "冰雹", "台风", "龙卷风"), 4),
    (("大雨", "暴雪", "大雪"), 3),
    (("中雨", "雨夹雪", "冻雨", "雷阵雨并伴有冰雹"), 2),
    (("小雨", "阵雨", "毛毛雨", "雨"), 1),
    (("阴", "多云", "晴", "雾", "霾", "浮尘", "扬沙", "沙尘"), 0),
)


def severity_of(condition: str) -> int:
    """把天气现象文字映射成 0–4 的雨情严重度（方案 B）。

    为什么不用降水概率：高德天气 API 只返回「现象 + 温度」，**没有**
    `precipitation_probability` 字段。与其编造一个概率数字，不如用现象做
    确定性分级——「暴雨」必然要调整户外行程，「小雨」提示带伞即可。
    这符合项目「不编造数据」的铁律。

    未知现象返回 0（不误伤）：宁可少拦一次，也不把正常行程判成雨天冲突。
    """
    text = (condition or "").strip()
    if not text:
        return 0
    for words, level in _RAIN_SEVERITY_RULES:
        for w in words:
            if w in text:
                return level
    return 0


def _target_date(date_hint: str) -> date | None:
    """date_hint → 目标日期；解析不出返回 None（未知日期不查，不编造）。"""
    today = clock.today()
    if date_hint in ("", "today"):
        return today
    if date_hint == "tomorrow":
        return today + timedelta(days=1)
    if date_hint == "day_after_tomorrow":
        return today + timedelta(days=2)
    try:
        return date.fromisoformat(date_hint)
    except (ValueError, TypeError):
        return None


def _granularity(date_hint: str) -> str:
    """缓存粒度：today / tomorrow / day_after_tomorrow / 具体日期。"""
    return date_hint if date_hint else "today"


def _cache_key(city: str, date_hint: str) -> str:
    return f"weather:v1:{city}:{_granularity(date_hint)}"


def fetch_weather(city: str, date_hint: str = "today") -> WeatherResult | None:
    """查询天气；任何失败返回 None（调用方降级），绝不编造数据。

    今天走实况（lives，含观测时间）；明天/后天走高德 3 天预报（forecasts）。
    预报只有日期级的白天/夜间温度与天气现象，展示时注明是预报而非实况。
    """
    city = (city or "").strip()
    if not city:
        return None
    target = _target_date(date_hint)
    if target is None:
        return None
    hit = kv.get(_cache_key(city, date_hint))
    if isinstance(hit, dict):
        return WeatherResult(**hit)

    key = (get_settings().amap_key or "").strip()
    if not key:
        return None
    adcode = CITY_ADCODE.get(city)
    if adcode is None:
        # 未知城市：不猜 adcode（避免查到别的城市）。
        return None

    try:
        import httpx

        with httpx.Client(timeout=_TIMEOUT_S) as client:
            resp = client.get(WEATHER_URL, params={
                "key": key, "city": adcode,
                "extensions": "all" if target != clock.today() else "base",
            })
            data = resp.json()
        if str(data.get("status")) != "1":
            return None

        if target == clock.today():
            lives = data.get("lives") or []
            if not lives:
                return None
            live = lives[0]
            result = WeatherResult(
                city=city, date=target.isoformat(),
                observed_at=str(live.get("reporttime") or datetime.now().isoformat(timespec="seconds")),
                text=f"{live.get('weather', '未知')}，{live.get('temperature', '?')}℃",
                temp_c=str(live.get("temperature") or ""),
                condition=str(live.get("weather") or ""),
                rain_severity=severity_of(str(live.get("weather") or "")),
                source="高德天气（实时实况）",
            )
        else:
            forecasts = data.get("forecasts") or []
            if not forecasts:
                return None
            forecast = forecasts[0]
            day = next((d for d in (forecast.get("casts") or [])
                        if str(d.get("date")) == target.isoformat()), None)
            if day is None:
                # 高德只预报未来 3 天，超出的日期不编造。
                return None
            day_text = str(day.get("dayweather") or "未知")
            night_text = str(day.get("nightweather") or "未知")
            result = WeatherResult(
                city=city, date=target.isoformat(),
                observed_at=str(forecast.get("reporttime") or datetime.now().isoformat(timespec="seconds")),
                text=f"白天{day_text}，夜间{night_text}，{day.get('nighttemp', '?')}~{day.get('daytemp', '?')}℃",
                temp_c=str(day.get("daytemp") or ""),
                condition=day_text,
                rain_severity=severity_of(day_text),
                source=f"高德天气（{target.isoformat()} 预报）",
            )
        kv.set_ex(_cache_key(city, date_hint), result.__dict__, _CACHE_TTL_S)
        return result
    except Exception as exc:
        logger.warning("weather_fetch_failed", extra={"extra_fields": {"city": city, "err": str(exc)}})
        return None
