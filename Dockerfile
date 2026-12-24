# The public site on Render's free plan. No keys belong here: Render adds them when it starts.
FROM node:24-slim AS pages
WORKDIR /site/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /site
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/app backend/app
COPY --from=pages /site/frontend/dist frontend/dist
RUN useradd --system site
USER site
# The database certificate is checked against the system's list of trusted authorities.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt AUTH_SESSION_SECONDS=86400
CMD ["sh", "-c", "exec uvicorn --factory backend.app.hosted:create --host 0.0.0.0 --port ${PORT:-10000} --no-proxy-headers --no-access-log --limit-concurrency 60"]
