"""One build in a child process, so the worker can kill it on timeout and survive a crash.

``python -m nvc.service.build_job <video> <poses> <metadata> <out> <outcome.json> [<bytes>]``
writes the package and the capture photo to ``<out>``, then ``{"error": null}``;
``{"error": "<exception class>", "code": "<reason code>", "message": "..."}`` when the pipeline
rejected the capture (a ``CaptureError``); or ``{"error": "<exception class>", "message": "..."}``
for anything else. ``<bytes>`` caps the address space of the process (Linux), set before the
pipeline and its libraries are imported.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def limit_memory(limit_bytes: int) -> None:
    """``RLIMIT_AS`` for this process; macOS does not enforce it, so it is set on Linux only."""
    if sys.platform != "linux":
        return
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))


def main(argv: list[str]) -> int:
    video, poses, metadata, out, outcome = (Path(arg) for arg in argv[:5])
    if len(argv) > 5:
        limit_memory(int(argv[5]))
    from nvc.errors import CaptureError
    from nvc.pipeline import build_map

    result: dict[str, Any]
    try:
        build_map(video, out, poses=poses, metadata=metadata)
    except CaptureError as exc:
        result = {"error": type(exc).__name__, "code": exc.code, "message": str(exc)}
    except Exception as exc:  # noqa: BLE001 - the worker records it as a service error
        result = {"error": type(exc).__name__, "message": str(exc)}
    else:
        result = {"error": None}
        _write_photo(video, poses, metadata, out)
    outcome.write_text(json.dumps(result), encoding="utf-8")
    return 0


def _write_photo(video: Path, poses: Path, metadata: Path, out: Path) -> None:
    """The photo and its camera come from the same uploaded video: decoding it here keeps it
    under the time and memory limits of the build. A photo that fails is left out and logged;
    the map stands without it."""
    from nvc.service.capture_frame import write_capture_frame

    try:
        write_capture_frame(video, poses, metadata, out)
    except Exception as exc:  # noqa: BLE001 - the photo is a convenience, not part of the map
        print(f"capture photo skipped: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
