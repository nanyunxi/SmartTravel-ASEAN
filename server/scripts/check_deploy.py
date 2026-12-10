"""部署文件静态校验（本机无 Docker 时的替代验证）。

`docker compose config` / `nginx -t` 需要 Docker，本机不可用时用它兜住
"YAML 写错、变量漏配、挂载路径不存在、密钥被打进镜像"这类**能静态发现**的问题。

校验项：
1. docker-compose.yml 可被 YAML 解析，且 5 个服务齐全；
2. 每个服务引用的挂载路径在仓库内真实存在；
3. `.env.example` 覆盖 config.py 读取的全部环境变量（漏配会让容器起来后行为异常）；
4. `.dockerignore` 覆盖了密钥文件与超大目录（防 .env.local 被打进镜像）；
5. Dockerfile 里不出现 `COPY . .`（同上，白名单 COPY 才安全）。

用法：python scripts/check_deploy.py   （在 server/ 下运行）
退出码非 0 表示有不通过项。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

SERVER = Path(__file__).resolve().parents[1]
REPO = SERVER.parent
DEPLOY = REPO / "deploy"

problems: list[str] = []
notes: list[str] = []


def fail(msg: str) -> None:
    problems.append(msg)


def ok(msg: str) -> None:
    notes.append(msg)


# ---------------- 1) compose 结构 ----------------

def check_compose() -> None:
    path = DEPLOY / "docker-compose.yml"
    if not path.exists():
        fail(f"缺少 {path}")
        return
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    services = data.get("services") or {}
    expected = {"nginx", "api", "scheduler", "pg", "redis"}
    missing = expected - set(services)
    if missing:
        fail(f"compose 缺服务：{sorted(missing)}")
    else:
        ok(f"compose 五服务齐全：{sorted(expected)}")

    for name, svc in services.items():
        if not isinstance(svc, dict):
            fail(f"服务 {name} 结构异常")
            continue
        if "mem_limit" not in svc:
            fail(f"服务 {name} 未设 mem_limit（2C2G 机器必须限内存）")
        if "restart" not in svc:
            fail(f"服务 {name} 未设 restart 策略")
        if "logging" not in svc:
            fail(f"服务 {name} 未设日志轮转（默认 json-file 会撑爆磁盘）")

    # api / scheduler 必须走 entrypoint，且角色不同（迁移只能由 api 做）
    api_cmd = " ".join(services.get("api", {}).get("command", []))
    sch_cmd = " ".join(services.get("scheduler", {}).get("command", []))
    if "--role" not in api_cmd or "api" not in api_cmd:
        fail(f"api 未通过 entrypoint 以 api 角色启动：{api_cmd!r}")
    if "--role" not in sch_cmd or "scheduler" not in sch_cmd:
        fail(f"scheduler 未通过 entrypoint 以 scheduler 角色启动：{sch_cmd!r}")

    # 卷挂载路径必须存在
    for name, svc in services.items():
        for vol in svc.get("volumes") or []:
            if not isinstance(vol, str) or not vol.startswith("."):
                continue
            host = (DEPLOY / vol.split(":")[0]).resolve()
            if not host.exists():
                fail(f"服务 {name} 挂载的宿主机路径不存在：{host}")
            else:
                ok(f"服务 {name} 挂载路径存在：{vol.split(':')[0]}")


# ---------------- 2) env 覆盖 ----------------

def check_env_example() -> None:
    cfg = SERVER / "app" / "core" / "config.py"
    example = DEPLOY / ".env.example"
    if not cfg.exists() or not example.exists():
        fail("缺少 config.py 或 .env.example")
        return

    read = set(re.findall(r'os\.environ\.get\("([A-Z0-9_]+)"', cfg.read_text(encoding="utf-8")))
    # 允许有代码内缺省值但仍建议列出的变量；DATABASE_URL/REDIS_URL/APP_SECRET 直接读环境
    read |= {"DATABASE_URL", "REDIS_URL", "APP_SECRET", "PG_PASSWORD"}
    listed = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", example.read_text(encoding="utf-8"), re.MULTILINE))

    missing = sorted(read - listed)
    if missing:
        fail(f".env.example 未覆盖这些环境变量：{missing}")
    else:
        ok(f".env.example 覆盖全部 {len(read)} 个环境变量")


# ---------------- 3) 密钥不进镜像 ----------------

SENSITIVE = (".env.local", ".venv", ".mypy_cache", ".devpg")


def check_dockerignore() -> None:
    di = SERVER / ".dockerignore"
    if not di.exists():
        fail("缺少 server/.dockerignore（.env.local 含真实密钥，会被 COPY 进镜像）")
        return
    text = di.read_text(encoding="utf-8")
    for item in SENSITIVE:
        if item not in text:
            fail(f".dockerignore 未排除 {item}")
    if ".env.local" in text:
        ok("server/.dockerignore 已排除 .env.local")

    # Dockerfile 不得出现 COPY . .
    dockerfile = SERVER / "Dockerfile"
    if not dockerfile.exists():
        fail("缺少 server/Dockerfile")
        return
    df = dockerfile.read_text(encoding="utf-8")
    for line in df.splitlines():
        stripped = line.strip()
        if stripped.startswith("COPY") and re.search(r"COPY\s+(--\S+\s+)*\.\s+\.", stripped):
            fail(f"Dockerfile 出现 COPY . .：{stripped}")
    ok("Dockerfile 使用白名单 COPY")

    for must in ("USER ", "HEALTHCHECK", "requirements.txt"):
        if must not in df:
            fail(f"Dockerfile 缺少 {must}")


# ---------------- 4) nginx SSE 配置 ----------------

def check_nginx() -> None:
    conf = DEPLOY / "nginx.conf"
    if not conf.exists():
        fail("缺少 deploy/nginx.conf")
        return
    text = conf.read_text(encoding="utf-8")
    if "proxy_buffering off" not in text:
        fail("nginx.conf 缺少 proxy_buffering off（SSE 会退化成一次性）")
    if "server {" not in text:
        fail("nginx.conf 缺 server{} 块")
    if "try_files $uri $uri/ /index.html" not in text:
        fail("nginx.conf 缺 SPA 回退，刷新子路由会 404")
    ok("nginx.conf 含 SSE 关缓冲 + SPA 回退")


def main() -> None:
    check_compose()
    check_env_example()
    check_dockerignore()
    check_nginx()

    for n in notes:
        print(f"  ok  {n}")
    if problems:
        print("\n不通过项：")
        for p in problems:
            print(f"  FAIL  {p}")
        sys.exit(1)
    print(f"\n全部通过（{len(notes)} 项）")


if __name__ == "__main__":
    main()
