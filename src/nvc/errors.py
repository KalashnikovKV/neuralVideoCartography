"""Why a capture cannot become a map: the base of the pipeline's rejections.

Each subclass names its reason with ``code``, the key of ``failure_reasons`` in the service
database (``db/seed/reference.sql`` holds the text the user sees). The build process writes the
code next to the message, so the worker maps a failure by its code, not by a class name.
"""

from __future__ import annotations

NO_POSES = "no_poses"
BAD_POSES = "bad_poses"
BAD_METADATA = "bad_metadata"
BAD_DEPTH = "bad_depth"
NO_ZONE = "no_zone"
NO_SURFACE = "no_surface"

CAPTURE_CODES = frozenset({NO_POSES, BAD_POSES, BAD_METADATA, BAD_DEPTH, NO_ZONE, NO_SURFACE})


class CaptureError(Exception):
    """The capture itself cannot be built into a map; a new capture is needed."""

    code: str = NO_SURFACE
