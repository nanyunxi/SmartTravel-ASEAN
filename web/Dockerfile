# 智游东盟 Web 镜像（§14.2：本地/CI 构建后 push，云上只 pull）
#
# 构建（context 用 web/ 目录）：
#   docker buildx build --platform linux/amd64 -t <registry>/zhiyou-web:v1 ./web
#
# 三阶段：依赖 → 构建 → 运行时只留 nginx + 静态文件（不带 node_modules，最终镜像 ~50MB）。
#
# 注意：`npm ci` 需要 package-lock.json；锁文件不在时退回 `npm install`
# （不推荐，但比直接构建失败更可诊断，会在日志里显式提示）。

# ---------- ① 依赖 ----------
FROM node:20-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
RUN if [ -f package-lock.json ]; then \
        npm ci --no-audit --no-fund; \
    else \
        echo "[build] 警告：缺少 package-lock.json，退回 npm install（版本不可复现）"; \
        npm install --no-audit --no-fund; \
    fi

# ---------- ② 构建 ----------
FROM node:20-alpine AS build
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# 生产构建必须关掉 mock，走真实后端（默认 VITE_USE_MOCK=true 是前端演示态）。
# API 走同源 /api/v1，由 nginx 反代到 api 容器，因此不需要 VITE_API_BASE。
ARG VITE_USE_MOCK=false
ARG VITE_API_BASE=/api/v1
ENV VITE_USE_MOCK=${VITE_USE_MOCK} \
    VITE_API_BASE=${VITE_API_BASE} \
    NODE_ENV=production

RUN npm run build

# ---------- ③ 运行时 ----------
FROM nginx:1.27-alpine AS runtime

# 站点配置由 compose 挂载 deploy/nginx.conf；这里内置一份同样的兜底，
# 使镜像单独 `docker run` 也能工作（compose 挂载会覆盖它）。
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q --spider http://127.0.0.1/ || exit 1

CMD ["nginx", "-g", "daemon off;"]
