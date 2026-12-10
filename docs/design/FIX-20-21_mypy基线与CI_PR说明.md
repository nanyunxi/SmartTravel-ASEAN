# FIX-20 + FIX-21：mypy 基线收敛 与 CI 流水线

> 对应提示词：`docs/design/后端遗留修复提示词集_v1.0.md` → FIX-20（P1）、FIX-21（P1）
> 基线提交：`a744fd9`（承接 FIX-19）

---

# FIX-20 · mypy 基线采集与存量收敛

## 一、结论先说

1. **基线已采集**：`python -m mypy --ignore-missing-imports app` → **34 errors in 10 files**。
2. **已收敛到 0**：现在同一条命令输出 `Success: no issues found in 63 source files`。
3. **提示词里预设的"噪声来源"经实测不成立**，已在 README 更正——见第三节，这是本次最重要的发现。
4. **修复过程中发现 4 处会在运行时出问题的真实缺陷**，其中 OR-Tools 回调那处是**静默错误**（不崩溃、结果错）。

## 二、原始基线（未改任何代码时采集）

```
$ python -m mypy --ignore-missing-imports app
Found 34 errors in 10 files (checked 63 source files)
```

按错误码：

```
16  arg-type
12  attr-defined
 2  call-overload
 1  var-annotated
 1  valid-type
 1  union-attr
 1  index
```

按文件：

```
10  app/api/v1/admin.py
 8  app/agent/fsm.py
 5  app/solver/model.py
 2  app/services/itinerary.py
 2  app/services/chat.py
 2  app/facts/ledger.py
 2  app/llm/agent.py
 1  app/main.py
 1  app/api/v1/itinerary.py
 1  app/api/v1/facts.py
```

## 三、预期噪声 vs 实测：预期错了

提示词预期：

> SQLAlchemy 2.0 `Mapped[...]` 声明式模型与 `Session.query()` 旧式 API 混用
> 会产生大量 attr-defined / union-attr。

**实测不成立。** 证据：

- `app/models/__init__.py` 有 **178 处** `Mapped[...]`，全仓 **19 处** `.query(`；
- 但 **0 条** mypy 错误来自这个组合。

那 12 个 `attr-defined` 的真正来源是**手写坏掉的类型标注**：

```python
# 修复前（admin.py 12 处、facts.py 5 处，共 17 处）
def list_facts(..., _admin: object = Depends(get_admin)): ...
def submit_feedback(..., user: object = Depends(get_current_user)): ...

# 于是 admin.id / user.id 全部报 "object has no attribute 'id'"
```

改成 `User` 后，这 **12 条一次性消失**（34 → 25 是这一处改动的效果）。

`app/agent/fsm.py` 的 8 条同理：`self.locale` 没标注，被推断成 `Any | str | None`，
下游 7 处（`templates.render` / `locale_mod.compare` / `SlotsIn(locale=...)`）连锁报错。
显式标成 `Locale` 后 8 条全消（25 → 19）。

**真正属于第三方类型限制的只有 2 条**（pydantic-ai `Agent` 重载），已行级豁免。

## 四、修复的 20 条真实缺陷

其中 4 条会在运行时出问题：

### 4.1 OR-Tools 回调的 `b=None`（**静默错误，最严重**）

```python
# 修复前
def travel_cb(from_i, to_i):
    a, b = poi_at(from_i), poi_at(to_i)   # to_i 可以是终点节点 n-1 → b is None
    minutes, _mode, _est = travel_minutes(req, a, b)   # 内部直接读 b.id / b.lat
```

`travel_minutes(req, a, b: PoiInput)` 明确要求 `b` 非 None。实测探针：**一次求解发生 199 次
`b=None` 调用**。

更关键的是：**OR-Tools 会吞掉回调里抛出的异常**（实测确认，异常不会传播到 `solve()`），
所以这里若出错，表现不是崩溃而是**路径成本失真**——排出来的行程看起来正常，实际时间算错。

修复：两个回调都显式处理 `b is None` 返回 0（终点弧没有"下一站"，没有行程成本）。

### 4.2 `citation_payload` 的 `src.url` 未判空

