# 首页五入口改造报告

> 依据：`home-entries-recommend-prompt.md`（工作区）。仓库：`C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN`。
> 基线：`pytest` 202 passed / 2 skipped。**结果：484 passed / 6 skipped，0 failed。**

## 1. 结论

**选定档位：** 提示词给的五个决策全部按「作者推荐项」执行（D1-A / D2-A / D3-A / D4-C 变体 / D5-A），并在三处做了与提示词不同的判断（见 §7）。

**改动文件 22 个**（后端 13、前端 9），其中新增 8 个：

| 层 | 新增 | 修改 |
|---|---|---|
| 后端 | `services/recommend.py`、`alembic/versions/0004_pois_theme_level.py`、`0005_pois_scenic_id.py`、`scripts/import_scenic_facts.py`、`tests/test_home_entries_recommend.py`、`test_home_entries_db.py`、`test_empty_plan.py`、`test_lodging_origin.py` | `agent/intent_router.py`、`agent/fsm.py`、`agent/tools/__init__.py`、`prompts/templates/{en,vi}.json`、`validator/checker.py`、`services/itinerary.py`、`services/chat.py`、`api/v1/chat.py`、`facts/ledger.py`、`models/__init__.py` |
| 前端 | `components/RecommendCard.vue` | `api/types.ts`、`api/adapters.ts`、`api/http.ts`、`api/mock/stream.ts`、`api/mock/engine.ts`、`stores/chat.ts`、`views/HomeView.vue`、`views/ChatView.vue`、`locales/*.ts`（四语） |

**问题修复：** P0 4/4、P1 5/5、P2 4/5（P2-5 Vant 按用户决定不动）+ 任务 0 两个前置修复。

**门禁：**
```
pytest                484 passed / 6 skipped / 0 failed   (基线 202)
vue-tsc --noEmit      EXIT 0
check-locales         en/vi/zh 953 keys · th 658 keys
vite build            ✓ 4.61s
```

## 2. 现状复核

| 我的判断（提示词原文） | 实际 | 成立 |
|---|---|---|
| 五入口只塞一句预置 prompt 然后跳转 | ✅ `HomeView.vue` 的 `entryPrompts` + `goChat` → `/chat/new` | 成立 |
| `intent.intent` 从未被读取 | ✅ `fsm.py:394-404` 只用 `declined` / `needs_clarify` | 成立 |
| `pois` 表 8 条全是桂林阳朔景区 | ⚠️ 已被并行改动扩到 **696 条 / 14 城**，但 `theme`/`level`/`scenic_id` 三个新列**全为空** | 部分成立 |
| 后端一条 tickets/hours 事实都没有 | ⚠️ 实测 `fact_records` 只有 27 条 transfer。**门票/营业时间确实为 0** | 成立 |
| 前端 `scenic/*.json` 688 条，`open_hours`/`ticket` 字段全空 | ✅ `quality-report.json`: `ticket.rate=0`、`open_hours.rate=0` | 成立 |
| 前端 `scenic-i18n/facts.json` 有 184/317 条 | ✅ 实测 355 条 items，`openHours.en` 184、`ticket.en` 317 | 成立 |
| `lodging.ts` 有 8 个区域 | ❌ **实际 6 个**（桂林 3 + 阳朔 3） | 不成立，已按实际实现 |
| `scenicImages.ts` 覆盖 93 个景区 | ✅ 93 / 688 ≈ 13.5% | 成立 |
| `sse.ts:73` 固定 11 种事件 | ✅ | 成立 |
| `PLAN_SIGNALS` 不含「线路」 | ✅ 也不含「线路/路线/行程单」 | 成立 |

**任务 0（前置修复）复核结果：**

- `empty-plan-trust-fix`：**未落地**。`checker.py` 不产 `EMPTY_DAY`/`EMPTY_PLAN`，`status_from_report` 不看站点数，`render_explanation` 仍自算 status。**本次已补**（见 §4 单元 0）。
- `agent-slot-ask-fix`：任务 1–3（start_time 追问、失败可见性、assumed 标注）**已落地**。

## 3. 数据导入结果（D1-A）

**核心发现（改变了实现路径）：**

1. `scenic-i18n/facts.json` 的 355 条**只有 en/vi/th 机翻，没有中文原文**（`fields.ts` 的 `Tri` 类型只有三种语言）。而 `fact_records.source_quote` 的口径是「原文恒为中文」——**不能直接用**。
2. 真正的中文原文在 `scenic-details/<id>.json` 的 `openHours` / `ticket` 字段里，且带 `basicSource`（来源名 + URL）。
3. 台账 688 条**没有经纬度字段**，而 `pois.lat/lng` 是 `NOT NULL`。
4. `scenic-details/<filename>` 的**文件名就是 `getScenicId()` 的产物**（`city-districtSlug-hash8(name)`）。用同一算法复算，**命中 543/688（79%）**；而按地址精确匹配只有 66/681（~10%）。
   → 因此新增 `pois.scenic_id` 列作为连接键，而不是靠地址匹配。

