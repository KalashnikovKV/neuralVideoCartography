"""Prometheus metrics of the API and the worker.

The API serves them at ``/metrics`` (reachable only inside the compose network: nginx forwards
``/api`` and ``/t/`` alone); the worker serves its own on ``NVC_METRICS_PORT``. Both also
export the standard process metrics (CPU time, resident memory, open files). The dashboard and
the alert rules in ``deploy/monitoring`` read these names.
"""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

# --- API --------------------------------------------------------------------------------

HTTP_REQUESTS = Counter(
    "nvc_http_requests",
    "HTTP requests answered, by route template and status code.",
    ["method", "route", "status"],
)
HTTP_DURATION = Histogram(
    "nvc_http_request_duration_seconds",
    "Time to answer an HTTP request.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
HTTP_IN_PROGRESS = Gauge("nvc_http_requests_in_progress", "HTTP requests being answered.")
CACHE_REQUESTS = Counter(
    "nvc_cache_requests",
    "Cache lookups: hit, miss, or error (Redis unreachable, the lookup went to the database).",
    ["cache", "result"],
)
RATE_LIMITED = Counter("nvc_rate_limited", "Requests refused by a rate limit.", ["bucket"])
JOBS_QUEUED = Counter(
    "nvc_jobs_queued", "Jobs handed to the build queue, by where they came from.", ["source"]
)
QUEUE_PUBLISH_ERRORS = Counter(
    "nvc_queue_publish_errors",
    "Jobs the API could not hand to the broker; the worker publishes them again later.",
)
JOBS_DELETED = Counter("nvc_jobs_deleted", "Maps their phones deleted from the service.")

# --- Worker -----------------------------------------------------------------------------

BUILDS = Counter(
    "nvc_builds", "Finished builds, by outcome and failure reason.", ["status", "reason"]
)
BUILD_DURATION = Histogram(
    "nvc_build_duration_seconds",
    "Time from claiming a job to recording its outcome.",
    buckets=(5, 10, 20, 30, 60, 120, 300, 600, 900, 1800),
)
WORKER_BUSY = Gauge("nvc_worker_busy", "1 while the worker builds a job.")
JOBS_REQUEUED = Counter("nvc_jobs_requeued", "Jobs of a dead worker put back in the queue.")
JOBS_REPUBLISHED = Counter(
    "nvc_jobs_republished", "Queued jobs without a message in the broker, published again."
)
RETENTION_DELETED = Counter("nvc_retention_deleted", "What the retention purge deleted.", ["kind"])


def latest() -> tuple[bytes, str]:
    """The metrics in the Prometheus text format, and its content type."""
    return generate_latest(), CONTENT_TYPE_LATEST
