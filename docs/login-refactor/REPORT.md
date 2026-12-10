# 登录页重构报告

> 阶段 0 审计 + 阶段 1 方案见 [login-refactor-audit-plan.md](login-refactor-audit-plan.md)（问题核对表、偏差归类、组件树、文件清单）。
> 本文件是阶段 2–4 的交付记录。仓库：`C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN`。

## 1. 结论

- **档位**：C 档（全量收口）。改动 **18 个文件**（新增 5、修改 13），仓库 `server/` 未动。
- **问题修复**：P0 **4/4**、P1 **5/5**、P2 **4/5**（P2-5 Vant 按你的决定不动）+ 清单外 **10 项**。
- **门禁**：`vue-tsc --noEmit` 通过、`check-locales` 通过（en/vi/zh 各 899 key，th-TH 566）、`vite build` 通过、验证脚本双模式 `errors: []`。
- **遗留**：3 项（见 §7），其中 mock 种子进生产主包是安全项，需单独立项。

## 2. 问题核对表

完整版（含偏差归类与证据）在 [login-refactor-audit-plan.md](login-refactor-audit-plan.md) §0.2–0.4。摘要：

| 编号 | 成立 | 归类 | 修法 |
|---|---|---|---|
| P0-1 iOS 缩放 | ✅ | one-off | `base.css` 新增共享 `.field--lg { font-size: 16px }`，三页统一使用 |
| P0-2 错误双通道 | ✅ | conceptual + local | 删除 `errToast`，只留内联 `role="alert"` + i18n key |
| P0-3 demo 无条件渲染 | ✅ | conceptual | demo 数据移入 `api/mock/demoAccounts.ts`，`v-if="!USE_HTTP"` |
| P0-4 next 未校验 / `/register` 守卫 | ⚠️ 部分 | local + conceptual | 新增 `utils/safeNext.ts`；守卫纳入 `/register`。**实测原代码不会跳外站**（catch-all 兜住），但 `resolve('//evil.com').href` 仍是 `//evil.com`，属隐患而非现网漏洞 |
| P1-1 三页漂移 | ✅ | conceptual | `AuthLayout.vue` + `useAuthForm.ts`，三页改薄视图 |
| P1-2 无 form / label 未关联 | ✅ | local | 壳内 `<form @submit.prevent>` + `label[for]` + `id` |
| P1-3 提交态与图标 | ✅ | local | 空表单可提交；`aria-busy` + spinner + 输入框 `readonly`；图标改 `lock` / `plus` |
| P1-4 基础可用性 | ✅ | local | 密码显隐、CapsLock、`autocomplete="username"`、`inputmode/autocapitalize/spellcheck/enterkeyhint/maxlength` |
| P1-5 无障碍缺环 | ✅ | local | `<main>`、`role="alert"`、`aria-invalid/describedby`、输入即清错、印章 `aria-hidden` |
| P2-1 token 漂移 | ✅ | missing token | `KarstScene` 6 处旧色改 scoped class + token var；`theme-color` → `#1467e6` |
| P2-2 安全区 | ✅ | local | 壳统一 `calc(24px + env(safe-area-inset-bottom))` |
| P2-3 密度与主次 | ✅ | conceptual | hero 收到紧凑度量；demo 降级为无阴影列表，登录卡是唯一 `.card` |
| P2-4 组件无障碍 | ✅（描述修正） | local | `LangSwitch` 加 roving tabindex + 方向键；登录页用的是默认形态而非 `lang--chips` |
| P2-5 Vant 全量引入 | ✅ | — | **不动**（你的决定） |

**清单外发现并修掉的**（详见审计文档 §0.3）：E1 登录失败误用「会话过期」文案 → 新增 `auth.invalidCredentials`；E2 注册已占用邮箱返回 `VALIDATION_ERROR` → 新增 `auth.registerValidation`；E4 语言包内嵌明文密码 → 移除；E5 Welcome 显隐按钮 36px < 44px → 壳内 44px；E6 RegisterView 缺 `markWelcomeSeen()` → composable 统一；E12 印章 `aria-hidden` 只加在 auth 壳（`.seal` 还被 MeView 当头像用）；E13 其它 `.field` 使用者未改（超范围，留 `.field--lg` 供一行接入）。

## 3. 目标结构

