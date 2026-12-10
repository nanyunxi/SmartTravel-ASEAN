import { SEED_USERS } from './seed'

export interface DemoAccount {
  email: string
  password: string
  labelKey: string
}

/* 演示账号只来自 mock 种子库：登录页按「邮箱 + 密码」从这里取，
   视图与语言包里不再写死任何 demo 凭据（auth.demoAccounts 也去掉了内嵌密码）。
   生产构建（VITE_USE_MOCK=false）不渲染该区块，登录页 chunk 里因此没有 demo 邮箱 / 密码字面量。
   种子库本身（api/mock/seed.ts）仍被 client.ts 静态引入主包，属另一项待办（见报告 E3）。
   读种子而非 db()：登录页不该因为渲染演示账号而初始化 / 写本机 mock 库。 */
export function demoAccounts(): DemoAccount[] {
  return SEED_USERS.map(u => ({
    email: u.email,
    password: u.password,
    labelKey: u.role === 'admin' ? 'auth.demoAdmin' : u.locale === 'en' ? 'auth.demoUserEn' : 'auth.demoUser'
  }))
}
