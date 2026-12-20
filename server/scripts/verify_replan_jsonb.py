"""专项验证 replan 的 JSONB 修复：用同城、未被使用的 poi 做 add_poi。"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = "http://127.0.0.1:8010/api/v1"
sys.path.insert(0, r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server")
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")


def req(m, p, b=None, h=None, timeout=180):
    d = json.dumps(b).encode() if b is not None else None
    r = urllib.request.Request(BASE + p, data=d, method=m)
    r.add_header("Content-Type", "application/json")
    for k, v in (h or {}).items():
        r.add_header(k, v)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x:
            return x.status, json.loads(x.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:400]
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"


def slots_payload(days=2):
    return {
        "locale": "zh-CN", "days": days,
        "origin": {"name": "桂林市中心", "name_zh": "桂林市中心",
                   "lat": 25.274, "lng": 110.296, "poi_id": None},
        "party": {"adults": 2, "elders": 0, "children": 0},
        "start_date": "2026-12-20", "start_time": "09:00",
        "rhythm": "relaxed", "destination": ["桂林市"],
    }


ts = int(time.time())
em = f"rp{ts}@example.com"
req("POST", "/auth/register", {"email": em, "password": "RpPass123!", "locale": "zh-CN"})
st, lg = req("POST", "/auth/login", {"email": em, "password": "RpPass123!"})
H = {"Authorization": "Bearer " + lg["access_token"]}

st, it = req("POST", "/itineraries", {"request": slots_payload(), "locale": "zh-CN"}, H)
iid = it.get("itinerary_id") if isinstance(it, dict) else None
print(f"行程 {iid}")
if not iid:
    raise SystemExit(f"创建失败: {it}")

st, det = req("GET", f"/itineraries/{iid}", None, H)
plan = det.get("plan") or {}
used = {s.get("poi_id") for d in (plan.get("days") or [])
        for s in (d.get("stops") or []) if s.get("poi_id")}
print(f"行程已用 poi: {sorted(x for x in used if x and x > 0)}")

# 从库里找同城、active、未使用、且**距离不太远**的 scenic
# 教训：龙脊梯田在龙胜县，单程 2h+，加进去会触发 MAX_DRIVE_EXCEEDED（正确拒绝）。
# 这里要验证的是 **JSONB 落库**，所以要挑一个真能排进去的点。
from sqlalchemy.orm import Session  # noqa: E402

from app.core.db import get_engine  # noqa: E402
from app.models import Poi  # noqa: E402

s = Session(get_engine())
cands = (s.query(Poi)
         .filter(Poi.status == "active", Poi.category == "scenic",
                 Poi.city == "桂林市")
         .limit(120).all())

# 行程原点的经纬度（桂林市中心）
import math  # noqa: E402

OLAT, OLNG = 25.274, 110.296


def _dist_km(lat: float, lng: float) -> float:
    dx = (lng - OLNG) * 111.0 * math.cos(math.radians(OLAT))
    dy = (lat - OLAT) * 111.0
    return math.hypot(dx, dy)


target = None
picked = []
for p in sorted(cands, key=lambda x: _dist_km(float(x.lat), float(x.lng))):
    if p.id in used or p.id <= 0:
        continue
    d = _dist_km(float(p.lat), float(p.lng))
    if d > 15:      # 15km 内，单程半小时左右，一定能排进去
        continue
    target = p.id
    picked.append((p.id, p.name_zh, round(d, 1)))
    break
for pid_, name, d in picked:
    print(f"候选 poi: id={pid_} {name!r} 距市中心 {d}km")
s.close()

if not target:
    raise SystemExit("无合适候选（15km 内同城未使用点）")

key = str(uuid.uuid4())
# 注意 `add_poi` 的**严格契约**：默认要求「加新点且不丢旧站」，排不下就 NO_FIT。
# 实测第 1 天已排到 18:30，加任何点都会挤掉旧站 → 必须带 `allow_day_fallback`
# 才允许换天并丢弃次要站（这是设计行为，不是缺陷）。
st, rp = req("POST", f"/itineraries/{iid}/replan",
             {"change": {"type": "add_poi", "poi_id": target, "day_index": 1,
                         "allow_day_fallback": True}},
             {**H, "Idempotency-Key": key})
print(f"\nreplan add_poi({target}) -> status={st}")
if st != 200:
    print(f"  错误: {rp}")
else:
    print(f"  version={rp.get('version')}  diff={json.dumps(rp.get('diff'), ensure_ascii=False)[:200]}")
    # 幂等
    st2, rp2 = req("POST", f"/itineraries/{iid}/replan",
                   {"change": {"type": "add_poi", "poi_id": target, "day_index": 1,
                               "allow_day_fallback": True}},
                   {**H, "Idempotency-Key": key})
    print(f"  幂等重放 -> status={st2} version={rp2.get('version') if isinstance(rp2, dict) else '?'}")
    # 落库验证
    st3, det3 = req("GET", f"/itineraries/{iid}", None, H)
    v = det3.get("version") if isinstance(det3, dict) else None
    new_used = {s.get("poi_id") for d in ((det3.get("plan") or {}).get("days") or [])
                for s in (d.get("stops") or []) if s.get("poi_id")}
    print(f"  重新读取 version={v}  含新点={target in new_used}")
    print()
    print("=" * 60)
    ok = st == 200 and st2 == 200 and v and v >= 2 and target in new_used
    print("结论：" + ("replan + JSONB 落库 全部正确 ✅" if ok else "仍有问题 ❌"))
    print("=" * 60)