```
AuthLayout.vue（壳，唯一持有 auth 表单 UI）
├─ AseanBand
├─ header.auth-hero  → seal[aria-hidden] + h1 + p + KarstScene
└─ main.auth-body    → LangSwitch + section.auth-card > form.auth-form + slot#extra + footer.auth-foot
    ├─ input#auth-email / #auth-password（+ .auth-pwtoggle）/ #auth-name
    ├─ p.auth-error[role=alert]（唯一错误通道）
    └─ button[type=submit][aria-busy]

useAuthForm.ts：email/password/displayName、busy、errorKey（存 i18n key）、fieldErrors、showPassword、capsOn、submit
safeNext.ts：站内路径白名单（视图与路由守卫共用，避免 router→composable→stores/ui→router 循环依赖）
LoginView / RegisterView / WelcomeView：只传文案 key + mode + 插槽内容
```

## 4. 分阶段改动

**单元 1（P0 + 视觉 token）**
- 新增 `utils/safeNext.ts`：只接受单斜杠开头、排除 `//`/`/\`/控制字符，归一化尾斜杠与大小写后排除 `/login|/register|/welcome` 自指。
- `router/index.ts`：`AUTH_PATHS` 纳入 `/register`；已登录访问三页统一 `safeNext(to.query.next)`。
- `index.html`：`theme-color` `#0a2e2a` → `#1467e6`（注明取自 `tokens.css --jade-600`）。
- `KarstScene.vue`：6 个旧十六进制（`#f8faf9`/`#9bd3d8`/`#2fa4b0`/`#00e0ff`/`#cde7ea`/`#0b2530`）改为 scoped class + `--paper`/`--jade-300..600`/`--ink-900`/`--gold-bright`；顺带删掉未使用的 `uid`/模块级 `seq`。**影响面**：`ShareView` 也用该组件，一起变主蓝（期望内）。

**单元 2（结构重构）**
- 新增 `composables/useAuthForm.ts`、`components/auth/AuthLayout.vue`；三页改薄视图（template 28 / 12 / 22 行）。
- `base.css`：`.field` 补 `caret-color`；新增 `.field--lg`。
- 错误码映射：`RATE_LIMITED`/`NETWORK_UNAVAILABLE`/`BACKEND_UNAVAILABLE`/`STREAM_INTERRUPTED`/`INTERNAL` 沿用 `errors.*`；登录 `AUTH_INVALID`/`VALIDATION_ERROR` → `auth.invalidCredentials`；注册 `EMAIL_TAKEN` → `errors.EMAIL_TAKEN`、`VALIDATION_ERROR` → `auth.registerValidation`。

**单元 3（无障碍 + 语言包 + 验证）**
- `LangSwitch.vue`：roving tabindex + 方向键/Home/End（不改对外 props）。
- 四语语言包各 +9 key，`auth.demoAccounts` 去掉内嵌密码，删除已下沉的 `welcome.showPassword/hidePassword`。
- 新增 `api/mock/demoAccounts.ts`、`scripts/verify-login-refactor.mjs`。
- `AssistantFab.vue`：鉴权页不渲染悬浮球（截图发现它压住主 CTA 与 demo 列表）。

## 5. 验证结果

```
vue-tsc --noEmit            → EXIT 0
check-locales.mjs           → OK — en 899 · vi-VN 899 · zh-CN 899 · th-TH 566
vite build                  → ✓ built in 4.14s
verify-login-refactor.mjs   → mock: errors 0 / http: errors 0
```

| 指标 | mock 模式 | 真实 HTTP 模式 |
|---|---|---|
| 布局（五宽度 × 四语） | 20 | 20 |
| 横向溢出 | 0 | 0 |
| 触控目标 <44px | 0 | 0 |
| 输入 <16px | 0 | 0 |
| demo 区块出现 | 20（应为 20） | 0（应为 0） |
| 源码断言失败 | 0 | 0 |
| dist 登录链路 / 语言包命中 | 0 | 0 |

行为断言（mock + HTTP 均通过）：空表单可提交且给 2 条字段级错误并聚焦邮箱；改输入清错；凭据错误只出现 1 条且无 toast；切语言后错误文案变化；刷新后语言保持；密码显隐生效；`next` 9 个用例（`//evil.com`/`https://evil.com`/`http://evil.com`/`/\evil.com`/`/%2F%2Fevil.com`/`/login`/`/register`/`/welcome` 全部回落 `/`，`/trips` 原样回跳）；登录成功回到 `/trips`；已登录访问 `/register` 与 `/login` 均被跳走；radiogroup 仅 1 个 `tabindex=0` 且方向键切换语言。HTTP 模式另验证 `RATE_LIMITED`、`BACKEND_UNAVAILABLE`、提交中 `aria-busy`/spinner/`readonly`。

**产物**：`docs/login-refactor/verification-mock.json`、`verification-http.json`、`shots/login-<locale>-<width>.png`（20 张）。

