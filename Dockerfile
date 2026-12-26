# syntax=docker/dockerfile:1

# Estágio 1: build do dashboard.
FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Estágio 2: API, que também serve o dashboard.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp \
    PS2HUB_WEB_HOST=0.0.0.0 \
    PS2HUB_WEB_PORT=8095
# A raiz do projeto é /app: os dados ficam em /app/data.
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt && command -v setpriv
COPY backend/ ./
COPY --from=frontend /build/dist /app/frontend/dist
COPY docker/app/entrypoint.sh /usr/local/bin/ps2hub-entrypoint
RUN mkdir -p /app/data
EXPOSE 8095
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % (os.environ.get('PS2HUB_WEB_PORT') or '8095'), timeout=4)"]
# O entrypoint ajusta a posse de /app/data e passa a um usuário sem privilégios.
ENTRYPOINT ["sh", "/usr/local/bin/ps2hub-entrypoint"]
# Um único worker: o FTP do PS2 aceita uma conexão por vez.
CMD ["sh", "-c", "exec uvicorn app.main:app --host \"${PS2HUB_WEB_HOST:-0.0.0.0}\" --port \"${PS2HUB_WEB_PORT:-8095}\" --timeout-graceful-shutdown 10"]
