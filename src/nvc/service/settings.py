from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class Settings:
    database_url: str
    storage_dir: Path
    public_url: str
    web_dir: Path | None
    secure_cookies: bool
    api_docs: bool = False
    forwarded_allow_ips: str = "127.0.0.1"
    login_link_ttl_sec: int = 600
    # A QR code / pairing code on the login page lives 2 minutes, then the page shows a new one.
    pairing_ttl_sec: int = 120
    session_ttl_sec: int = 7 * 24 * 3600
    retention_days: int = 90
    max_upload_bytes: int = 400 * 1024 * 1024
    stale_job_sec: int = 30 * 60
    job_timeout_sec: int = 15 * 60
    # The build queue (RabbitMQ) and the cache and shared rate limits (Redis). Without a broker
    # the API cannot hand jobs to a worker; without Redis it neither caches nor shares limits.
    rabbitmq_url: str | None = None
    redis_url: str | None = None
    # The worker serves its Prometheus metrics on this port; the API serves them at /metrics.
    metrics_port: int = 9101


def load_settings() -> Settings:
    """Read the service configuration from NVC_* environment variables."""
    var = REPO_ROOT / "var"
    web_dir = os.environ.get("NVC_WEB_DIR")
    public_url = os.environ.get("NVC_PUBLIC_URL", "http://localhost:5173").rstrip("/")
    return Settings(
        # PostgreSQL only (roles, triggers and views); compose sets it, see .env.example.
        database_url=os.environ.get("NVC_DATABASE_URL", ""),
        storage_dir=Path(os.environ.get("NVC_STORAGE_DIR", str(var / "storage"))),
        public_url=public_url,
        web_dir=Path(web_dir) if web_dir else None,
        secure_cookies=public_url.startswith("https://"),
        api_docs=os.environ.get("NVC_API_DOCS") == "1",
        forwarded_allow_ips=os.environ.get("NVC_FORWARDED_ALLOW_IPS", "127.0.0.1"),
        rabbitmq_url=os.environ.get("NVC_RABBITMQ_URL") or None,
        redis_url=os.environ.get("NVC_REDIS_URL") or None,
        metrics_port=int(os.environ.get("NVC_METRICS_PORT", "9101")),
    )
