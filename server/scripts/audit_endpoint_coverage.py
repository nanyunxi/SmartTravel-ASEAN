"""端点覆盖审计：47 个 API 端点，哪些真的被验证过？

对照 `app/api/v1/*.py` 里的全部路由，逐个标注验证状态。
没验证过的一律标 ❌，不许写"应该没问题"。
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server")
API = ROOT / "app" / "api" / "v1"

#: 已验证的端点（来自 verify_business_matrix.py + 本轮手工 E2E）
#: 注意路径要带 `main.py` 挂载时的全局前缀（`/api/v1`），这里统一去掉该前缀后比较。
VERIFIED = {
    ("POST", "/auth/register"), ("POST", "/auth/login"), ("GET", "/auth/me"),
    ("POST", "/guest/session"), ("GET", "/health"), ("GET", "/healthz"),
    ("GET", "/meta/config"),
    ("POST", "/conversations"), ("GET", "/conversations"),
    ("GET", "/conversations/{conv_id}"),
    ("POST", "/conversations/{conv_id}/messages"),
    ("GET", "/conversations/{conv_id}/messages"),
    ("GET", "/itineraries"), ("GET", "/itineraries/{itinerary_id}"),
    ("GET", "/itineraries/{itinerary_id}/export"),
    ("GET", "/itineraries/{itinerary_id}/local-card"),
    ("POST", "/itineraries/{itinerary_id}/share"),
    ("GET", "/itineraries/{itinerary_id}/share"),
    ("DELETE", "/itineraries/{itinerary_id}/share"),
    ("GET", "/share/{token}"),
    ("POST", "/itineraries/{itinerary_id}/locks"),
    ("DELETE", "/itineraries/{itinerary_id}/locks/{poi_id}"),
    ("GET", "/pois"), ("GET", "/facts"),
    ("POST", "/facts/{fact_id}/feedback"),
}

#: 前端未使用 / 运维脚本专用 / 内部管理端点，**不属于"用户业务"**。
#: 单独列出，避免把"不该验的"算成缺口。
NON_USER_FACING = {
    ("POST", "/admin/imports"), ("GET", "/admin/imports"),
    ("PATCH", "/admin/facts/{fact_id}"), ("POST", "/admin/facts/{fact_id}/review"),
    ("POST", "/admin/facts/{fact_id}/offline"), ("PATCH", "/admin/pois/{poi_id}"),
    ("GET", "/admin/feedback"), ("PATCH", "/admin/feedback/{feedback_id}"),
    ("POST", "/admin/eval/runs"), ("GET", "/admin/eval/runs/{run_id}"),
}


def routes() -> list[tuple[str, str, str, int]]:
    """返回 [(method, path, 文件, 行号)]。"""
    out: list[tuple[str, str, str, int]] = []
    for py in sorted(API.glob("*.py")):
        src = py.read_text(encoding="utf-8")
        tree = ast.parse(src)
        # 找 router = APIRouter(prefix=...)
        prefix = ""
        for node in ast.walk(tree):
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute)
                    and node.value.func.attr == "APIRouter"):
                for kw in node.value.keywords:
                    if kw.arg == "prefix" and isinstance(kw.value, ast.Constant):
                        prefix = kw.value.value
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                        and isinstance(dec.func.value, ast.Name)
                        and dec.func.value.id == "router"
                        and dec.func.attr in ("get", "post", "put", "patch", "delete")):
                    if dec.args and isinstance(dec.args[0], ast.Constant):
                        path = prefix + dec.args[0].value
                        out.append((dec.func.attr.upper(), path, py.name, node.lineno))
    return out


def main() -> None:
    rs = routes()
    print("=" * 78)
    print(f"API 端点总数: {len(rs)}")
    print("=" * 78)

    verified, unverified = [], []
    for method, path, fname, line in rs:
        if (method, path) in VERIFIED:
            verified.append((method, path))
        else:
            unverified.append((method, path, fname, line))

    print(f"\n【已验证】{len(verified)} 个")
    for m, p in sorted(verified):
        print(f"  OK   {m:6} {p}")

    print(f"\n【未验证】{len(unverified)} 个")
    for m, p, f, ln in sorted(unverified, key=lambda x: (x[2], x[3])):
        print(f"  ❌   {m:6} {p:52} {f}:{ln}")

    pct = len(verified) * 100 // max(len(rs), 1)
    print()
    print("=" * 78)
    print(f"端点验证覆盖率: {len(verified)}/{len(rs)} = {pct}%")
    print("=" * 78)


if __name__ == "__main__":
    main()
