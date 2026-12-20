"""更精确的 JSONB 原地修改扫描：直接找「取字段 → 原地改 → 赋回同一引用」。"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server")
APP = ROOT / "app"

JSON_COLS = {
    "payload", "slots", "output_json", "metrics", "user_value",
    "answer_value", "translations", "errors", "facts_snapshot",
    "plan_json", "request_json", "solver_stats", "validator_report",
    "stops", "content_json", "open_windows", "ticket", "raw_json",
}

MUT_METHODS = {"append", "extend", "insert", "pop", "remove", "clear",
               "update", "setdefault", "sort", "reverse"}


def _is_copy(node: ast.AST) -> bool:
    """`dict(x)` / `list(x)` / `{**x}` / `x.copy()` / `copy.deepcopy(x)` → 已复制。"""
    if isinstance(node, ast.Call):
        f = node.func
        if isinstance(f, ast.Name) and f.id in ("dict", "list", "tuple", "set"):
            return True
        if isinstance(f, ast.Attribute) and f.attr in ("copy", "deepcopy"):
            return True
    if isinstance(node, ast.Dict) and any(k is None for k in node.keys):
        return True  # {**x}
    return False


def scan() -> list[tuple[str, int, str, str]]:
    """返回 (文件, 行号, 代码, 原因)。"""
    hits: list[tuple[str, int, str, str]] = []
    for py in APP.rglob("*.py"):
        src = py.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        lines = src.splitlines()

        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            # 收集赋值：变量名 -> (是否副本, 来源字段名)
            #
            # **必须按行号排序后处理**：同一变量常被二次赋值覆盖
            # （先 `raw = getattr(...)`，下一行 `raw = dict(raw)`）。
            # 只按 AST 遍历顺序会漏掉"后来被复制"这个事实，产生大量误报。
            assigns: list[tuple[int, str, bool, str]] = []
            info_attr: dict[str, str] = {}
            for node in ast.walk(fn):
                if not isinstance(node, ast.Assign):
                    continue
                src_attr = None
                if isinstance(node.value, ast.Attribute) and node.value.attr in JSON_COLS:
                    src_attr = node.value.attr
                elif (isinstance(node.value, ast.Call)
                      and isinstance(node.value.func, ast.Name)
                      and node.value.func.id == "getattr"
                      and len(node.value.args) >= 2
                      and isinstance(node.value.args[1], ast.Constant)
                      and node.value.args[1].value in JSON_COLS):
                    src_attr = node.value.args[1].value
                # `x = dict(y)` / `x = y.copy()` 也算"变成副本"
                if src_attr is None and isinstance(node.value, ast.Call) and node.value.args:
                    inner = node.value.args[0]
                    if _is_copy(node.value) and isinstance(inner, ast.Name):
                        for t in node.targets:
                            if isinstance(t, ast.Name):
                                assigns.append((node.lineno, t.id, True,
                                                info_attr.get(t.id, "?")))
                        continue
                if src_attr is None:
                    continue
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        assigns.append((node.lineno, t.id, _is_copy(node.value), src_attr))

            # 同一变量取**最后一次**赋值前的状态（按行号）
            info: dict[str, tuple[bool, str]] = {}
            for _line, var, copied, attr in sorted(assigns, key=lambda x: x[0]):
                info[var] = (copied, attr)
                info_attr[var] = attr

            if not info:
                continue

            # 找原地修改：只有**该行之前**变量仍是未复制状态才算风险
            for node in ast.walk(fn):
                mutated: set[str] = set()
                if isinstance(node, ast.Assign):
                    for t in node.targets:
                        if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                                and t.value.id in info):
                            mutated.add(t.value.id)
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id in info
                        and node.func.attr in MUT_METHODS):
                    mutated.add(node.func.value.id)
                for var in mutated:
                    # 该行之前最近一次赋值决定状态
                    prior = [(ln, cp, at) for ln, v, cp, at in assigns
                             if v == var and ln < node.lineno]
                    if not prior:
                        continue
                    _ln, copied, attr = max(prior, key=lambda x: x[0])
                    if copied:
                        continue
                    code = lines[node.lineno - 1].strip()
                    hits.append((str(py.relative_to(ROOT)), node.lineno, code,
                                 f"`{var}` 来自 JSONB 字段 `{attr}` 未复制就原地修改"))
    return hits


def main() -> None:
    hits = scan()
    print("=" * 76)
    print("JSONB 原地修改风险（未复制直接改）")
    print("=" * 76)
    if not hits:
        print("  未发现 ✅")
    for path, line, code, why in hits:
        print(f"  {path}:{line}")
        print(f"      {code[:96]}")
        print(f"      → {why}")
    print(f"\n合计 {len(hits)} 处")


if __name__ == "__main__":
    main()