**impeccable craft-floor 对照**：
- 命中并已改：「图标+标题+正文同尺寸卡片阵列」——登录卡与 demo 卡原为同权重 `.card`，demo 已降级为无阴影紧凑列表。
- 未命中：渐变文字、装饰毛玻璃、硬偏移阴影、emoji 当图标、kicker、圆角框单侧色条（`LangSwitch` sheet 的 `inset 3px 0 0` 属选中态且不在本次范围，仅记录）。
- 浏览器自有表面：选区色、滚动条、焦点环已在 `base.css` 从 token 取色；本次补 `caret-color`。
- 启动器降级：`impeccable.cmd context` → exit 127（引擎 0.1.30 未安装且缓存目录不可写），按 `SKILL.md` 条款**未重试**，改为直接读 `PRODUCT.md`（其 `:20` 仍是旧 `#0C6E75`，以 `tokens.css` 为准）与项目代码。
- 被压掉的 skill 建议：无。polish 的「保留现有身份」与提示词第六节第 1 条一致。

## 6. 回归清单

| # | 项 | 状态 | 证据 |
|---|---|---|---|
| 1 | 登录成功回跳 | ✅ | 脚本 `backToSource=/trips`；`next` 9 用例 |
| 2 | 登录失败提示（单次、随语言） | ✅ | 脚本 `invalidCredentials` / `errorAfterLocaleSwitch` |
| 3 | 游客进入首页 | ✅ | 脚本 `/register`、`/login` 登录后落 `/`；Welcome 的「先逛逛」走 `safeNext` |
| 4 | 切换注册 | ✅ | `routing` 用例经 `/register` 提交后跳走 |
| 5 | 切换语言后仍停在登录页 | ✅ | `errorAfterLocaleSwitch`（停在登录页且文案变化） |
| 6 | 刷新后语言保持 | ✅ | `localeAfterReload=vi-VN` |
| 7 | 返回键行为 | ⚠️ 未验证 | 需真机/浏览器后退栈；`router.replace` 语义未变 |
| 8 | iOS 键盘弹出/收起 | ⚠️ 未验证 | 输入 16px 已由脚本断言，但缩放行为需真机 iOS Safari / 微信 WebView |
| 9 | 微信 WebView 下输入不缩放 | ⚠️ 未验证 | 同上 |
| 10 | 触控目标 ≥44px | ✅ | 20 布局 `smallTargets: 0` |
| 11 | 空表单/限流/后端不可达/提交中 | ✅ | HTTP 模式脚本 |
| 12 | 悬浮球不遮挡鉴权页 | ✅ | 脚本 `fabVisible` 断言 + 截图 |

## 7. 风险与后续

**遗留项**
1. **mock 种子仍在生产主包**：`client.ts:3-7` 静态 import mock 层，`seed.ts:6-10` 的 3 个 `demo.zhiyou` + 明文 `123456` 进 `dist/assets/index-*.js`（实测各 3 处）。按你的决定本次只让登录页 chunk 与语言包干净（`distInScopeHits: 0`）。**这是安全项，建议单独立项**把 mock 层改为按 `USE_HTTP` 动态加载。
2. **P2-5 Vant 全量引入**未动（你的决定）。
3. **reduced-motion 全局 `0.01ms`**（`base.css:368`）未动（未获批）；本次仅保证 spinner 在 reduced-motion 下由文案 + `aria-busy` 传达状态。

**已知取舍**
- 登录失败不再弹 toast：只有内联一条。好处是错误只出现一次且随语言切换，代价是离开页面后无残留提示（本来也不该有）。
- 提交中输入框 `readonly` 而非 `disabled`：`disabled` 会让浏览器把焦点元素移出、读屏丢失上下文。
- `safeNext` 归一化了大小写与尾斜杠（vue-router 默认大小写不敏感且容忍尾斜杠，否则 `/LOGIN` 可绕过自指判断）。

**需要产品决策**
- 「忘记密码 / 验证码 / 第三方登录 / 记住我」后端无接口，**未做**。若要做，需要后端补：`POST /auth/password-reset/request`、`POST /auth/password-reset/confirm`、`POST /auth/oauth/{provider}`、refresh token 有效期延长（「记住我」）。**这一项请你去找后端确认。**
- `/welcome` 与 `/login` 按你的决定保留三页，未合并。

**未做的优化**
- 其它 `.field` 使用者（`FeedbackSheet`、`ScenicReviewSection`、`PlaceEditor`）仍有 iOS 缩放问题，超出本次范围；`base.css` 已备好 `.field--lg`，后续一行接入。
- 失败次数/稍后再试引导：后端无对应限流语义，未做。
