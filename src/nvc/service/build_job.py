"""One build in a child process, so the worker can kill it on timeout and survive a crash.

``python -m nvc.service.build_job <video> <poses> <metadata> <out> <outcome.json>`` writes
``{"error": null}`` or ``{"error": "<exception class>", "message": "..."}``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    video, poses, metadata, out, outcome = (Path(arg) for arg in argv)
    from nvc.pipeline import build_map

    try:
        build_map(video, out, poses=poses, metadata=metadata)
        result: dict[str, str | None] = {"error": None}
    except Exception as exc:  # noqa: BLE001 - the worker maps the class to a user reason
        result = {"error": type(exc).__name__, "message": str(exc)}
    outcome.write_text(json.dumps(result), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