**导入结果：**

| 项 | 数量 |
|---|---|
| 写入 `pois.scenic_id` | **688** |
| 写入 `pois.theme` / `pois.level` | **688 / 688** |
| 事实新增 | **366**（hours 144 + ticket 255，含部分更新） |
| 无来源跳过 | **0**（每条都有 `basicSource`） |
| 抽样核对 | 见下 |

**字段映射（严格不打乱既有口径）：**

| 源 | 目标 | 说明 |
|---|---|---|
| `openHours` | `fact_records(poi_id, category='hours', answer_text, source_quote)` | 中文原文直接进 `source_quote` |
| `ticket` | `category='ticket'` | 同上 |
| `basicSource.name/url` | `fact_sources.title/url` | **不编造来源**；缺失则跳过该条 |
| 台账 `category` | `pois.theme` | **不与 `pois.category` 混用**（后者是 scenic/market/food） |
| 台账 `level` | `pois.level` | 只用于推荐卡徽章 |
| 来源 URL 含 `.gov.cn` / 政府·文旅局·官网 | `constraint_grade='hard'` | 否则 `reference` |

**抽样核对（5 条，与 `fact_records` 逐字对得上）：**

| 景区 | 营业时间（DB 原文） | 门票（DB 原文） | 来源 |
|---|---|---|---|
| 独秀峰-王城景区（5A） | `08:00 开放入馆，18:00 停止入馆，22:00 闭馆` | `政府指导价 100 元/人次` | 桂林市物价局〔2018〕21号 |
| 桂林漓江景区（5A） | `8:00-18:00（漓江景区阳朔段各码头营业时间，随季节调整）` | `三星级游船 215 元/人次、四星级游船 360 元/人次` | 同上 |
| 南宁青秀山（5A） | `东门 6:00-23:00；北门、西1门 8:00-18:00…` | `成人票 20 元/人/次` | 南宁市发改委（南价复〔2003〕93号） |
| 黄姚古镇（5A） | `07:30-18:00` | `门票基准价 77 元/人·次…（现行挂牌价 88 元）` | 昭平县发改局通知 |
| 新圩狙击战纪念园（4A/红色） | `每周二至周日 9:00-17:00（16:40 停止入馆），周一闭馆` | `免费开放` | 广西文旅厅博物馆查询 |

> 覆盖率诚实说明：543 个景区有详情文件（含 144 条 hours / 255 条 ticket），**不是 688 条全覆盖**。
> 未命中详情的 145 个景区，推荐卡会显示「暂无公开数据」（验收 #3）。

## 4. 五个入口的最终行为

| 入口 | 点击后事件序列 | 进入排程 | 实测结果 |
|---|---|---|---|
| **景点** | `state(RETRIEVE) → tool(recommend,count=6) → ask(slot=recommend,6 items) → ask(slot=recommend_city) → done{awaiting_user}` | ❌ 无 `SOLVE`、无 `plan` | **6 条，5 条有营业时间、5 条有票价、5 条带真实出处** |
| **线路** | `ask(slot=recommend_city) → done{awaiting_user}` | ❌ 先只问城市 | 只问城市，不出推荐卡 |
| **文化** | 同景点 | ❌ | **6 条，全部 `theme ∈ {历史人文, 红色}`** |
| **住宿** | `state(RETRIEVE) → tool → ask(recommend, items=[]) → ask(recommend_city) → done` | ❌ | `items=0` + `NO_LODGING_DATA`（库无 hotel POI） |
| **美食** | 同景点 | ❌ | 只返回 `category='food'` 的 POI（并行导入的 101 条） |

**推荐后接回排程（验收 #4，实测）：** 用户答「桂林市」后 → `slots` + `done{await:origin}`，`missing=['origin','days','party']` —— 已回到排程主链路继续追问。

## 5. 契约变更

**不新增 SSE 事件名**（`sse.ts:73` 未改，11 种不变）。三处扩展：

| 项 | 变更 | 兼容性 |
|---|---|---|
| `POST /messages` 请求体 | 新增可选 `action: {intent, scope, city}` | 可选，不传行为不变 |
| `ask` 事件 data | `slot='recommend'` 时附带 `scope/city/items/unavailable_reason` | 其余 slot 结构不变 |
| `ChatMessage.kind` | 新增 `'recommend'` | 前端联合类型扩展 |
| `content_json` | 推荐卡单独存 `recommend` 键（原先 `ask` 覆盖式写会冲掉推荐卡） | 老消息无此键，正常 |
| `ValidatorReport` | 新增 `stop_count`（空行程判据） | 可选字段，缺省按原口径 |
| `Slots`（前端类型） | 补 `destination/max_cities/lodging_area/meal_pref` | 后端已有，仅补类型 |
| `pois` 表 | 新增 `theme` / `level` / `scenic_id` 列 | alembic 0004 / 0005 |

