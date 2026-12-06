"""客户端 IP 解析（匿名护栏按 IP 计数，见设计文档 §13）。

只信 nginx 显式覆盖的可信头：
- 优先 `X-Real-IP`：由 nginx 用 `$remote_addr` 覆盖，客户端无法伪造；
- 其次 `X-Forwarded-For` 第一段：直连（未过 nginx）场景；
- 最后回退 socket 地址。

不要直接信任客户端自带的 `X-Forwarded-For` 第一段（可伪造），
否则"每 IP 5 次/日"会被绕过。
"""
from __future__ import annotations

from fastapi import Request


def client_ip(request: Request) -> str:
    real = request.headers.get("X-Real-IP")
    if real:
        return real.strip()
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
