"""CI 里用于断言"0 skipped"的 junit 解析脚本（本地复现同一段逻辑）。

用法：
    python scripts/check_junit_skipped.py junit.xml
退出码：0 = 全部执行且无跳过；1 = 有跳过 / 无用例 / 文件缺失。
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET


def main(path: str) -> int:
    try:
        root = ET.parse(path).getroot()
    except FileNotFoundError:
        print(f"FAIL: {path} not found", file=sys.stderr)
        return 1
    except ET.ParseError as exc:
        print(f"FAIL: cannot parse {path}: {exc}", file=sys.stderr)
        return 1

    # pytest 的 junit 根节点既可能是 <testsuites> 也可能是 <testsuite>。
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    total = sum(int(s.get("tests", 0) or 0) for s in suites)
    skipped = sum(int(s.get("skipped", 0) or 0) for s in suites)
    failures = sum(int(s.get("failures", 0) or 0) for s in suites)
    errors = sum(int(s.get("errors", 0) or 0) for s in suites)

    print(f"collected={total} skipped={skipped} failures={failures} errors={errors}")

    if total == 0:
        print("FAIL: no tests were collected.", file=sys.stderr)
        return 1
    if skipped != 0:
        print(
            f"FAIL: {skipped} test(s) were skipped; CI must run the full suite.",
            file=sys.stderr,
        )
        return 1
    if failures or errors:
        print(f"FAIL: {failures} failure(s), {errors} error(s).", file=sys.stderr)
        return 1
    print("OK: full suite ran, 0 skipped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "junit.xml"))
