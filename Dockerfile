FROM node:24-bookworm-slim AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npx vite build

FROM python:3.12-slim-bookworm AS app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tini \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.13.7
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/opt/venv/bin:$PATH
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY server ./server
RUN uv sync --frozen --no-dev
COPY --from=web /app/web/dist /app/web-dist
ENV TRIPTYCH_DATA=/data \
    TRIPTYCH_HOST=0.0.0.0 \
    TRIPTYCH_PORT=8000 \
    TRIPTYCH_WEB_DIST=/app/web-dist \
    TRIPTYCH_IN_CONTAINER=1 \
    HOME=/tmp
EXPOSE 8000
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "triptych"]

FROM app AS dev
COPY --from=web /usr/local/bin/node /usr/local/bin/node
COPY --from=web /app/web/node_modules /app/web/node_modules
COPY web/package.json web/vite.config.ts web/tsconfig.json web/index.html /app/web/
COPY docker/dev-entry.sh /app/docker/dev-entry.sh
ENV TRIPTYCH_WEB_DIST= \
    TRIPTYCH_MODE=dev \
    TRIPTYCH_RELOAD=1 \
    TRIPTYCH_HOST=127.0.0.1 \
    TRIPTYCH_API=http://127.0.0.1:8000 \
    TRIPTYCH_VITE_HOST=0.0.0.0 \
    TRIPTYCH_VITE_CACHE=/tmp/vite
CMD ["/app/docker/dev-entry.sh"]
