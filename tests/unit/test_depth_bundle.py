import json
from pathlib import Path

import numpy as np
import pytest

from nvc.ingest.depth_bundle import (
    DepthBundleError,
    load_depth_bundle,
    read_depth_frame,
    resolve_depth_for_timestamps,
)

WIDTH = 4
HEIGHT = 3


def write_capture(
    tmp_path: Path,
    *,
    frame_count: int = 3,
    with_confidence: bool = True,
    depth_format: str = "float32_le",
) -> Path:
    depth_dir = tmp_path / "depth"
    depth_dir.mkdir(parents=True, exist_ok=True)

    frames = []
    for index in range(frame_count):
        depth = np.full((HEIGHT, WIDTH), 0.5 + index * 0.1, dtype="<f4")
        depth.tofile(depth_dir / f"{index:06d}.depth")

        entry = {
            "timestamp_sec": index * 0.2,
            "depth_file": f"depth/{index:06d}.depth",
        }

        if with_confidence:
            confidence = np.full((HEIGHT, WIDTH), 2, dtype=np.uint8)
            confidence.tofile(depth_dir / f"{index:06d}.conf")
            entry["confidence_file"] = f"depth/{index:06d}.conf"

        frames.append(entry)

    index_path = depth_dir / "index.json"
    index_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "source": "arkit_smoothed_scene_depth",
                "format": depth_format,
                "units": "meters",
                "width": WIDTH,
                "height": HEIGHT,
                "confidence_format": "uint8",
                "intrinsics": {
                    "fx": 100.0,
                    "fy": 100.0,
                    "cx": 2.0,
                    "cy": 1.5,
                    "width": WIDTH,
                    "height": HEIGHT,
                },
                "frames": frames,
            }
        ),
        encoding="utf-8",
    )
    return index_path


def test_load_depth_bundle(tmp_path: Path) -> None:
    bundle = load_depth_bundle(write_capture(tmp_path))

    assert bundle is not None
    assert bundle.width == WIDTH
    assert bundle.height == HEIGHT
    assert len(bundle.frames) == 3
    assert bundle.intrinsics[0, 0] == pytest.approx(100.0)
    assert bundle.source == "arkit_smoothed_scene_depth"


def test_load_depth_bundle_missing_returns_none(tmp_path: Path) -> None:
    assert load_depth_bundle(tmp_path / "depth" / "index.json") is None
    assert load_depth_bundle(None) is None


def test_load_depth_bundle_rejects_unknown_format(tmp_path: Path) -> None:
    index_path = write_capture(tmp_path, depth_format="float16_le")

    with pytest.raises(DepthBundleError):
        load_depth_bundle(index_path)


def test_read_depth_frame(tmp_path: Path) -> None:
    bundle = load_depth_bundle(write_capture(tmp_path))
    assert bundle is not None

    depth, confidence = read_depth_frame(bundle, bundle.frames[1])

    assert depth.shape == (HEIGHT, WIDTH)
    assert depth[0, 0] == pytest.approx(0.6)
    assert confidence is not None
    assert confidence.shape == (HEIGHT, WIDTH)
    assert int(confidence[0, 0]) == 2


def test_read_depth_frame_without_confidence(tmp_path: Path) -> None:
    bundle = load_depth_bundle(write_capture(tmp_path, with_confidence=False))
    assert bundle is not None

    _, confidence = read_depth_frame(bundle, bundle.frames[0])
    assert confidence is None


def test_read_depth_frame_detects_truncated_file(tmp_path: Path) -> None:
    bundle = load_depth_bundle(write_capture(tmp_path))
    assert bundle is not None

    bundle.frames[0].depth_path.write_bytes(b"\x00" * 4)

    with pytest.raises(DepthBundleError):
        read_depth_frame(bundle, bundle.frames[0])


def test_resolve_depth_for_timestamps(tmp_path: Path) -> None:
    bundle = load_depth_bundle(write_capture(tmp_path))
    assert bundle is not None

    resolved = resolve_depth_for_timestamps(bundle, [0.0, 0.21, 5.0], max_gap_sec=0.1)

    assert resolved[0] is bundle.frames[0]
    assert resolved[1] is bundle.frames[1]
    assert resolved[2] is None


def test_index_may_not_point_outside_the_capture(tmp_path: Path) -> None:
    capture = tmp_path / "capture"
    index_path = write_capture(capture, frame_count=2)
    outside = np.full((HEIGHT, WIDTH), 9.0, dtype="<f4")
    outside.tofile(tmp_path / "secret.depth")
    index = json.loads(index_path.read_text())
    index["frames"][0]["depth_file"] = "../secret.depth"
    index["frames"][1]["confidence_file"] = str(tmp_path / "secret.depth")
    index_path.write_text(json.dumps(index))

    bundle = load_depth_bundle(index_path)

    assert bundle is not None
    # The frame that pointed outside is dropped; the other keeps its depth but not the
    # confidence file it borrowed from outside.
    assert [frame.depth_path.name for frame in bundle.frames] == ["000001.depth"]
    assert bundle.frames[0].confidence_path is None
