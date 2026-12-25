# syntax=docker/dockerfile:1

FROM node:22-alpine AS frontend-build
WORKDIR /build

COPY package.json package-lock.json ./
RUN npm ci

COPY index.html vite.config.ts tsconfig.json components.json ./
COPY src ./src
COPY components ./components
COPY lib ./lib
RUN npm run build


FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LOKAL_RAG_HOST=0.0.0.0 \
    LOKAL_RAG_PORT=8765 \
    LOKAL_RAG_DATA_DIR=/data \
    LOKAL_RAG_FRONTEND_DIST=/app/dist

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
      tesseract-ocr \
      tesseract-ocr-deu \
      tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-backend.txt ./
RUN python -m pip install --no-cache-dir -r requirements-backend.txt

RUN groupadd --system rag \
    && useradd --system --gid rag --create-home rag \
    && mkdir -p /data \
    && chown rag:rag /data

COPY lokal_rag ./lokal_rag
COPY app.py server.py ./
COPY --from=frontend-build /build/dist ./dist

USER rag
EXPOSE 8765
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3).read()" || exit 1

CMD ["python", "-m", "lokal_rag.server", "--host", "0.0.0.0", "--port", "8765", "--data-dir", "/data"]
