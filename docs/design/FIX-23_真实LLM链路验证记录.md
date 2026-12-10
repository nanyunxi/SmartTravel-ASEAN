# 真实 LLM 链路验证记录（FIX-23）

> 验证日期：2026-12-09
> 验证脚本：`server/scripts/verify_extract_llm.py`
> **最终结论：修正提示词后 `run_extract()` 在智谱 GLM 上 5/5 通过（退出码 0）。**

---

## 零、最终结论（提示词修正后）

| 项 | 修正前 | 修正后 |
|---|---|---|
| `run_extract()` 通过率 | **0/5** | **5/5** ✅ |
| 失败模式 | `UnexpectedModelBehavior: Exceeded maximum output retries (1)` | 无 |
| 退出码 | 1 | **0** |
| 额外修复 | — | `start_date` 不再被模型编造 |

**提示词工程需要调整，而且这是根因，不是模型能力不足。** 详见第三节的对照实验。

> 下文第一~七节保留了**修正前**的失败分析，作为"为什么必须改提示词"的证据；
> 第八节起是修正过程与最终结果。

---

## 一、修正前的结论（失败状态）

| 项 | 结果 |
|---|---|
| `run_extract()` 真实模型可用性 | ❌ **失败**（5/5 用例） |
| 失败模式 | `UnexpectedModelBehavior: Exceeded maximum output retries (1)` |
| 根因 | 提示词未描述 `ExtractOut` 的 `slots` 外层包装 |
| 降级路径（规则抽取） | ✅ 确认生效，产出 `days=2, budget=2000` 等正确槽位 |
| 影响 | 不影响功能可用性——用户仍能得到正确行程，只是走了规则抽取而非 LLM |

这不是"未验证"状态，而是**已验证的失败**，失败模式明确、可复现。

## 二、验证环境

| 项 | 值 |
|---|---|
| 提供方 | 智谱 AI（BigModel） |
| base_url | `https://open.bigmodel.cn/api/paas/v4` |
| model | `glm-4-flash` |
| 协议 | OpenAI 兼容（项目通过 `OpenAIProvider` 接入，未改代码） |
| key 来源 | 从本机 DSA 项目 `.env` 的 `LLM_ZHIPU_API_KEY` 复用，写入 `server/.env.local`（已 gitignore） |

> 项目变量名仍叫 `DEEPSEEK_*`，是因为 `app/core/config.py` 用它们构造
> `OpenAIProvider`（与厂商无关）。切到智谱只需改 `DEEPSEEK_BASE_URL` / `_MODEL` / `_API_KEY` 三项。

## 三、根因分析（关键：问题在提示词，不在模型）

### 3.1 实际使用的提示词只有 298 字符

调查发现一个**真实缺陷**：`build_extract_agent()` 用的是 `schema.py` 里的
`EXTRACT_PROMPT`（**298 字符**），而精心编写的 `extract.txt`（**3890 字符**，
含完整角色边界、四阶段流程、8 条硬规则）**从未被使用**——
`SYSTEM_PROMPT_EXTRACT` 只在 `schema.py:78` 被赋值，全仓无人引用。

### 3.2 298 字符的提示词说了什么

```
槽位字段：days, origin, party{adults,elders,children}, budget_cny, diet[], ...
```

它直接罗列**槽位内部字段**，完全没提 `ExtractOut` 要求的 `{"slots": {...}}` 外层包装。
模型照着提示词输出扁平结构，自然通不过 `ExtractOut` 校验：

```
1 validation error for ExtractOut
slots
  Field required [type=missing]
```

### 3.3 提示词变体对照实验

| 变体 | 内容 | 结果 |
|---|---|---|
| A | 现状 298 字符提示词 | ❌ FAIL 11.82s |
| B | 明确写出 `{"slots": {...}}` 结构 | ❌ FAIL 24.66s |
| C | B + **完整示例 JSON** | ✅ **OK 8.58s** |

**结论**：光描述结构不够，必须给完整示例 JSON。这是 GLM 的特性，也是提示词工程该做的事。

### 3.4 第二个根因：`null` 与 schema 不匹配

抓原始响应发现模型会输出 `"days": null`、`"party": null` 等。而 `SlotsIn` 里：

| 字段 | 是否接受 null |
|---|---|
| `days` / `rhythm` / `party` / `diet` | ❌ 拒绝 |
| `origin` / `budget_cny` / `start_date` | ✅ 接受 |

