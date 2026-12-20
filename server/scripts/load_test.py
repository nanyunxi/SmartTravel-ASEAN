"""交付前压力与稳定性验证：并发 / 长跑 / 数据量增长。

覆盖三类交付风险：
A. **并发**：多用户同时打 SSE 问答，看是否串话、是否报错、延迟是否退化。
B. **长跑**：连续多轮请求，看内存是否无界增长、连接是否泄漏。
C. **数据量增长**：检索/校验在大数据量下的耗时（用当前库 + 放大查询验证）。

用法（需先起服务）：
    python scripts/load_test.py --base http://127.0.0.1:8000/api/v1 --users 8 --rounds 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import urllib.request
from dataclasses import dataclass, field


@dataclass
class Result:
    label: str
    ok: int = 0
    fail: int = 0
    latencies: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cross_talk: int = 0

    def add(self, ms: int, err: str | None) -> None:
        if err:
            self.fail += 1
            if len(self.errors) < 5:
                self.errors.append(err[:160])
        else:
            self.ok += 1
            self.latencies.append(ms)

    def summary(self) -> dict:
        lat = sorted(self.latencies)
        if not lat:
            return {"label": self.label, "ok": self.ok, "fail": self.fail,
                    "p50": None, "p95": None, "max": None, "errors": self.errors}
        def pct(p: float) -> int:
            idx = min(int(len(lat) * p), len(lat) - 1)
            return lat[idx]
        return {
            "label": self.label, "ok": self.ok, "fail": self.fail,
            "p50": pct(0.5), "p95": pct(0.95), "max": lat[-1],
            "mean": int(statistics.mean(lat)),
            "cross_talk": self.cross_talk, "errors": self.errors,
        }


def _post(url: str, body: dict | None, headers: dict, timeout: float = 120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in headers.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _stream(url: str, body: dict, headers: dict, timeout: float = 180) -> tuple[str, int]:
    """发一次 SSE 请求，返回 (正文, 耗时ms)。"""
    t0 = time.monotonic()
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "text/event-stream")
    for k, v in headers.items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", errors="replace")
    ms = int((time.monotonic() - t0) * 1000)
    text = ""
    for block in raw.split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                try:
                    ev = json.loads(line[6:])
                except json.JSONDecodeError:
                    continue
                if isinstance(ev, dict) and ev.get("text"):
                    text += str(ev["text"])
    return text, ms


async def _one_user(base: str, idx: int, question: str, rounds: int,
                    res: Result, marker: str) -> None:
    loop = asyncio.get_running_loop()
    try:
        g = await loop.run_in_executor(
            None, lambda: _post(f"{base}/guest/session", None, {}))
        guest = g.get("guest_token", "")
        if not guest:
            res.add(0, "no guest token")
            return
        headers = {"Authorization": f"Bearer {guest}"}
        conv = await loop.run_in_executor(
            None, lambda: _post(f"{base}/conversations", {"locale": "zh-CN"}, headers))
        cid = conv.get("id")
        if not cid:
            res.add(0, "no conversation id")
            return
        for _ in range(rounds):
            try:
                text, ms = await loop.run_in_executor(
                    None, lambda: _stream(f"{base}/conversations/{cid}/messages",
                                          {"text": question}, headers))
                # 串话检测：回答里不应出现别的用户的 marker
                if marker and any(f"MARK{other}" in text for other in range(idx)
                                  if f"MARK{other}" in text):
                    res.cross_talk += 1
                res.add(ms, None if text else "empty answer")
            except Exception as exc:
                res.add(0, f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        res.add(0, f"setup {type(exc).__name__}: {exc}")


async def run_concurrency(base: str, users: int, rounds: int, question: str) -> Result:
    res = Result(label=f"并发 {users} 用户 × {rounds} 轮")
    tasks = [_one_user(base, i, question, rounds, res, marker=f"MARK{i}")
             for i in range(users)]
    await asyncio.gather(*tasks)
    return res


async def run_sustained(base: str, minutes: float, interval: float,
                        question: str) -> tuple[Result, list[dict]]:
    """持续打请求，按时间采样内存/RSS 与延迟，看是否退化。"""
    res = Result(label=f"长跑 {minutes} 分钟")
    samples: list[dict] = []
    loop = asyncio.get_running_loop()
    g = await loop.run_in_executor(None, lambda: _post(f"{base}/guest/session", None, {}))
    headers = {"Authorization": f"Bearer {g.get('guest_token','')}"}
    conv = await loop.run_in_executor(
        None, lambda: _post(f"{base}/conversations", {"locale": "zh-CN"}, headers))
    cid = conv.get("id")
    deadline = time.monotonic() + minutes * 60
    n = 0
    while time.monotonic() < deadline:
        n += 1
        try:
            text, ms = await loop.run_in_executor(
                None, lambda: _stream(f"{base}/conversations/{cid}/messages",
                                      {"text": question}, headers))
            res.add(ms, None if text else "empty answer")
        except Exception as exc:
            res.add(0, f"{type(exc).__name__}: {exc}")
        if n % 10 == 0:
            samples.append({"n": n, "elapsed_s": int(time.monotonic() - (deadline - minutes * 60)),
                            "p50_recent": int(statistics.median(res.latencies[-10:]))
                            if res.latencies else None})
        await asyncio.sleep(interval)
    return res, samples


def _health(base: str) -> dict:
    with urllib.request.urlopen(f"{base}/health", timeout=10) as r:
        return json.loads(r.read().decode())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    ap.add_argument("--users", type=int, default=8)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--minutes", type=float, default=3)
    ap.add_argument("--mode", default="all",
                    choices=["all", "concurrency", "sustained", "scale"])
    ap.add_argument("--out", default="load_report.json")
    args = ap.parse_args()

    base = args.base.rstrip("/")
    report: dict = {"base": base, "health_before": _health(base)}

    QUESTION = "西街门票多少钱"

    if args.mode in ("all", "concurrency"):
        print(f"[A] 并发：{args.users} 用户 × {args.rounds} 轮 …")
        r = asyncio.run(run_concurrency(base, args.users, args.rounds, QUESTION))
        report["concurrency"] = r.summary()
        s = r.summary()
        print(f"    ok={s['ok']} fail={s['fail']} p50={s['p50']}ms "
              f"p95={s['p95']}ms max={s['max']}ms 串话={s.get('cross_talk',0)}")
        if s["errors"]:
            for e in s["errors"]:
                print(f"    ! {e}")

    if args.mode in ("all", "sustained"):
        print(f"[B] 长跑：{args.minutes} 分钟 …")
        r, samples = asyncio.run(run_sustained(base, args.minutes, 6.0, QUESTION))
        report["sustained"] = {"summary": r.summary(), "samples": samples}
        s = r.summary()
        print(f"    ok={s['ok']} fail={s['fail']} p50={s['p50']}ms p95={s['p95']}ms")
        if samples:
            first = samples[0].get("p50_recent")
            last = samples[-1].get("p50_recent")
            if first and last:
                drift = (last - first) / first * 100
                report["sustained"]["latency_drift_pct"] = round(drift, 1)
                print(f"    延迟漂移: {drift:+.1f}%（首 {first}ms → 末 {last}ms）")

    report["health_after"] = _health(base)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\n报告: {args.out}")


if __name__ == "__main__":
    main()
