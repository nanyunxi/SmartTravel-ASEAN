/* 阶段 1 · 记住我：前端存储分流的一致性检查。
 *
 * 前端没有测试框架（package.json 无 vitest/jest），为一条断言引入整套基建属于
 * 「顺手重构」。这里用 node 静态检查关键不变量，零新依赖。
 *
 * 检查的不变量（对应决策 D5-A / D7）：
 * 1. 默认不勾：useAuthForm 的 remember 初始值为 false
 * 2. 勾选 → localStorage；不勾 → sessionStorage
 * 3. loadSession 优先读 localStorage，且会清掉另一处避免双份
 * 4. saveSession 省略 remember 时沿用当前位置（refresh 轮换不得提升为长期）
 * 5. login / register 把 remember 透传到 API 与存储
 * 6. logout 两处都清
 *
 * 用法：node tools/check-remember-me.cjs
 */
const fs = require('fs')
const path = require('path')

const root = path.resolve(__dirname, '..')
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8')

let failed = 0
function check(name, cond, detail) {
  if (cond) console.log(`  ✓ ${name}`)
  else { failed++; console.log(`  ✗ ${name}${detail ? ' — ' + detail : ''}`) }
}

console.log('[1] 默认不勾（决策 D7）')
const form = read('src/composables/useAuthForm.ts')
check('remember 初始值为 false', /const remember = ref\(false\)/.test(form), '默认值不是 false')
check('remember 已导出供视图绑定', /remember,\s*busy/.test(form), '未从 useAuthForm 导出 remember')
check(
  '登录/注册都透传 remember',
  /auth\.login\([\s\S]{0,120}?remember\.value\)/.test(form) &&
    /auth\.register\([\s\S]{0,160}?remember\.value\)/.test(form),
  'submit 未透传 remember'
)

console.log('[2] 存储分流（http.ts）')
const http = read('src/api/http.ts')
check(
  'remember=true → localStorage',
  /remember === true \? 'local'/.test(http),
  '未按 remember 分流到 localStorage'
)
check(
  'remember=false → sessionStorage',
  /remember === false \? 'session'/.test(http),
  '未按 remember 分流到 sessionStorage'
)
check(
  '省略 remember 时沿用当前位置',
  /sessionStorageKind\(\) \?\? 'session'/.test(http),
  '省略时未沿用当前位置，refresh 会把会话提升成长期'
)
check(
  'loadSession 优先 localStorage',
  /localStorage\.getItem\(SESSION_KEY\)[\s\S]{0,200}?sessionStorage\.removeItem\(SESSION_KEY\)/.test(http),
  'loadSession 未优先读 localStorage 或未清理另一处'
)
check(
  'saveSession(null) 两处都清',
  /localStorage\.removeItem\(SESSION_KEY\)[\s\S]{0,120}?sessionStorage\.removeItem\(SESSION_KEY\)/.test(http),
  '登出未清两处'
)

console.log('[3] API 层透传（http.ts login/register）')
check(
  'login 把 remember_me 发给后端',
  /auth\/login[\s\S]{0,200}?remember_me: remember/.test(http),
  'login 未发送 remember_me'
)
check(
  'register 把 remember_me 发给后端',
  /auth\/register[\s\S]{0,260}?remember_me: remember/.test(http),
  'register 未发送 remember_me'
)
check(
  'login/register 用 remember 决定存储位置',
  /saveSession\(data, remember\)/.test(http),
  '未把 remember 传给 saveSession'
)

console.log('[4] refresh 轮换不改变存储位置')
check(
  'tryRefresh 调 saveSession 时不传 remember',
  /tryRefresh[\s\S]{0,900}?saveSession\(\{/.test(http) && !/tryRefresh[\s\S]{0,900}?saveSession\([^)]*,\s*(true|false)\)/.test(http),
  'tryRefresh 显式指定了 remember，会改变原会话存储位置'
)

console.log('[5] mock 模式行为一致（client.ts）')
const client = read('src/api/client.ts')
check(
  'mock 的 login/register 也透传 remember',
  /async login\(email: string, password: string, remember = false\)/.test(client) &&
    /async register\([^)]*remember = false\)/.test(client),
  'mock 分支未支持 remember'
)
check(
  'mock setSession 支持分流',
  /function setSession\(s: Session \| null, remember\?: boolean\)/.test(client),
  'mock setSession 未支持 remember'
)

console.log('[6] UI 有可访问的复选框')
const layout = read('src/components/auth/AuthLayout.vue')
check('存在 remember 复选框', /id="auth-remember"[^>]*v-model="remember"/.test(layout), '未找到复选框')
check('label 通过 for 关联', /<label[^>]*for="auth-remember"/.test(layout), 'label 未关联 input')
check('复选框在提交按钮之前', layout.indexOf('auth-remember') < layout.indexOf('auth-submit'), '顺序不对')
check('解构了 remember', /displayName, remember, busy/.test(layout), '未从 form 解构 remember')

console.log('')
if (failed) {
  console.log(`FAIL: ${failed} 项不满足`)
  process.exit(1)
}
console.log('OK: 记住我存储分流、默认值、透传链路一致')
