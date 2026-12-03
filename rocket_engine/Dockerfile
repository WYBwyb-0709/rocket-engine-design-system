# 云端任务服务镜像（macOS / Linux / Windows 上的容器均适用）
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ROCKET_HOST=0.0.0.0 \
    ROCKET_PORT=8000 \
    ROCKET_DATA_DIR=/data \
    ROCKET_CLOUD=1

WORKDIR /app

COPY requirements-server.txt ./
RUN pip install --no-cache-dir -r requirements-server.txt

COPY . .

RUN mkdir -p /data
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

# 必须通过 -e ROCKET_TOKEN=... 提供访问 token（健康检查除外）。
CMD ["python", "serve.py"]