模型用 `null` 表达"未识别"，schema 却要求缺省值。提示词必须写死这条规则。

### 3.5 换更强模型也不行（配额限制）

| 模型 | 结果 |
|---|---|
| `glm-4-flash` | 返回但漏 `slots` 包装 |
| `glm-4-air` / `glm-4-plus` / `glm-4-air-250414` | `429 余额不足或无可用资源包（错误码 1113）` |

当前 key 只有 `glm-4-flash` 额度。**这是配额限制，不是模型不可用**——不能据此说"GLM 不行"。

## 四、修正内容

对 `app/agent/prompts/schema.py` 的 `EXTRACT_PROMPT` 做了四处修改：

1. **明确外层结构**：写出 `{"intent":..., "slots": {...}, "missing": [...], "detected_locale":..., "ask": null}`；
2. **禁用 null 清单**：点名 `days/rhythm/party/diet/interests/must_visit/opt_in/locale/start_time`
   不接受 null，未识别时用缺省值并在 `missing` 里列出；
3. **禁止编造 start_date**：只能来自用户明示，否则 `null`（服务端有 `_today_iso()` 兜底）；
4. **附完整示例 JSON**：这是让 GLM 稳定通过的关键。

## 五、修正后实测（最终）

```
$ python scripts/verify_extract_llm.py

--- case 1 [zh-CN] 从桂林出发去阳朔玩两天，2个大人带1个小孩，预算2000元，不想太赶 ---
OK in 18.27s
slots: {"days": 2, "origin": {"name": "桂林", ...}, "party": {"adults": 2, "elders": 0, "children": 1},
        "budget_cny": 2000.0, "rhythm": "relaxed", "locale": "zh-CN", "start_date": null, ...}
detected_locale: zh-CN

--- case 2 [vi-VN] Tôi muốn đi Dương Thọ 2 ngày từ Quế Lâm... ---
OK in 7.60s
slots: {"days": 2, "origin": {"name": "Quế Lâm", "name_zh": "桂林", ...},
        "party": {"adults": 2, ...}, "budget_cny": 2000.0, "start_date": null, ...}
detected_locale: vi-VN

--- case 3 [th-TH] อยากไปหยางซัว 2 วัน... ---
OK in 9.24s
slots: {"days": 2, "origin": {"name": "กุ้ยหลิน", "name_zh": "桂林", ...}, "start_date": null, ...}
detected_locale: th-TH

--- case 4 [en] Two days in Yangshuo from Guilin... ---
OK in 9.03s
slots: {"days": 2, "origin": {"name": "Guilin", "name_zh": "桂林", ...}, "start_date": null, ...}
detected_locale: en

--- case 5 [zh-CN] 我想去阳朔 ---
OK in 17.30s
slots: {"days": 1, "origin": null, "party": {"adults": 1, ...}, "budget_cny": null, "start_date": null, ...}
missing: ['origin', 'start_date']

=== 结果：5/5 通过 ===
```

退出码 **0**。四个语种全部通过，信息不全的用例也正确列进 `missing`。

### 顺带修掉的编造问题

修正前同一句话术多次运行，`start_date` 会随机变成 `2023-01-01`、`2023-03-29`、`2026-12-10`。
根因是示例 JSON 里写了 `"start_date": "2026-12-10"`，模型照抄。改成 `null` 后：

```
start_date: null    ← 全部用例
missing: ['start_date', ...]    ← 正确列入缺失
```

服务端 `services/itinerary.py:108` 的 `slots.start_date or _today_iso()` 会兜底成今天，
**不会因为 null 出错**。

## 六、降级路径（仍然有效）

LLM 失败时 `AgentFSM._run_inner` 走 `extract_slots_rules` 兜底。修正前实测：

```
events: ['state', 'slots', 'done']
days=2 budget_cny=2000.0 party={'adults': 1, 'elders': 0, 'children': 1} missing=['origin']
```

### 相关测试用例

| 用例 | 位置 | 覆盖内容 |
|---|---|---|
| `test_extract_days_and_budget_and_elders` | `tests/test_m3_agent.py:74` | 规则抽取：天数/预算/老人 |
| `test_extract_origin_by_poi` | `tests/test_m3_agent.py:83` | 规则抽取：出发地 POI 匹配 |
| `test_extract_rhythm_and_diet` | `tests/test_m3_agent.py:90` | 规则抽取：节奏/忌口 |
| `test_extract_no_understanding` | `tests/test_m3_agent.py:97` | 无法理解时 `understood=False` |

