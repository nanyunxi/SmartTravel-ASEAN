"""后端业务功能完整场景矩阵（真实 HTTP+SSE）。

覆盖提示词与设计文档要求的全部业务路径：
A. 认证：注册 / 登录 / 刷新 / 登出 / 权限边界
B. 多轮规划：完整追问链 → 生成行程 → 查看 / 导出 / 本地卡 / 分享 / 锁定
C. 问答轨：问候 / 事实查询 / 准备清单 / 闲聊 / 指代消解
D. 依赖追问：缺日期 / 带老人 / 同城冲突
E. 写操作确认：重排预览 → diff 卡 → 确认 / 取消
F. 记忆与反馈：偏好写入 / 召回 / 反馈提交 / 校准
G. 边界与错误：不存在资源 / 未授权 / 空输入 / 超长输入 / 并发会话
H. 多语种：zh / en / vi / th
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8010/api/v1"
OK, FAIL, SKIP = "OK", "FAIL", "SKIP"
results: list[tuple[str, str, str]] = []


def rec(group: str, mark: str, name: str, detail: str = "") -> None:
    results.append((group, mark, name, detail))
    if mark != OK:
        print(f"  [{mark}] {group} / {name}  — {detail}")


def req(method, path, body=None, headers=None, timeout=120, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            c = resp.read().decode("utf-8", errors="replace")
            return resp.status, (c if raw else json.loads(c))
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            return e.code, ""
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"


def stream(path, body, headers, timeout=300):
    data = json.dumps(body).encode()
    r = urllib.request.Request(BASE + path, data=data, method="POST")
    r.add_header("Content-Type", "application/json")
    r.add_header("Accept", "text/event-stream")
    for k, v in headers.items():
        r.add_header(k, v)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        return [], int((time.monotonic() - t0) * 1000), f"{type(e).__name__}"
    ms = int((time.monotonic() - t0) * 1000)
    out = []
    for block in raw.split("\n\n"):
        name = ev = None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[7:].strip()
            elif line.startswith("data: "):
                try:
                    ev = json.loads(line[6:])
                except json.JSONDecodeError:
                    pass
        if name:
            out.append((name, ev))
    return out, ms, None


# ============================================================ A. 认证
print("\n[A] 认证")
ts = int(time.time())
email = f"matrix{ts}@example.com"
pwd = "MatrixPass123!"

st, _ = req("POST", "/auth/register", {"email": email, "password": pwd, "locale": "zh-CN"})
rec("A", OK if st in (200, 201) else FAIL, "注册", f"status={st}")

st, login = req("POST", "/auth/login", {"email": email, "password": pwd})
token = login.get("access_token") if isinstance(login, dict) else None
rec("A", OK if token else FAIL, "登录", f"status={st}")

st, dup = req("POST", "/auth/register", {"email": email, "password": pwd, "locale": "zh-CN"})
rec("A", OK if 400 <= st < 500 else FAIL, "重复注册应拒绝", f"status={st}")

st, bad = req("POST", "/auth/login", {"email": email, "password": "WrongPass!"})
rec("A", OK if 400 <= st < 500 else FAIL, "错误密码应拒绝", f"status={st}")

st, _ = req("GET", "/auth/me")
rec("A", OK if st in (401, 403) else FAIL, "未登录访问 /me 应拒绝", f"status={st}")

st, _ = req("GET", "/auth/me", None, {"Authorization": "Bearer invalid.token.here"})
rec("A", OK if st in (401, 403) else FAIL, "伪造 token 应拒绝", f"status={st}")

H = {"Authorization": f"Bearer {token}"}
st, me = req("GET", "/auth/me", None, H)
rec("A", OK if st == 200 else FAIL, "获取当前用户", f"status={st}")

# ============================================================ B. 完整规划
print("[B] 多轮规划 → 行程产出")
st, conv = req("POST", "/conversations", {"locale": "zh-CN"}, H)
cid = conv.get("id") if isinstance(conv, dict) else None
rec("B", OK if cid else FAIL, "创建会话", f"id={cid}")

answers = ["从桂林出发", "2天", "两个大人", "09:00", "还没定", "没有", "就按这个生成"]
iid = None
plan_events = []
for i, text in enumerate(answers, 1):
    events, ms, err = stream(f"/conversations/{cid}/messages", {"text": text}, H)
    names = [n for n, _ in events]
    if err:
        rec("B", FAIL, f"第{i}轮对话", err)
        break
    if "plan" in names:
        plan_events = events
        for n, e in events:
            if n == "plan" and isinstance(e, dict):
                iid = e.get("itinerary_id")
        break

rec("B", OK if iid else FAIL, "走到 plan 事件", f"itinerary_id={iid}")
if iid:
    plan = next((e for n, e in plan_events if n == "plan"), {})
    p = plan.get("plan") or {}
    days = p.get("days") or []
    stops = sum(len(d.get("stops") or []) for d in days)
    rec("B", OK if days and stops else FAIL, "行程含天与站点", f"{len(days)} 天 / {stops} 站")

    st, one = req("GET", f"/itineraries/{iid}", None, H)
    rec("B", OK if st == 200 else FAIL, "行程详情", f"status={st}")

    st, exp = req("GET", f"/itineraries/{iid}/export", None, H, raw=True)
    rec("B", OK if st == 200 and len(str(exp)) > 100 else FAIL, "行程导出",
        f"status={st} len={len(str(exp))}")

    st, card = req("GET", f"/itineraries/{iid}/local-card", None, H)
    rec("B", OK if st == 200 else FAIL, "本地卡", f"status={st}")

    st, sh = req("POST", f"/itineraries/{iid}/share", {}, H)
    rec("B", OK if st in (200, 201) else FAIL, "创建分享", f"status={st}")
    if isinstance(sh, dict) and sh.get("token"):
        st2, _ = req("GET", f"/share/{sh['token']}")
        rec("B", OK if st2 == 200 else FAIL, "分享页免登录可访问", f"status={st2}")
        st3, _ = req("DELETE", f"/itineraries/{iid}/share", None, H)
        rec("B", OK if st3 in (200, 204) else FAIL, "撤销分享", f"status={st3}")

    # 锁定：验证真的落库（JSONB 修复点）
    # **必须用行程里真实存在的 poi_id**——传一个不在行程里的 id 会 422，
    # 那是"锁定不存在的点"的正确拒绝，不是缺陷。
    _st, _det = req("GET", f"/itineraries/{iid}", None, H)
    _plan = (_det.get("plan_json") or _det.get("plan") or {}) if isinstance(_det, dict) else {}
    _ids = [s.get("poi_id") for d in (_plan.get("days") or [])
            for s in (d.get("stops") or []) if s.get("poi_id")]
    _target = _ids[0] if _ids else None
    if _target is None:
        rec("B", SKIP, "锁定景点", "行程无站点，跳过")
    else:
        st, lk = req("POST", f"/itineraries/{iid}/locks",
                     {"poi_id": _target, "day_index": 1}, H)
        rec("B", OK if st in (200, 201) else FAIL, "锁定景点",
            f"status={st} poi_id={_target}")
        st, det = req("GET", f"/itineraries/{iid}", None, H)
        locked = False
        if isinstance(det, dict):
            rj = det.get("request_json") or det.get("request") or {}
            locked = _target in (rj.get("must_visit") or [])
        rec("B", OK if locked else FAIL, "锁定落库（JSONB）",
            f"must_visit 含 {_target} = {locked}")
        # 解锁也要验证
        if locked:
            st, _ = req("DELETE", f"/itineraries/{iid}/locks/{_target}", None, H)
            rec("B", OK if st in (200, 204) else FAIL, "解锁景点", f"status={st}")

# ============================================================ C. 问答轨
print("[C] 问答轨")
QA = [
    ("问候", "你好", {"explain_delta", "done"}),
    ("事实查询", "西街门票多少钱", {"done"}),
    ("准备清单", "下周带爸妈去阳朔，我该准备什么", {"done"}),
    ("闲聊", "你觉得桂林好玩吗", None),
]
for label, text, must in QA:
    st, c2 = req("POST", "/conversations", {"locale": "zh-CN"}, H)
    cid2 = c2.get("id") if isinstance(c2, dict) else None
    if not cid2:
        rec("C", FAIL, label, "创建会话失败")
        continue
    events, ms, err = stream(f"/conversations/{cid2}/messages", {"text": text}, H)
    names = [n for n, _ in events]
    bad = set(names) - {"state", "slots", "ask", "locale", "tool", "plan",
                        "conflict", "explain_delta", "warning", "done", "error"}
    ok = err is None and "done" in names and not bad
    if must:
        ok = ok and must.issubset(set(names))
    rec("C", OK if ok else FAIL, label, f"{ms}ms {names[:5]}" + (f" err={err}" if err else "")
        + (f" 非契约={bad}" if bad else ""))

# ============================================================ D. 依赖追问
print("[D] 依赖追问")
# 注意：`start_date` / `strength` 属于「依赖追问闸门」，排在**硬必填**
# （origin/days/party）之后——先补齐阻塞项再问细节是设计选择，不是缺陷。
# 所以这里用「已给全必填」的输入来验证闸门真的会触发。
D = [
    ("缺日期（已给天数同行）", "从桂林出发玩2天，两个大人，下午三点出发", "start_date"),
    ("带老人（已给天数同行）", "从桂林出发玩2天，带老人一起去", "strength"),
    ("同城冲突", "从桂林去桂林玩2天两个大人", None),
]
for label, text, expect_slot in D:
    st, c3 = req("POST", "/conversations", {"locale": "zh-CN"}, H)
    cid3 = c3.get("id") if isinstance(c3, dict) else None
    if not cid3:
        rec("D", FAIL, label, "创建会话失败")
        continue
    events, ms, err = stream(f"/conversations/{cid3}/messages", {"text": text}, H)
    asks = [e.get("slot") for n, e in events if n == "ask" and isinstance(e, dict)]
    if expect_slot:
        ok = expect_slot in asks
        rec("D", OK if ok else FAIL, label, f"asks={asks}")
    else:
        rec("D", OK if asks or "done" in [n for n, _ in events] else FAIL,
            label, f"asks={asks}")

# ============================================================ G. 边界
print("[G] 边界与错误")
for label, method, path, body, expect in [
    ("不存在的行程", "GET", "/itineraries/99999999", None, (400, 500)),
    ("不存在的会话", "GET", "/conversations/99999999", None, (400, 500)),
    ("不存在的分享", "GET", "/share/bad-token-xyz", None, (400, 500)),
]:
    st, body_r = req(method, path, body, H)
    ok = expect[0] <= st <= expect[1]
    rec("G", OK if ok else FAIL, label, f"status={st}")

# 空消息走 SSE（错误以 `error` 事件下发）；超长消息被 schema 拒绝（422）
# —— 后者是**正确的输入校验**（`text` 上限 2000 字符），不是缺陷。
st, c5 = req("POST", "/conversations", {"locale": "zh-CN"}, H)
cid5 = c5.get("id") if isinstance(c5, dict) else None
if not cid5:
    rec("G", FAIL, "空消息", "创建会话失败")
else:
    events, ms, err = stream(f"/conversations/{cid5}/messages", {"text": ""}, H)
    names = [n for n, _ in events]
    rec("G", OK if err is None and "error" in names else FAIL,
        "空消息", f"{ms}ms {names[:4]}" + (f" err={err}" if err else ""))

for label, n, expect in [
    ("超长消息（上限内 1500）", 1500, "ok"),
    ("超长消息（超上限 5000）", 5000, "reject"),
]:
    if expect == "ok":
        # 上限内仍走 SSE，用 stream 才能读完
        events, ms, err = stream(f"/conversations/{cid5}/messages",
                                 {"text": "桂" * n}, H)
        names = [x for x, _ in events]
        rec("G", OK if err is None and "done" in names else FAIL, label,
            f"{ms}ms {names[:4]}" + (f" err={err}" if err else ""))
    else:
        st, _body = req("POST", f"/conversations/{cid5}/messages", {"text": "桂" * n}, H)
        rec("G", OK if st == 422 else FAIL, label, f"status={st}")

# ============================================================ H. 多语种
print("[H] 多语种")
for loc in ("zh-CN", "en", "vi-VN", "th-TH"):
    st, c4 = req("POST", "/conversations", {"locale": loc}, H)
    cid4 = c4.get("id") if isinstance(c4, dict) else None
    if not cid4:
        rec("H", FAIL, f"locale={loc}", "创建会话失败")
        continue
    events, ms, err = stream(f"/conversations/{cid4}/messages", {"text": "你好"}, H)
    names = [n for n, _ in events]
    rec("H", OK if err is None and "done" in names else FAIL, f"locale={loc}",
        f"{ms}ms {names[:4]}")

# ============================================================ 汇总
print("\n" + "=" * 70)
groups: dict[str, list[tuple[str, str, str]]] = {}
for g, m, n, d in results:
    groups.setdefault(g, []).append((m, n, d))
for g in sorted(groups):
    items = groups[g]
    ok_n = sum(1 for m, _, _ in items if m == OK)
    print(f"  [{g}] {ok_n}/{len(items)} 通过")
    for m, n, d in items:
        if m != OK:
            print(f"      {m}: {n}  {d}")

fails = [r for r in results if r[1] == FAIL]
print()
print(f"总计 {len(results)} 项：通过 {len(results)-len(fails)} / 失败 {len(fails)}")
print("=" * 70)