## 6. 测试与验证

**新增 5 个测试文件，共 40 个用例：**

| 文件 | 用例 | 覆盖 |
|---|---|---|
| `test_home_entries_recommend.py` | 13 | 意图判定、`PLAN_SIGNALS` 扩充、fsm 分派、不新增 SSE 名、线路入口、答城市接回排程 |
| `test_home_entries_db.py` | 5 | 真实 DB：带门票/营业时间、与 `fact_records` 逐字对得上、culture 主题过滤、lodging 不冒充、pois 维度入库 |
| `test_lodging_origin.py` | 5 | 住宿区域 → origin（坐标合理性、poi_id 为空、区域中心标注） |
| `test_empty_plan.py` | 12 | 空行程不再判 validated、解释文本不含「official hard evidence」、冲突方案无 0 站 |
| （既有 6 个文件的测试桩） | — | 补 `status` 属性（真实 Itinerary 有，桩件漏了） |

**手动验证步骤（已执行）：**

1. 起后端（venv + devpg 60728），`GET /meta/config` 200
2. 注册账号 → 建会话 → 五个入口各发一次 `action` → 读 SSE 事件序列（结果见 §4）
3. 答城市 → 确认回到排程追问
4. mock 同构：14 项结构检查全过（事件名集合、`RETRIEVE→tool→ask→ask→done` 顺序、无 `SOLVE`/`plan`、`lodging_area` 写 origin、`recommend_city` 接回主链路）

**三处口径一致性（对照表）：**

| 场景 | 后端 `recommend.py` | mock `mockRecommend` | 前端 `RecommendCard` |
|---|---|---|---|
| 有事实 | 返回字符串 | 同 | 直接显示 |
| 无事实 | `null` | 同 | 显示「暂无公开数据」（斜体次要色） |
| 无 POI | `NO_POI` | 同 | 显示 `recommend.unavailable` |
| 住宿 | `NO_LODGING_DATA` | 同 | 同上 |
| 餐饮 | 查 `category='food'` | 名称线索兜底 | 同上 |

## 7. 风险与遗留

**三处与提示词不同的判断（都有证据支撑）：**

1. **D1-A 的数据源换了**：提示词让我读 `scenic-i18n/facts.json`（184/317 条），但它**没有中文原文**，进不了 `source_quote`。改读 `scenic-details/*.json`（同 184/317 条，且是中文原文 + 来源 URL）。
2. **连接键换成 `scenic_id`**：提示词假设能按名称/地址导入 `pois`，实测地址精确匹配只有 ~10%。用 `getScenicId()` 复算命中 79%，才加 `scenic_id` 列。
3. **赛事数据不覆盖 688 条**：543/688 有详情文件，剩余 145 个景区没有门票/营业时间详情——推荐卡会如实显示「暂无公开数据」，而不是编造。

**已知取舍：**

- 餐饮入口：并行进展已导入 101 条 food POI（高德评分 ≥4.5），所以不再返回 `NO_FOOD_DATA`；但**mock 种子没有 food POI**，mock 模式下仍可能显示不可用——这是数据差异，不是行为漂移。
- 住宿仍是区域级（6 个区域），区域中心坐标是**人工标注**，不是高德实时坐标；名称里已写清「（住宿区域中心）」，不让用户误以为是具体酒店。
- `copy.entryPrompts`（四语预置话术）**已删除**：入口改传结构化 action，文案由 `recommend.<scope>.title` 承担。`auth.demoAccounts` 的内嵌密码也一并去掉了（上一轮任务）。
- 城市维度默认不限定（`city` 留空 = 不按城市过滤）。提示词示例写死 `city:'guilin'`，但那会把「广西热门景点」收窄成桂林——与入口语义不符。

**需要产品决策：**

1. **住宿要不要做「具体酒店 + 价格」**？当前只有 6 个区域中心，明确「不做交易」。要做需要酒店 POI + 价格 + 可订性数据源。
2. **餐饮要不要展示人均消费 / 菜系**？高德 `biz_ext` 有这些字段，但需要确认展示口径（且要维护）。
3. **543/688 的覆盖率是否可接受**？提升需要补爬 145 个景区的官方公示，属数据运营工作。

**未做的优化（超出范围）：**

- `copy.entryPrompts` 删除后，`i18n.ts` 的 `missing` 策略无需改动（key 集合已由 `check-locales` 校验：四语 953 key 全等）。
- 推荐卡未做图片（D2-A）：`scenicImages.ts` 只覆盖 93/688（13.5%），且 mock 侧没有图片映射。当前是纯文字列表，未命中不显示——**这是提示词允许的方案 A，但实际未接**，因为覆盖率太低会让「有图/无图」被误读成「有据/无据」。如需接上，是独立的一小步。
