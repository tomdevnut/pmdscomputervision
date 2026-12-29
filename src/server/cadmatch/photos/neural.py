"""Photorealistic view of the part, learnt from the same photos (Gaussian splatting).

It is there to look at, not to measure: it reproduces what the photos show,
such as scratches, rust or weld marks, which a deviation map cannot. The
measurements always come from the photogrammetry mesh.

Needs the optional package ``metal-gauss`` (``uv sync --extra neural``).
"""

import importlib.util
import logging
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import open3d as o3d
from scipy.spatial.transform import Rotation

from cadmatch.photos.reconstruct import Reconstruction

logger = logging.getLogger(__name__)

# The trainer expects a scene of a few units, not of hundreds of millimetres.
MM_PER_UNIT = 100.0
STEPS = 3000
MAX_RESOLUTION = 1200
TIMEOUT_SECONDS = 1800


def is_available() -> bool:
    return (
        platform.system() == "Darwin"
        and platform.machine() == "arm64"
        and importlib.util.find_spec("metal_gauss") is not None
    )


def train(
    reconstruction: Reconstruction, workdir: Path, destination: Path, steps: int = STEPS
) -> None:
    """Learn the view and save it as a splat PLY, in mat coordinates (``MM_PER_UNIT``)."""
    scene = workdir / "splat"
    shutil.rmtree(scene, ignore_errors=True)
    _write_colmap_scene(reconstruction, scene)
    trained = scene / "trained.ply"
    command = [
        sys.executable, "-m", "metal_gauss.train",
        "--colmap", scene / "sparse", "--images", scene / "images",
        "--steps", steps, "--max-resolution", MAX_RESOLUTION,
        "--export", trained,
    ]  # fmt: skip
    result = subprocess.run(
        [str(part) for part in command],
        capture_output=True, text=True, check=False, cwd=scene, timeout=TIMEOUT_SECONDS,
    )  # fmt: skip
    if result.returncode != 0 or not trained.is_file():
        raise RuntimeError(f"splat training failed: {result.stderr[-800:]}")
    logger.info("Splat training: %s", result.stdout[-400:])
    _keep_the_part(trained, destination, reconstruction)
    shutil.rmtree(scene, ignore_errors=True)


def _write_colmap_scene(reconstruction: Reconstruction, scene: Path) -> None:
    """COLMAP text model. The lens and the poses come from the mat, so no search is needed."""
    images, sparse = scene / "images", scene / "sparse"
    images.mkdir(parents=True)
    sparse.mkdir()
    cameras, poses = [], []
    for index, (name, camera) in enumerate(sorted(reconstruction.views.cameras.items()), 1):
        picture = cv2.imread(
            str(reconstruction.photos / name), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION
        )
        height, width = picture.shape[:2]
        # The trainer knows no lens distortion: remove it from the pictures.
        straight = cv2.undistort(picture, camera.lens, camera.distortion)
        cv2.imwrite(str(images / name), straight, [cv2.IMWRITE_JPEG_QUALITY, 95])
        fx, fy, cx, cy = (camera.lens[i, j] for i, j in ((0, 0), (1, 1), (0, 2), (1, 2)))
        cameras.append(f"{index} PINHOLE {width} {height} {fx} {fy} {cx} {cy}")
        x, y, z, w = Rotation.from_matrix(camera.rotation).as_quat()
        tx, ty, tz = camera.translation / MM_PER_UNIT
        # The empty line stands for "no matched points", as the format requires.
        poses.append(f"{index} {w} {x} {y} {z} {tx} {ty} {tz} {index} {name}\n")

    cloud = o3d.io.read_point_cloud(str(reconstruction.sparse))
    points = reconstruction.to_mm.apply(np.asarray(cloud.points)) / MM_PER_UNIT
    colours = np.round(np.asarray(cloud.colors) * 255).astype(int)
    rows = [
        f"{i} {x} {y} {z} {r} {g} {b} 0"
        for i, ((x, y, z), (r, g, b)) in enumerate(zip(points, colours, strict=True), 1)
    ]
    for file, lines in (("cameras", cameras), ("images", poses), ("points3D", rows)):
        (sparse / f"{file}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _keep_the_part(source: Path, destination: Path, reconstruction: Reconstruction) -> None:
    """Drop the room around the mat: most of the splats, and none of the interest."""
    data = source.read_bytes()
    end = data.index(b"end_header\n") + len(b"end_header\n")
    header = data[:end].decode("ascii")
    names = re.findall(r"^property float (\w+)$", header, re.MULTILINE)
    if "format binary_little_endian" not in header or len(names) != header.count("\nproperty "):
        raise RuntimeError("unexpected splat file layout")
    splats = np.frombuffer(data[end:], dtype=[(name, "<f4") for name in names])
    mat = reconstruction.views.mat
    x, y, z = (splats[axis] * MM_PER_UNIT for axis in "xyz")
    keep = (x > 0) & (x < mat.width_mm) & (y < 0) & (y > -mat.height_mm) & (z > -8) & (z < 300)
    kept = splats[keep]
    header = re.sub(r"element vertex \d+", f"element vertex {len(kept)}", header)
    destination.write_bytes(header.encode("ascii") + kept.tobytes())
