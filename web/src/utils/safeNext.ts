/* 站内跳转白名单：?next= 只接受「单斜杠开头的站内路径」。
   拒绝：协议相对（//host）、反斜杠（/\host，浏览器按 // 处理）、绝对 URL（https: / javascript: 等）、
   控制字符，以及指回鉴权页的自指（/login /register /welcome，避免登录后又被送回登录页）。
   视图（经 useAuthForm）与路由守卫共用；路由守卫原先的「自指回落首页」逻辑由这里统一承担。 */
const AUTH_PATHS = ['/login', '/register', '/welcome']

export function safeNext(raw: unknown, fallback = '/'): string {
  if (typeof raw !== 'string') return fallback
  const value = raw.trim()
  if (!value.startsWith('/')) return fallback
  if (value.startsWith('//') || value.startsWith('/\\')) return fallback
  if (/[\u0000-\u001f\u007f]/.test(value)) return fallback
  /* vue-router 默认大小写不敏感、且容忍尾斜杠：/LOGIN、/login/ 同样会命中鉴权路由，
     自指判断必须先归一化，否则已登录用户会被送回登录表单 */
  const path = value.split(/[?#]/)[0].replace(/\/+$/, '').toLowerCase() || '/'
  if (AUTH_PATHS.includes(path)) return fallback
  return value
}
