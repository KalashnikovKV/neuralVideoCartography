"""What the OpenAPI document says beyond the routes: version, overview, tags and servers.

FastAPI builds the paths and schemas from the routes; the access schemes and the error
examples live next to the routes in ``context``. ``nvc-service api-docs`` writes the document
to ``docs/api/reference/``, where a test keeps it equal to what the code generates.
"""

from __future__ import annotations

from fastapi.routing import APIRoute

# MAJOR.MINOR.PATCH of the HTTP contract, apart from the package version: MINOR adds
# operations or optional fields, MAJOR removes or renames something
# (docs/api/concepts/versioning.md).
API_VERSION = "1.2.0"

TITLE = "NVC Maps API"

SUMMARY = "Turn a phone capture of a place into a game map package and fetch it."

DESCRIPTION = """\
The job service of NVC Maps. The phone app sends a capture of a place (video, camera poses,
LiDAR depth); the service queues it, a worker builds a map package from it (`map.glb`,
`collision.glb`, `manifest.json`, `bounds.json`, `report.json`), and the phone or a signed-in
browser reads the result.

**Access.** There are no accounts. The phone registers once and sends its device key as a
Bearer token. A browser signs in with a session cookie that it gets by showing a QR code that
the phone approves. Reviewers get a workspace with sample captures from the reviewer link.

**Errors** are JSON: `{"detail": "<what happened and what to do>"}`; the text is meant for
the user. A rejected bundle has `{"detail": {"message": ..., "missing": [...]}}`.

**Limits.** 429 when a rate limit or the quota of three maps in progress is reached; an
upload is at most 400 MB.

Guides, concepts and runnable examples: `docs/api/` in the repository.
"""

TAGS = [
    {"name": "Devices", "description": "The phone app registers once and gets its device key."},
    {
        "name": "Sign-in",
        "description": (
            "A browser signs in by a QR code approved on the phone, a one-time team link or "
            "the reviewer link; the session lives in an httpOnly cookie."
        ),
    },
    {"name": "Computers", "description": "Browsers signed in to the phone's maps, seen from it."},
    {
        "name": "Jobs",
        "description": (
            "A capture sent for building and its result: status, metrics, package files; "
            "the phone deletes its maps."
        ),
    },
    {
        "name": "Samples",
        "description": "Captures recorded with the phone app that a reviewer builds without one.",
    },
    {
        "name": "Service",
        "description": "Liveness for the container health check and the monitoring.",
    },
]

SERVERS = [
    {
        "url": "https://nvc-maps.polandcentral.cloudapp.azure.com",
        "description": "Azure, switched on for reviews",
    },
    {"url": "http://localhost:8000", "description": "The local stack: docker compose up"},
]


def operation_id(route: APIRoute) -> str:
    """The name of the route function: `list_jobs`, not `list_jobs_api_jobs_get`."""
    return route.name