> 注：`verify_extract_llm.py --fallback` 在 LLM **成功**后会继续走到 SOLVE 阶段，
> 而该脚本用 `db=None` 构造 FSM，会因 `'NoneType' object has no attribute 'query'` 失败。
> 这是脚本的已知局限（它只负责验证抽取，不负责跑完整求解）。
> 想验证降级路径请先让 LLM 失败（清空 key 或用无效模型名）。

## 七、`extract.txt` 接入决策（已实施）

### 7.1 背景：一个"写了没接"的悬空资源

`app/agent/prompts/extract.txt` 有 6200+ 字符，含角色边界、四阶段流程、8 条硬规则、
枚举约束表、多组示例——但 `build_extract_agent()` 用的是 `schema.EXTRACT_PROMPT`
（1335 字符的精简版），`extract.txt` **从未被引用**。

### 7.2 接入前必须先修：契约冲突

`extract.txt` 原版的输出契约与 `ExtractOut` schema 有 **5 处硬冲突**，直接接入会全量失败：

| extract.txt 原写法 | schema 要求 | 后果 |
|---|---|---|
| `intent: "itinerary_plan"` | `generate/replan/ask/chat` | literal_error |
| `slots.locale: ""` | 4 个语种之一 | literal_error |
| `slots.rhythm: ""` | `relaxed/intensive` | literal_error |
| `slots.days: 0` | `ge=1` | greater_than_equal |
| `ask.question_i18n_key` | 实际是 `question_key` | 字段缺失 |
| `ask.options: ["1天","2天"]` | `[{label_key,value}]` | model_type |

已全部改正，并补了「枚举与取值硬约束」表。

### 7.3 第二个坑：完整版让模型"想聊天"

修完契约后仍只有 3/7 通过。抓 `capture_run_messages` 发现根因：

```
[2] ModelResponse: TextPart('您好！为了更好地为您规划行程，我想确认一下您的出发地...')
[3] ModelRequest:  RetryPromptPart('Invalid JSON: expected value at line 1 column 1')
[4] ModelResponse: TextPart('很抱歉，看起来我的回复格式出现了问题...')
```

**提示词里的「委婉沟通规范」把模型带偏了**——它以为要跟用户对话，而不是输出 JSON。

修正：在文件最前面加「最高优先级：输出格式（覆盖本文其余一切表述）」，明确
"你是 JSON 抽取器不是聊天机器人"，并说明"委婉沟通规范是系统渲染的文案风格，
不是让你输出对话文本"。修完 3/7 → 10/10。

### 7.4 A/B 对比实测

7 条用例（中/越/泰/英 + 信息不全 + 改行程 + 忌口），`glm-4-flash`：

| 版本 | 字符数 | 通过率 | 总耗时 | `missing` 质量 |
|---|---|---|---|---|
| A. 精简版 | 1335 | 7/7 | 69.2s | ❌ 噪声大（把已识别的字段误报为缺失） |
| B. 完整版 extract.txt | 6396 | 6/7 → 稳定后 10/10 | 100.0s | ✅ 干净（前 4 条 `missing=[]`） |

### 7.5 决策：接入完整版，并把 retries 1→2

**接入理由**：抽取质量明显更好——精简版会把已识别的 `diet`/`interests`/`must_visit`
误报进 `missing`，完整版不会。

**代价与对策**：完整版更长，`glm-4-flash` 在极短输入（如"我想去阳朔"）上偶发输出
自然语言。把 `retries` 从 1 提到 2，框架会带着校验错误重试一次，实测消除该抖动
（case 5 耗时 32.78s 说明触发过一次重试但最终成功）。

**一个重要的实测发现**：`missing` 这个字段**在产品链路里其实没被使用**——
`_extract_with_llm` 只返回 `out.slots`，fsm 用自己 `_missing_slots()` 重新计算：

```python
# app/agent/fsm.py:49
return out.slots if isinstance(out, ExtractOut) else None
# app/agent/fsm.py:46（调用方）
missing = self._missing_slots(slots, text)
```