```python
# 修复前
"published_at": src.fetched_at... if src else None,   # 有判空
"url": src.url or "",                                  # 没判空 ← 漏了
"source_title": src.title if src else "内部待核清单",   # 有判空
```

事实没有对应来源时 `src is None` → `AttributeError` → 500。同行其它字段都判了，只有 `url` 漏掉。

### 4.3 `_apply_choice_and_continue` 的 `int(value)` / `float(value)`

`choice.value` 来自客户端 JSON，可以是 `null`。`int(None)` → `TypeError` → 500。
已改为捕获后返回 `VALIDATION_ERROR` 业务事件。

### 4.4 CSV 导入的 `fetched_at`

`_parse_date(...)` 返回 `date | None`，直接喂给 `datetime.combine`。虽然第 72 行已校验必填，
但类型上仍是"必填项却可能为 None"。已显式兜底。

### 4.5 其余 16 条（类型标注/收窄类，不改变行为）

| 位置 | 修复 |
|---|---|
| `admin.py` / `facts.py` 共 17 处 | `: object = Depends(...)` → `: User = Depends(...)` |
| `fsm.py` `self.locale` | 显式标注 `Locale`，加 `_LOCALES` 白名单收窄 |
| `solver/model.py` `stats` | 显式标注 `dict[str, Any]`（3 条 attr-defined） |
| `itinerary.py` `_coords_of` | `SlotsIn.origin` 不是合法类型 → 改 `OriginIn` |
| `itinerary.py` `detail` | 加 `dict[str, Any]` 标注 |
| `api/v1/itinerary.py` | `change["type"]`（object）→ 字面量 `"lock"` |
| `services/chat.py` `new_conversation` | `locale: str` → `locale: Locale`；`api/v1/chat.py` 用 `cast` |
| `services/chat.py` 死表达式 | `(conv.slots or {})` 在 `is None` 分支恒为 `{}`，简化 |
| `facts/ledger.py` `load_facts` | `poi_id` 可空，跳过 None 键 |

## 五、配置：`server/mypy.ini`

```ini
[mypy]
files = app
disallow_untyped_defs = False   # 渐进式
check_untyped_defs = True       # 但有注解的函数体必须检查 ← 34 个错误全靠这条暴露
ignore_missing_imports = True
show_error_codes = True
```

- **只对 `app/` 生效**：排除 `alembic/versions` 与 `tests`；
- **没有使用任何 per-module ignore**。曾考虑给 `app.llm.agent` 加，最终改用行级
  `# type: ignore[arg-type]` / `[call-overload]`：per-module ignore 会关掉整个模块的检查、
  连将来真实的新错误也吞掉；行级只豁免已知的那一行。`mypy.ini` 里写明了这个决策。
- **配置文件必须纯 ASCII**：Windows 下 mypy 用平台默认编码（GBK）读取，
  中文注释直接导致 `UnicodeDecodeError`、配置完全无法加载（实测踩到过）。

## 六、验收对照

| 验收项 | 结果 |
|---|---|
| README 从"未采集"变为具体数字 + 采集命令 + 已知噪声 | ✅ 见 README「mypy 基线」 |
| 提供可复制粘贴命令，输出与记录一致 | ✅ `python -m mypy --ignore-missing-imports app` 与 `python -m mypy app` 输出一致 |
| 每条 per-module ignore 有原因注释 | ✅ 无 per-module ignore，已说明为何不用 |

---

# FIX-21 · CI 流水线

## 七、结论先说

1. 新增 `.github/workflows/backend.yml`，push 到 `main` + 所有 PR 触发。
2. **0 skipped 是硬断言**：解析 junit，非 0 直接失败。
3. 本地已逐条复现 CI 的每个检查步骤，并做了**两处反向验证**（见第九节）。

## 八、流水线内容

