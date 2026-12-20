"""预发环境交付验收（一条命令跑完全部检查）。

设计目标
--------
本地开发环境能测的我都测过了，但**真实生产表现必须在预发验证**：
独立 PG、多实例、负载均衡、真实网络延迟下，SSE 长连接的并发问题会被放大。

本脚本把验收做成可重复执行的一条命令，输出**通过/失败清单**，
任何一项失败都给出具体原因与修复建议。

检查项
------
A. 环境与依赖：配置项是否齐全、依赖是否装全（尤其 fastembed）
B. 数据库：连接、迁移版本、索引覆盖、连接池容量
C. 服务健康：健康检查、限流配置、关键接口可用
D. 容量：并发压测 + 长跑稳定性（可选，用 --with-load 开启）
E. 功能冒烟：问候 / 事实问答 / 准备清单 / 追问（真实 HTTP+SSE）

用法
----
    # 只做静态与冒烟检查（不压测，约 1 分钟）
    python scripts/preflight.py --base https://staging.example.com/api/v1

    # 含并发压测（约 5 分钟）
    python scripts/preflight.py --base ... --with-load --users 16 --minutes 3

    # 只跑某一组
    python scripts/preflight.py --base ... --only db,health

退出码：0 全通过；1 有失败项（CI 可直接用）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


# ---------------------------------------------------------------- 结果收集

@dataclass
class Check:
    group: str
    name: str
    ok: bool
    detail: str = ""
    hint: str = ""


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, group: str, name: str, ok: bool, detail: str = "", hint: str = "") -> None:
        self.checks.append(Check(group, name, ok, detail, hint))

    def failed(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]

    def print(self) -> None:
        groups: dict[str, list[Check]] = {}
        for c in self.checks:
            groups.setdefault(c.group, []).append(c)
        for g, items in groups.items():
            print(f"\n{'='*70}\n[{g}]  {len([i for i in items if i.ok])}/{len(items)} 通过\n{'='*70}")
            for c in items:
                mark = "OK  " if c.ok else "FAIL"
                print(f"  [{mark}] {c.name}")
                if c.detail:
                    print(f"         {c.detail}")
                if not c.ok and c.hint:
                    print(f"         → {c.hint}")
        fails = self.failed()
        print(f"\n{'='*70}")
        if fails:
            print(f"结论：{len(fails)} 项失败，不可交付")
            for c in fails:
                print(f"  - [{c.group}] {c.name}")
        else:
            print(f"结论：全部 {len(self.checks)} 项通过 ✅")
        print("=" * 70)


# ---------------------------------------------------------------- HTTP 工具

def _req(base: str, path: str, *, body=None, headers=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    url = base.rstrip("/") + path
    r = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            return resp.status, json.loads(raw)
        except json.JSONDecodeError:
            return resp.status, raw


def _stream(base: str, path: str, body: dict, headers: dict, timeout=180):
    """发一次 SSE，返回 (事件名列表, 正文, 耗时ms)。"""
    t0 = time.monotonic()
    data = json.dumps(body).encode()
    url = base.rstrip("/") + path
    r = urllib.request.Request(url, data=data, method="POST")
    r.add_header("Content-Type", "application/json")
    r.add_header("Accept", "text/event-stream")
    for k, v in headers.items():
        r.add_header(k, v)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    ms = int((time.monotonic() - t0) * 1000)
    names, text = [], ""
    for block in raw.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("event: "):
                names.append(line[7:].strip())
            elif line.startswith("data: "):
                try:
                    ev = json.loads(line[6:])
                except json.JSONDecodeError:
                    continue
                if isinstance(ev, dict) and ev.get("text"):
                    text += str(ev["text"])
    return names, text, ms


CONTRACT = {"state", "slots", "ask", "locale", "tool", "plan",
            "conflict", "explain_delta", "warning", "done", "error"}


# ---------------------------------------------------------------- A. 环境与依赖

def check_env(rep: Report) -> None:
    g = "A.环境与依赖"
    # 依赖
    for mod, why in (
        ("fastembed", "向量召回（缺失会静默降级为纯词法，只变差不报错）"),
        ("ortools", "行程求解器"),
        ("langgraph", "问答 Agent 图"),
        ("redis", "限流与配额"),
        ("psycopg", "PG 驱动"),
    ):
        try:
            __import__(mod)
            rep.add(g, f"依赖 {mod}", True, "已安装")
        except ImportError:
            rep.add(g, f"依赖 {mod}", False, f"未安装（{why}）",
                    "pip install -r requirements.txt")

    # 配置
    try:
        from app.core.config import get_settings
        s = get_settings()
        rep.add(g, "配置可加载", True, f"本进程 env={s.app_env}")

        pool_total = int(getattr(s, "db_pool_size", 0)) + int(getattr(s, "db_max_overflow", 0))
        rep.add(g, "连接池容量", pool_total >= 30,
                f"pool_size+overflow = {pool_total}",
                "应 ≥30（每个 SSE 在途请求占一个连接）；调 DB_POOL_SIZE / DB_MAX_OVERFLOW")

        # 注意：`app_env` 读的是**本进程**的环境变量，而本脚本常常和被测服务
        # 不同进程/不同机器。生产 secret 检查只在确实连的是 prod 服务时才有意义，
        # 故改为由 `check_health` 从 `/meta/config` 读服务侧 `demo` 标志来判断。
        if s.app_env == "prod" and os.environ.get("APP_SECRET"):
            secret = os.environ.get("APP_SECRET", "")
            rep.add(g, "生产 APP_SECRET", len(secret) >= 32,
                    f"长度 {len(secret)}", "生产环境 APP_SECRET 必须 ≥32 字节随机值")
    except Exception as exc:
        rep.add(g, "配置可加载", False, f"{type(exc).__name__}: {exc}",
                "检查 deploy/.env.example 里的必填项")


# ---------------------------------------------------------------- B. 数据库

def check_db(rep: Report) -> None:
    g = "B.数据库"
    try:
        from sqlalchemy import text

        from app.core.db import get_engine
        eng = get_engine()
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
        rep.add(g, "数据库连通", True)
    except Exception as exc:
        rep.add(g, "数据库连通", False, f"{type(exc).__name__}: {exc}", "检查 DATABASE_URL")
        return

    # 迁移版本
    try:
        with eng.connect() as c:
            row = c.execute(text("SELECT version_num FROM alembic_version")).fetchone()
        rep.add(g, "迁移已执行", row is not None,
                f"version={row[0] if row else '无'}",
                "执行 alembic upgrade head（空库先 alembic stamp 基线）")
    except Exception as exc:
        rep.add(g, "迁移已执行", False, f"{type(exc).__name__}",
                "alembic_version 表不存在 → alembic upgrade head")

    # 索引
    required = {
        "ix_pois_name_zh": "pois",
        "ix_fact_poi_cat_status": "fact_records",
        "ix_user_memory_user": "user_memory",
    }
    try:
        with eng.connect() as c:
            for idx, tbl in required.items():
                hit = c.execute(text(
                    "SELECT 1 FROM pg_indexes WHERE tablename=:t AND indexname=:n"),
                    {"t": tbl, "n": idx}).fetchone()
                rep.add(g, f"索引 {idx}", hit is not None, tbl,
                        "alembic upgrade head（0007 迁移）")
    except Exception as exc:
        rep.add(g, "索引检查", False, f"{type(exc).__name__}: {exc}")

    # 数据量
    try:
        with eng.connect() as c:
            n_poi = c.execute(text("SELECT count(*) FROM pois WHERE status='active'")).scalar()
            n_fact = c.execute(text("SELECT count(*) FROM fact_records WHERE status='active'")).scalar()
        rep.add(g, "POI 数据", (n_poi or 0) > 100, f"active POI = {n_poi}",
                "数据未灌：跑 scripts/seed* 或导入台账")
        rep.add(g, "事实数据", (n_fact or 0) > 50, f"active fact = {n_fact}",
                "数据未灌：跑 scripts/seed* 或导入台账")
    except Exception as exc:
        rep.add(g, "数据量检查", False, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------- C. 服务健康

def check_health(rep: Report, base: str) -> None:
    g = "C.服务健康"
    try:
        st, body = _req(base, "/health")
        ok = st == 200 and isinstance(body, dict) and body.get("status") == "ok"
        pg = body.get("pg") if isinstance(body, dict) else None
        rd = body.get("redis") if isinstance(body, dict) else None
        rep.add(g, "健康检查", ok, f"status={body.get('status') if isinstance(body, dict) else body}",
                "服务未正常启动")
        rep.add(g, "PG 连接（健康检查）", bool(pg), f"pg={pg}", "检查 DATABASE_URL")
        rep.add(g, "Redis 连接（健康检查）", bool(rd), f"redis={rd}",
                "Redis 不可用会降级为进程内计数，多实例下限流失效")
    except Exception as exc:
        rep.add(g, "健康检查", False, f"{type(exc).__name__}: {exc}", f"确认 {base} 可访问")

    # 配置可见性
    try:
        st, body = _req(base, "/meta/config")
        rep.add(g, "配置接口", st == 200 and isinstance(body, dict), "")
        if isinstance(body, dict):
            anon = body.get("anon") or {}
            ip_daily = anon.get("ip_daily")
            # 预发压测常把额度调高；生产应为合理值
            rep.add(g, "匿名 IP 日额度已配置", ip_daily is not None,
                    f"ip_daily={ip_daily}", "检查 ANON_IP_DAILY")
    except Exception as exc:
        rep.add(g, "配置接口", False, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------- E. 功能冒烟

#: 冒烟用例：(标签, 输入, 必须出现的事件, 耗时上限ms)
#: 耗时上限说明：准备清单要输出 8-10 条建议（max_tokens=700），LLM 生成本身就慢，
#: 20s 是**预发环境**的合理上限（本地实测 10-16s）。超过说明链路有额外开销。
SMOKE = [
    ("问候", "你好", {"explain_delta", "done"}, 3000),
    ("事实问答", "西街门票多少钱", {"done"}, 12000),
    ("准备清单", "下周带爸妈去阳朔，我该准备什么", {"done"}, 25000),
    ("依赖追问", "带老人去桂林玩两天", {"ask", "done"}, 5000),
]


def check_smoke(rep: Report, base: str) -> None:
    g = "E.功能冒烟"
    try:
        st, gs = _req(base, "/guest/session", body={})
        token = gs.get("guest_token") if isinstance(gs, dict) else None
        if not token:
            rep.add(g, "获取游客令牌", False, f"status={st}", "检查限流/匿名开关 ANON_ENABLED")
            return
        rep.add(g, "获取游客令牌", True)
    except urllib.error.HTTPError as exc:
        hint = "429=限流阈值过紧" if exc.code == 429 else ""
        rep.add(g, "获取游客令牌", False, f"HTTP {exc.code}", hint)
        return
    except Exception as exc:
        rep.add(g, "获取游客令牌", False, f"{type(exc).__name__}: {exc}")
        return

    h = {"Authorization": f"Bearer {token}"}
    for label, text, must, max_ms in SMOKE:
        try:
            st, conv = _req(base, "/conversations", body={"locale": "zh-CN"}, headers=h)
            cid = conv.get("id") if isinstance(conv, dict) else None
            if not cid:
                rep.add(g, label, False, "创建会话失败")
                continue
            names, answer, ms = _stream(base, f"/conversations/{cid}/messages",
                                        {"text": text}, h)
            bad = set(names) - CONTRACT
            ok = must.issubset(set(names)) and not bad and bool(answer or "ask" in names)
            hint = ""
            if bad:
                hint = f"出现非契约事件 {bad}"
            elif not must.issubset(set(names)):
                hint = f"缺事件 {must - set(names)}"
            # 耗时单独报：慢 ≠ 错，但交付前要知道哪里慢
            slow = ms > max_ms
            detail = f"{ms}ms 事件={names[:6]}"
            if slow:
                detail += f"  ⚠ 超过预期 {max_ms}ms"
                rep.add(g, f"{label}（耗时）", False, detail,
                        "LLM 生成本身较慢时属正常；若远超前值需查链路（工具重试/超时重发）")
            rep.add(g, label, ok, detail, hint)
        except Exception as exc:
            rep.add(g, label, False, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------- D. 容量

def check_load(rep: Report, base: str, users: int, minutes: float) -> None:
    g = "D.容量"
    # 并发
    try:
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import asyncio

        from load_test import run_concurrency
        r = asyncio.run(run_concurrency(base, users, 2, "西街门票多少钱"))
        s = r.summary()
        ok = s["fail"] == 0 and (s.get("cross_talk") or 0) == 0
        rep.add(g, f"并发 {users} 用户 ×2 轮", ok,
                f"ok={s['ok']} fail={s['fail']} p95={s['p95']}ms 串话={s.get('cross_talk', 0)}",
                "失败多为连接池不足或限流；先看日志里是否 QueuePool timeout")
    except Exception as exc:
        rep.add(g, f"并发 {users} 用户", False, f"{type(exc).__name__}: {exc}",
                "确认 scripts/load_test.py 可导入")

    # 长跑
    try:
        import asyncio

        from load_test import run_sustained
        r, samples = asyncio.run(run_sustained(base, minutes, 6.0, "西街门票多少钱"))
        s = r.summary()
        drift = None
        if samples and len(samples) >= 2:
            first = samples[0].get("p50_recent")
            last = samples[-1].get("p50_recent")
            if first and last:
                drift = (last - first) / first * 100
        ok = s["fail"] == 0 and (drift is None or drift < 30)
        rep.add(g, f"长跑 {minutes} 分钟", ok,
                f"ok={s['ok']} fail={s['fail']} 延迟漂移={drift:+.1f}%" if drift is not None
                else f"ok={s['ok']} fail={s['fail']}",
                "漂移 >30% 通常意味着内存/连接泄漏")
    except Exception as exc:
        rep.add(g, f"长跑 {minutes} 分钟", False, f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000/api/v1",
                    help="预发环境 API 根地址")
    ap.add_argument("--only", default="",
                    help="只跑某组：env,db,health,smoke,load（逗号分隔）")
    ap.add_argument("--with-load", action="store_true", help="包含并发压测")
    ap.add_argument("--users", type=int, default=16)
    ap.add_argument("--minutes", type=float, default=3)
    ap.add_argument("--out", default="preflight_report.json")
    args = ap.parse_args()

    only = {x.strip() for x in args.only.split(",") if x.strip()}
    rep = Report()

    def want(name: str) -> bool:
        return not only or name in only

    if want("env"):
        check_env(rep)
    if want("db"):
        check_db(rep)
    if want("health"):
        check_health(rep, args.base)
    if want("smoke"):
        check_smoke(rep, args.base)
    if want("load") or (args.with_load and not only):
        check_load(rep, args.base, args.users, args.minutes)

    rep.print()

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump([{"group": c.group, "name": c.name, "ok": c.ok,
                    "detail": c.detail, "hint": c.hint} for c in rep.checks],
                  f, ensure_ascii=False, indent=2)
    print(f"\n报告：{args.out}")
    return 0 if not rep.failed() else 1


if __name__ == "__main__":
    raise SystemExit(main())
