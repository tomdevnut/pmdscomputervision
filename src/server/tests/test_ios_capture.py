"""The geometry code of the iOS app, compiled for the Mac and fed with virtual depth maps."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from cadmatch import artifacts, demo, simulate
from cadmatch.config import InspectionConfig
from cadmatch.photos.reconstruct import build_swift, unavailable_reason
from cadmatch.pipeline import inspect_against
from cadmatch.simulate import ScannerSpec

ROOT = Path(__file__).parents[3]
SCAN_CORE = ROOT / "src/flutter/cad_match/ios/Runner/ScanCore.swift"

pytestmark = pytest.mark.skipif(unavailable_reason() is not None, reason="needs a Mac")

# ARKit gives the intrinsics of the colour image, 7.5 times larger than the depth map.
IMAGE_SCALE = 7.5
# The world of ARKit has y pointing up, the simulated one has z.
Z_UP_TO_Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
SHARP = ScannerSpec("photogrammetry", 256, 192, 212.0, 60, 0.2, 0.0, 0.05, 0.01)


@pytest.fixture(scope="module")
def harness(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("swift")
    # Swift accepts top-level code only in a file with this name.
    main = folder / "main.swift"
    main.write_text((Path(__file__).parent / "scan_core_harness.swift").read_text())
    binary = folder / "harness"
    build_swift([SCAN_CORE, main], binary)
    return binary


def run(harness: Path, *arguments: object) -> list[float]:
    command = [str(harness), *map(str, arguments)]
    output = subprocess.run(command, capture_output=True, text=True, check=True).stdout
    return [float(word) for word in output.split()]


def write_frames(path: Path, frames: list[simulate.DepthFrame]) -> None:
    height, width = frames[0].depth_m.shape
    image = (round(width * IMAGE_SCALE), round(height * IMAGE_SCALE))
    with path.open("wb") as file:
        np.array([width, height, *image, len(frames)], dtype="<i4").tofile(file)
        for frame in frames:
            intrinsics = frame.intrinsics.copy()
            intrinsics[:2] *= IMAGE_SCALE
            intrinsics.T.astype("<f4").tofile(file)
            (Z_UP_TO_Y_UP @ frame.camera_to_world).T.astype("<f4").tofile(file)
            frame.depth_m.astype("<f4").tofile(file)


@pytest.mark.parametrize(("key", "verdict"), [("good", "pass"), ("missing_hole", "fail")])
def test_app_scan_reaches_the_right_verdict(harness, bracket, tmp_path, key, verdict):
    """Covers scale, axis directions, normals and the file format, all at once."""
    frames = simulate.simulate_frames(demo.demo_part(key).build(), SHARP, seed=2)
    write_frames(tmp_path / "frames.bin", frames)
    points, reliable, sides = run(harness, "fuse", tmp_path / "frames.bin", tmp_path / "scan.ply")
    assert points == pytest.approx(reliable, rel=0.01) and points > 10_000
    assert sides == 12  # the virtual camera walks all the way around

    config = InspectionConfig(tolerance_mm=1.0, source="photogrammetry")
    result = inspect_against(bracket, tmp_path / "scan.ply", config)
    assert result.verdict == verdict, result.reasons
    assert result.scan_units == "m" and not result.warnings
    if key == "missing_hole":
        assert [f.name for f in result.features if f.status == "missing"] == ["Hole 2"]


def test_app_opens_the_heatmaps(harness, bracket, make_scan, tmp_path):
    result = inspect_against(bracket, make_scan("good"), InspectionConfig(source="photogrammetry"))
    artifacts.write_cad_heatmap(result, tmp_path / "cad.ply")
    artifacts.write_scan_heatmap(result, tmp_path / "scan.ply")
    vertices, colors, triangles, *size = run(harness, "read", tmp_path / "cad.ply")
    assert vertices == colors > 0 and triangles > len(bracket.triangles)
    assert size == pytest.approx([120, 70, 60], abs=0.01)
    points, colors, triangles, *_ = run(harness, "read", tmp_path / "scan.ply")
    assert points == colors > 0 and triangles == 0
