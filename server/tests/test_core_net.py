"""app.core.net.client_ip 的优先级单测（不依赖 PG/Redis）。

只信 nginx 显式覆盖的可信头：X-Real-IP > X-Forwarded-For 首段 > socket 地址。
"""
from __future__ import annotations

from fastapi import Request

from app.core.net import client_ip


def _request(headers: dict[str, str] | None = None, client_host: str = "10.0.0.1") -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "query_string": b"",
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()],
        "client": (client_host, 12345),
        "server": ("test", 80),
    }
    return Request(scope)


def test_prefers_x_real_ip_over_xff() -> None:
    req = _request({"X-Real-IP": "9.9.9.9", "X-Forwarded-For": "1.1.1.1, 2.2.2.2"})
    assert client_ip(req) == "9.9.9.9"


def test_falls_back_to_xff_first_segment() -> None:
    req = _request({"X-Forwarded-For": "1.1.1.1, 2.2.2.2"})
    assert client_ip(req) == "1.1.1.1"


def test_falls_back_to_socket_address() -> None:
    req = _request()
    assert client_ip(req) == "10.0.0.1"


def test_xff_whitespace_is_trimmed() -> None:
    req = _request({"X-Forwarded-For": "  8.8.8.8 , 9.9.9.9"})
    assert client_ip(req) == "8.8.8.8"
