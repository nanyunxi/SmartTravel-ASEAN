"""联网搜索集成——问答轨"本地没有也能取数"的数据源。

实现策略
--------
- 优先 **Bing HTML**（无需 key，可达性实测可用）；解析失败时退回 **百度**。
- 结果返回结构化 `{title, url, snippet}`，由 qa 工具层转成带出处的回答。
- **任何失败（无网络 / 解析不到 / 无结果）返回空列表**，绝不编造内容；
  调用方据此走"查不到就诚实说没有"的兜底。

纪律：这里只取"标题/链接/摘要"这些检索结果，不把搜索结果当权威事实，
最终回答的可信度仍以台账来源（source_quote）优先，搜索结果只作补充参考。
"""
from __future__ import annotations

import html as _html
import logging
import re

logger = logging.getLogger("zhiyou.integrations.web_search")

BING_URL = "https://www.bing.com/search?q={query}&setlang=zh-CN&count=8"
BAIDU_URL = "https://www.baidu.com/s?wd={query}&rn=8"
_TIMEOUT_S = 6.0

# Bing 结果块
_BING_BLOCK_RE = re.compile(r"<li class=\"b_algo\".*?</li>", re.S | re.I)
_BING_TITLE_RE = re.compile(r"<h2[^>]*>\s*<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", re.S | re.I)
_BING_SNIPPET_RE = re.compile(r"<p[^>]*>(.*?)</p>", re.S | re.I)

# 百度结果块（更宽松的兜底解析）
_BAIDU_BLOCK_RE = re.compile(r"<h3[^>]*>.*?<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", re.S | re.I)
_BAIDU_SNIPPET_RE = re.compile(r"<span[^>]*class=\"[^\"]*content-right[^\"]*\"[^>]*>(.*?)</span>", re.S | re.I)

_TAG_RE = re.compile(r"<[^>]+>")


def _clean(text: str) -> str:
    """去标签、解实体、压空白。"""
    text = _TAG_RE.sub(" ", text or "")
    text = _html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _fetch(url: str) -> str:
    import httpx

    with httpx.Client(timeout=_TIMEOUT_S, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0 (compatible; SmartTravelQA/1.0)"}) as client:
        return client.get(url).text


def _parse_bing(page: str) -> list[dict]:
    out: list[dict] = []
    for block in _BING_BLOCK_RE.findall(page):
        m = _BING_TITLE_RE.search(block)
        if not m:
            continue
        url, title = m.group(1), _clean(m.group(2))
        s = _BING_SNIPPET_RE.search(block)
        snippet = _clean(s.group(1)) if s else ""
        if title:
            out.append({"title": title, "url": url, "snippet": snippet})
    return out


def _parse_baidu(page: str) -> list[dict]:
    out: list[dict] = []
    for m in _BAIDU_BLOCK_RE.finditer(page):
        url, title = m.group(1), _clean(m.group(2))
        if not title:
            continue
        s = _BAIDU_SNIPPET_RE.search(page)
        snippet = _clean(s.group(1)) if s else ""
        out.append({"title": title, "url": url, "snippet": snippet})
    return out


def search(query: str, *, max_results: int = 3) -> list[dict]:
    """搜索并返回结构化结果；任何失败返回空列表（不编造）。"""
    query = (query or "").strip()
    if not query:
        return []
    try:
        page = _fetch(BING_URL.format(query=query))
        results = _parse_bing(page)
    except Exception as exc:
        logger.warning("web_search_bing_failed", extra={"extra_fields": {"query": query, "err": str(exc)}})
        results = []
    if not results:
        try:
            page = _fetch(BAIDU_URL.format(query=query))
            results = _parse_baidu(page)
        except Exception as exc:
            logger.warning("web_search_baidu_failed", extra={"extra_fields": {"query": query, "err": str(exc)}})
            results = []
    # 去掉明显是站内导航/广告的无效条目
    results = [r for r in results if r.get("title") and r.get("url", "").startswith("http")]
    return results[:max_results]
