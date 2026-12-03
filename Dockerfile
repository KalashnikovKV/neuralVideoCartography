# syntax=docker/dockerfile:1.7
# One image for the API and the build worker; they run as separate containers.
# The browser client is deployed apart, from its own image in the nvc-walk repo.

FROM python:3.12-slim-bookworm
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libgomp1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md LICENSE constraints.txt ./
# Dependencies in their own layer, from pyproject.toml alone: a code change does not
# download Open3D and OpenCV again; the pip cache mount keeps wheels between builds.
# The base image's pip has published advisories: the image ships a current one.
# constraints.txt fixes every version, the same ones CI tests and audits.
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --upgrade "pip>=26.2" \
    && mkdir -p src/nvc && touch src/nvc/__init__.py \
    && pip install -c constraints.txt ".[service,worker]" \
    && pip uninstall -y neural-video-cartography \
    && rm -rf src build
COPY src ./src
RUN pip install --no-cache-dir --no-deps .
# Migrations and seed scripts for `nvc-service migrate` and `seed-demo`.
COPY db ./db
RUN useradd --create-home nvc && mkdir /data && chown nvc /data
USER nvc
ENV NVC_STORAGE_DIR=/data \
    NVC_DB_DIR=/app/db \
    PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["nvc-service", "api", "--host", "0.0.0.0", "--port", "8000"]
