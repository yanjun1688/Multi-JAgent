# syntax=docker/dockerfile:1
FROM python:3.12-slim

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
