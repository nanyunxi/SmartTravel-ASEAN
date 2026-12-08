# 智游东盟 API 镜像（§14.1：不在 2C2G 云上构建，本地/CI 构建后 push）
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000
# Redis 横切落地前必须单 worker；FIX-06/08 完成后可恢复多 worker（同步修改此处）
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "200"]
