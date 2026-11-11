# syntax=docker/dockerfile:1.7
# One image for the API and the build worker. The browser client comes from the
# sibling nvc-walk repo through the named build context `walk` (see compose.yaml).

FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY --from=walk package.json package-lock.json ./
RUN npm ci
COPY --from=walk . .
RUN npm run build

# The service without the browser client; CI builds this target (nvc-walk is a private repo).
FROM python:3.9-slim-bookworm AS service
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[service,worker]"
RUN useradd --create-home nvc && mkdir /data && chown nvc /data
USER nvc
ENV NVC_STORAGE_DIR=/data \
    PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["nvc-service", "api", "--host", "0.0.0.0", "--port", "8000"]

FROM service
COPY --from=web /web/dist /app/web
ENV NVC_WEB_DIR=/app/web
