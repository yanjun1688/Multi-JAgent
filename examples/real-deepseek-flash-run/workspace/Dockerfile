# syntax=docker/dockerfile:1
# DeskFlow 内部 IT 服务台 —— 单服务镜像（FastAPI + 原生静态前端 + SQLite）
# 契约源：product/contracts.md §5（部署契约）
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DESKFLOW_DB=/data/deskflow.db

WORKDIR /srv/deskflow

# 非 root 运行：系统用户 deskflow(uid 1001)，数据目录归其所有
RUN groupadd --system --gid 1001 deskflow \
    && useradd --system --uid 1001 --gid deskflow --create-home --home-dir /home/deskflow deskflow \
    && mkdir -p /data \
    && chown -R deskflow:deskflow /data

# 先装依赖（利用构建缓存），再复制应用代码
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app ./app
RUN chown -R deskflow:deskflow /srv/deskflow

USER deskflow

# SQLite 数据文件落在卷内：/data/deskflow.db
VOLUME ["/data"]
EXPOSE 8000

# 健康检查：直接请求应用健康端点（不依赖 curl/wget）
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import sys, urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4); sys.exit(0 if r.status == 200 else 1)"

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
