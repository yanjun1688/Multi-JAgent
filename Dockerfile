# syntax=docker/dockerfile:1
#
# Multi-JAgent 多阶段镜像（前后端分离拓扑）
#
#   frontend-build : node:22-alpine 构建 frontend/ 静态产物 → /app/frontend/dist
#   frontend       : nginx:1.27-alpine，托管 dist/，并把 /api/ 与 /openapi.json
#                    反向代理到 multijagent:8787（同一 Docker 网络内的服务名）
#   backend        : python:3.12-slim，只跑 FastAPI API；**不再**打包/托管任何前端静态文件
#
# 最后一个 stage 是 backend，因此 `docker build .` 的默认行为与改造前一致；
# frontend 镜像由 docker-compose.yml 用 `target: frontend` 显式构建。

ARG NODE_IMAGE=node:22-alpine
ARG NGINX_IMAGE=nginx:1.27-alpine
ARG PYTHON_IMAGE=python:3.12-slim

# --------------------------------------------------------------------------- #
# Stage 1: frontend-build —— 构建前端静态产物
# --------------------------------------------------------------------------- #
FROM ${NODE_IMAGE} AS frontend-build

WORKDIR /app/frontend

# 先只拷贝依赖清单，命中 Docker 层缓存（改业务代码不必重装依赖）。
# package*.json 同时覆盖 package.json 与可选存在的 package-lock.json。
COPY frontend/package*.json ./

# 仓库若已提交 frontend/package-lock.json 就走 `npm ci`（可复现安装）；
# 尚未提交时 `npm ci` 会直接报错，这里自动回退到 `npm install`。
# lock 文件入库后无需改 Dockerfile，会自动切换到 npm ci。
RUN if [ -f package-lock.json ]; then \
      echo "package-lock.json found -> npm ci"; \
      npm ci --no-audit --no-fund; \
    else \
      echo "package-lock.json not found -> npm install (fallback)"; \
      npm install --no-audit --no-fund; \
    fi

COPY frontend/ ./
RUN npm run build

# --------------------------------------------------------------------------- #
# Stage 2: frontend —— nginx 静态托管 + /api 反代
# --------------------------------------------------------------------------- #
FROM ${NGINX_IMAGE} AS frontend

COPY --from=frontend-build /app/frontend/dist /usr/share/nginx/html
COPY deploy/nginx/frontend.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=4s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1/ >/dev/null 2>&1 || exit 1

CMD ["nginx", "-g", "daemon off;"]

# --------------------------------------------------------------------------- #
# Stage 3: backend（默认 target）—— 纯 API 运行时
# --------------------------------------------------------------------------- #
FROM ${PYTHON_IMAGE} AS backend

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MULTIJ_HOME=/app \
    MULTIJ_HOST=0.0.0.0 \
    MULTIJ_PORT=8787 \
    MULTIJ_DEPLOY_HOST=0.0.0.0 \
    MULTIJ_DEPLOY_PORT=8765

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 multijagent \
    && mkdir -p /app/data /app/runs \
    && chown -R multijagent:multijagent /app

USER multijagent
EXPOSE 8787 8765

HEALTHCHECK --interval=30s --timeout=4s --start-period=8s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/api/health', timeout=3)"

CMD ["multijagent", "dashboard", "--host", "0.0.0.0", "--port", "8787"]
