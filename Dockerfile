FROM python:3.12-slim

ARG APP_VERSION=2.0.2
ARG GIT_SHA=dev

LABEL org.opencontainers.image.title="OmniPush" \
      org.opencontainers.image.description="Self-Hosted Universal Push Hub, Active Watchers, NAT-Free ChatOps & MCP Guard Proxy" \
      org.opencontainers.image.version="${APP_VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    OMNIPUSH_HOST=0.0.0.0 \
    OMNIPUSH_PORT=8765 \
    OMNIPUSH_VERSION=${APP_VERSION}

WORKDIR /app

# 先安装依赖以充分利用 Docker 层缓存
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# 拷贝核心源码与说明文档，写入构建期版本号文件并创建持久化数据目录
COPY omnipush /app/omnipush
COPY README.md /app/README.md
RUN printf '%s\n' "${APP_VERSION#v}" > /app/omnipush/_build_version.txt && mkdir -p /app/data

VOLUME ["/app/data"]
EXPOSE 8765

# 使用 Python 标准库执行健康检查，无需额外安装 curl
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/v1/health')" || exit 1

CMD ["python", "-m", "omnipush", "serve", "--host", "0.0.0.0", "--port", "8765", "--db", "/app/data/omnipush.db"]
