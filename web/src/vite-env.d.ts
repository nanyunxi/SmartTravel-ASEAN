/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** 'true'（默认）= 全 mock 演示；'false' = auth/meta 走真实 HTTP（VITE_API_BASE） */
  readonly VITE_USE_MOCK?: string
  /** 后端地址，默认 '/api/v1'（Nginx 同源反代） */
  readonly VITE_API_BASE?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