| 步骤 | 命令 | 说明 |
|---|---|---|
| 服务容器 | `postgres:16` + `redis:7` | PG 官方镜像**自带 contrib（含 pg_trgm）** |
| 等就绪 | `pg_isready` / `redis-cli ping` | 各 60 次 × 2s，超时失败 |
| 校验 pg_trgm | 查 `pg_available_extensions` | 不可用直接失败，避免索引被静默跳过 |
| 迁移 | `alembic upgrade head` | 用可执行文件，**不是** `python -m alembic` |
| 测试 | `pytest tests -q --junitxml=junit.xml` | — |
| **0 skipped 断言** | `python scripts/check_junit_skipped.py junit.xml` | 非 0 则 exit 1 |
| Lint | `ruff check app tests` | — |
| 类型检查 | `python -m mypy app` | 基线 0，新增即红 |

设计说明：

- **为什么必须断言 0 skipped**：本地无 PG 时"跳过 12 项"是刻意的降级行为，但 CI 里沿用，
  一次 PG 配置错误就会让 4 条真实断开集成用例静默不跑、CI 仍显示绿色——比没有 CI 更危险。
- **触发范围限定 `server/**`**：只改 `web/` 或 `docs/` 不触发后端 CI，省额度。
- 解析逻辑抽到 `server/scripts/check_junit_skipped.py`，本地可跑同一段断言，不是 CI 里的一段内联脚本。

## 九、反向验证（验收要求）

### 9.1 ruff 违规必须变红

```powershell
Add-Content app/core/net.py "`nimport os  # unused import"
$ ruff check app tests
Found 2 errors.
$ echo $LASTEXITCODE
1                                    # ← CI 该步骤会失败
```

还原后：`All checks passed!`

### 9.2 有跳过必须变红

```
$ # 指向不存在的 PG/Redis，制造 12 项跳过
$ python -m pytest tests -q --junitxml=junit.xml
352 passed, 12 skipped
$ python scripts/check_junit_skipped.py junit.xml
collected=364 skipped=12 failures=0 errors=0
FAIL: 12 test(s) were skipped; CI must run the full suite.
$ echo $LASTEXITCODE
1                                    # ← CI 会失败
```

### 9.3 `alembic` vs `python -m alembic`（实测确认提示词的说法）

```
$ python -m alembic --version
No module named alembic.__main__; 'alembic' is a package and cannot be directly executed
$ alembic --version
alembic 1.14.0
```

## 十、本地复现 CI 的完整结果

```powershell
cd server
$env:DATABASE_URL = (python scripts/dev_pg.py url)
$env:REDIS_URL    = "redis://localhost:6379/0"

python -m pytest tests -q --junitxml=junit.xml
python scripts/check_junit_skipped.py junit.xml
ruff check app tests
python -m mypy app
```

实测输出：

```
collected=364 skipped=0 failures=0 errors=0
OK: full suite ran, 0 skipped.
All checks passed!
Success: no issues found in 63 source files
```

## 十一、改动清单

| 文件 | 改动 |
|---|---|
| `server/mypy.ini` | **新增**，ASCII-only |
| `server/scripts/check_junit_skipped.py` | **新增**，0 skipped 断言（本地可复现） |
| `.github/workflows/backend.yml` | **新增** |
| `.gitignore` | 加 `server/junit.xml` |
| `server/README.md` | CI 徽章 + CI 章节 + mypy 基线重写 + 本地/CI 差异表 |
| `server/app/` 11 个文件 | mypy 修复（见第四节） |

## 十二、遗留与说明

1. **CI 尚未在 GitHub 上真实跑过**——本次是在本地逐条复现每个步骤。首次推送后需确认
   `postgres:16` service 的健康检查与 `pg_isready` 在 runner 上的实际行为。
   README 的徽章 URL 指向 `nanyunxi/SmartTravel-ASEAN`，若仓库改名需同步。
2. **`tests/` 不在 mypy 范围内**。测试代码大量使用 `monkeypatch` 与无类型 fixture，
   全量注解成本高、收益低。若将来要把 tests 纳入，建议单独开一个 `mypy-tests.ini`，
   只开 `check_untyped_defs`，不要和 app 的基线混在一起。
3. **mypy 基线是 0，这比"记录一个非零基线"更严格**。好处是任何新增错误立即被拦；
   代价是将来若某个依赖升级引入新的类型错误，CI 会红——届时按同样方式逐条修或行级豁免，
   不要退回到 per-module ignore。
4. FIX-22~25 未触碰。
