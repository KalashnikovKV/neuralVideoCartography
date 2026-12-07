from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from nvc._version import __version__
from nvc.errors import CaptureError
from nvc.pipeline import build_map
from nvc.quality import evaluate_package
from nvc.types.config import PipelineConfig
from nvc.types.report import ReportStatus


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "build":
        return _cmd_build(args)
    if args.command == "validate":
        return _cmd_validate(args)

    parser.print_help()
    return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nvc",
        description="neuralVideoCartography — video to game map",
    )
    parser.add_argument("--version", action="version", version=f"nvc {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="Build a map artifact from video")
    build.add_argument("video", type=Path, help="Input video file")
    build.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory. Default: nvc-results/<date_time> in this repo",
    )
    build.add_argument("--poses", type=Path, required=True, help="Camera poses JSON (ARKit/ARCore)")
    build.add_argument("--metadata", type=Path, default=None, help="Optional metadata JSON")
    defaults = PipelineConfig()
    build.add_argument("--max-triangles", type=int, default=defaults.max_triangles)
    build.add_argument("--min-coverage", type=float, default=defaults.min_coverage)
    build.add_argument("--max-keyframes", type=int, default=defaults.max_keyframes)
    build.add_argument("--depth-near", type=float, default=None, help="Near depth cutoff in meters")
    build.add_argument("--depth-far", type=float, default=None, help="Far depth cutoff in meters")
    build.add_argument("--voxel-size", type=float, default=None, help="Mesh voxel size in meters")
    build.add_argument(
        "--no-metric-depth",
        action="store_true",
        help="Ignore LiDAR depth from the capture and estimate depth from video",
    )
    build.add_argument(
        "--depth-confidence-min",
        type=int,
        choices=(0, 1, 2),
        default=None,
        help="Minimum LiDAR confidence to keep a sample (0=low, 1=medium, 2=high)",
    )
    build.add_argument(
        "--no-frame-colours",
        action="store_true",
        help="Keep the colours of the depth fusion instead of colouring the map from the frames",
    )
    build.add_argument(
        "--no-autotune",
        action="store_true",
        help="Skip capture-aware config tuning from metadata and poses",
    )

    validate = subparsers.add_parser("validate", help="Validate an existing map artifact")
    validate.add_argument("artifact_dir", type=Path, help="Directory with manifest.json")

    return parser


def default_run_dir(now: datetime | None = None) -> Path:
    """One folder per run, next to the neuralVideoCartography repo."""
    moment = now or datetime.now().astimezone()
    root = Path(__file__).resolve().parents[2] / "nvc-results"
    return root / moment.strftime("%Y-%m-%d_%H%M%S")


def _cmd_build(args: argparse.Namespace) -> int:
    config_kwargs: dict[str, Any] = {
        "max_triangles": args.max_triangles,
        "min_coverage": args.min_coverage,
        "max_keyframes": args.max_keyframes,
    }
    if args.depth_near is not None:
        config_kwargs["depth_near_m"] = args.depth_near
    if args.depth_far is not None:
        config_kwargs["depth_far_m"] = args.depth_far
    if args.voxel_size is not None:
        config_kwargs["voxel_size"] = args.voxel_size
    if args.no_metric_depth:
        config_kwargs["use_metric_depth"] = False
    if args.depth_confidence_min is not None:
        config_kwargs["depth_confidence_min"] = args.depth_confidence_min
    if args.no_frame_colours:
        config_kwargs["colour_from_frames"] = False
    config = PipelineConfig(**config_kwargs)

    try:
        print("building map...", flush=True)
        output_dir = args.out if args.out is not None else default_run_dir()
        artifact = build_map(
            video=args.video,
            output_dir=output_dir,
            poses=args.poses,
            metadata=args.metadata,
            config=config,
            autotune=not args.no_autotune,
        )
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except CaptureError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"artifact written to {artifact.output_dir}")
    print(f"method: {json.loads(artifact.manifest_json.read_text())['reconstruction_method']}")
    print(f"status: {artifact.report.status.value}")

    if artifact.report.status == ReportStatus.FAIL:
        for error in artifact.report.errors:
            print(f"  error: {error}", file=sys.stderr)
        return 2

    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    artifact_dir = args.artifact_dir.expanduser().resolve()
    manifest_path = artifact_dir / "manifest.json"
    report_path = artifact_dir / "report.json"

    if not manifest_path.is_file() or not report_path.is_file():
        print("error: artifact_dir must contain manifest.json and report.json", file=sys.stderr)
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))

    required_files = manifest.get("files", {}).values()
    missing = [name for name in required_files if not (artifact_dir / name).is_file()]
    if missing:
        print(f"error: missing files: {', '.join(missing)}", file=sys.stderr)
        return 1

    quality = evaluate_package(artifact_dir)
    if not quality.ok:
        for item in quality.failures():
            print(f"error: {item.code}: {item.detail}", file=sys.stderr)
        return 1

    print(f"artifact valid (status={report.get('status')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
