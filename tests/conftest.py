from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def zone_poses_path(tmp_path: Path) -> Path:
    xs = [0.0, 0.25, 0.5, 0.75, 0.99]
    frames = []
    for index, x in enumerate(xs):
        frames.append(
            {
                "timestamp_sec": float(index),
                "transform": [
                    [1, 0, 0, x],
                    [0, 1, 0, 0],
                    [0, 0, 1, 0],
                    [0, 0, 0, 1],
                ],
            }
        )

    path = tmp_path / "poses.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": {
                    "up_axis": "Y",
                    "units": "meters",
                    "convention": "camera_to_world",
                },
                "source": "arkit",
                "frames": frames,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def room_poses_path(tmp_path: Path) -> Path:
    """Camera travel span > 1.5 m — not a small-zone capture."""
    frames = [
        {
            "timestamp_sec": 0.0,
            "transform": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        },
        {
            "timestamp_sec": 1.0,
            "transform": [[1, 0, 0, 2.5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        },
    ]
    path = tmp_path / "poses_room.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "coordinate_system": {
                    "up_axis": "Y",
                    "units": "meters",
                    "convention": "camera_to_world",
                },
                "source": "arkit",
                "frames": frames,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def metadata_fixture_dir(tmp_path: Path) -> Path:
    """Copy metadata fixtures and optional depth/index.json into tmp_path."""
    (tmp_path / "depth").mkdir(exist_ok=True)
    (tmp_path / "depth" / "index.json").write_text("{}", encoding="utf-8")

    for fixture in (FIXTURES / "metadata").glob("*.json"):
        (tmp_path / fixture.name).write_text(fixture.read_text(encoding="utf-8"), encoding="utf-8")
    return tmp_path