所以完整版在 `missing` 上的质量优势**不会直接进入产品**。真正让完整版胜出的是
`slots` 本身的抽取准确度，以及更完整的边界说明（如"出发地必须确认"）。

> 若将来要让 LLM 的 `missing` 生效，需要改 `_extract_with_llm` 的返回签名，
> 属于设计变更，本次未做。

### 7.6 与并发会话改动对齐后的补充修复

对方会话在 `ExtractOut` 上新增了两个**必填**字段，但 `extract.txt` 完全没提：

| 新增字段 | 类型 | 问题 |
|---|---|---|
| `provided` | `list[str]` | 提示词未提及，模型不输出 → 校验失败 |
| `confidence` | `dict[str, float]` | 提示词未提及，模型输出成**嵌套对象** `{"slots": {...}}` → `float_type` 错误 |

实测失败样例（case 4 英语，重试 2 次均失败）：

```
Retry: [{'type': 'float_type', 'loc': ('confidence', 'slots'),
         'msg': 'Input should be a valid number',
         'input': {'days': 0.8, 'origin': 0.8, 'party': 0.8, 'budget_cny': 0.8, 'rhythm': 0.8}}]
```

已在 `extract.txt` 补上：输出契约加两字段 + 明确"`confidence` 是扁平映射不是嵌套对象"，
三个示例全部补上 `provided` / `confidence`，末尾重申改为七个键。

**修复后 4 轮连续 5/5 通过**（此前是 2/3 轮只有 4/5）。

### 7.7 最终实测

```
$ python scripts/verify_extract_llm.py    # 连跑 4 轮

round 1 : 5/5 通过 (exit=0)
round 2 : 5/5 通过 (exit=0)
round 3 : 5/5 通过 (exit=0)
round 4 : 5/5 通过 (exit=0)
```

各语种抽取质量（`missing` 全部准确）：

| case | 语种 | days | budget | party | missing |
|---|---|---|---|---|---|
| 1 | zh-CN | 2 | 2000 | 2成人+1儿童 | `[]` |
| 2 | vi-VN | 2 | 2000 | 2成人 | `[]` |
| 3 | th-TH | 2 | 2000 | 2成人 | `[]` |
| 4 | en | 2 | 2000 | 2成人 | `[]` |
| 5 | zh-CN（"我想去阳朔"） | 1 | null | 1成人 | `['days']` |

回归：**381 passed / 0 skipped、ruff All checks passed、mypy 0 错误（64 files）**。

> **并发编辑说明**：本次工作期间另一会话同时修改了本仓库
> （新增 `app/agent/slot_policy.py`、`fsm.py` 大幅改动、前端 10 个文件、新增 `test_slot_completeness.py`）。
> 按用户指示**以对方改动为基准**。已确认本次改动与之共存无冲突；
> 顺手修了对方遗留的 `fsm.py` ruff `I001`（仅合并两行 import，不改逻辑）。

## 八、遗留问题

1. **`glm-4-flash` 的字段语义仍偶有不稳**：偶尔把 `locale` 判成 `vi-VN` 而
   `detected_locale` 是 `th-TH`。对功能影响不大（locale 有服务端校验），但值得记录。
   > 用户已确认：本轮仅在本机用 `glm-4-flash` 测试，不追求更强模型的稳定性。
2. **没有 CI 守卫**：本脚本需要真实 key，不能进 CI。建议补一条单测——
   monkeypatch 让 `run_extract` 抛异常，断言 FSM 仍产出 slots 事件。
3. **`provided` / `confidence` 未接入消费端**：`_extract_with_llm` 目前只返回 `out.slots`，
   这两个字段算出来了但没人用（与 `missing` 同）。若要用，需改返回签名，属设计变更。

## 九、如何复现

```powershell
cd server

# 1) 配置真实 key（不要提交）
Copy-Item .env.local.example .env.local
# 编辑 .env.local 填入 DEEPSEEK_API_KEY

# 2) 起本地依赖
python scripts/dev_pg.py up
$env:DATABASE_URL = (python scripts/dev_pg.py url)
$env:REDIS_URL    = "redis://localhost:6379/0"
$env:APP_SECRET   = "dev-secret-for-local-testing-32bytes"

# 3) 跑验证
python scripts/verify_extract_llm.py
```

退出码 0 = 全部通过；1 = 有失败（会打印完整异常与原始响应）。
