"""The exaggerated model of the 3D viewer. Runs its JavaScript with Node."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

WARP = Path(__file__).parents[1] / "cadmatch/studio/static/warp.js"
SCRIPT = """
import { readFileSync } from 'node:fs';
import { warpField } from './warp.mjs';
const { position, normal, index, deviation } = JSON.parse(readFileSync(0, 'utf8'));
const field = warpField({
  position: Float32Array.from(position), normal: Float32Array.from(normal),
  index: Uint32Array.from(index), deviation: Float32Array.from(deviation, (d) => d ?? NaN),
});
console.log(JSON.stringify([...field]));
"""


def box(cells: int = 8) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A cube whose faces share no vertex, like a tessellated CAD model."""
    grid = np.stack(np.meshgrid(*[np.linspace(0, 1, cells + 1)] * 2, indexing="ij"), -1)
    corner = np.arange((cells + 1) ** 2).reshape(cells + 1, cells + 1)
    a, b, c, d = corner[:-1, :-1], corner[1:, :-1], corner[1:, 1:], corner[:-1, 1:]
    triangles = np.concatenate([np.stack(t, -1).reshape(-1, 3) for t in ((a, b, c), (a, c, d))])
    positions, normals, faces = [], [], []
    for axis in range(3):
        for side in (0.0, 1.0):
            faces.append(triangles + len(positions) * (cells + 1) ** 2)
            positions.append(np.insert(grid.reshape(-1, 2), axis, side, axis=1))
            normals.append(np.tile((2 * side - 1) * np.eye(3)[axis], (len(positions[-1]), 1)))
    return np.concatenate(positions), np.concatenate(normals), np.concatenate(faces)


def warp(tmp_path: Path, positions, normals, faces, deviation) -> np.ndarray:
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs Node")
    shutil.copy(WARP, tmp_path / "warp.mjs")
    (tmp_path / "run.mjs").write_text(SCRIPT)
    data = {
        "position": positions.ravel().tolist(), "normal": normals.ravel().tolist(),
        "index": faces.ravel().tolist(),
        "deviation": [None if np.isnan(d) else d for d in deviation.tolist()],
    }  # fmt: skip
    run = subprocess.run(
        [node, str(tmp_path / "run.mjs")], input=json.dumps(data), capture_output=True, text=True,
        timeout=60, check=True,
    )  # fmt: skip
    return np.array(json.loads(run.stdout)).reshape(-1, 3)


def test_faces_move_by_their_error_and_stay_attached(tmp_path):
    positions, normals, faces = box()
    deviation = np.zeros(len(positions))
    deviation[normals[:, 2] > 0] = 0.3
    deviation[normals[:, 0] > 0] = -0.2
    field = warp(tmp_path, positions, normals, faces, deviation)

    np.testing.assert_allclose((field * normals).sum(1), deviation, atol=0.06)
    _, place = np.unique(positions, axis=0, return_inverse=True)
    for corner in range(place.max() + 1):
        assert np.ptp(field[place.ravel() == corner], axis=0).max() < 1e-6


def test_areas_that_were_not_scanned_follow_their_surroundings(tmp_path):
    positions, normals, faces = box()
    top = normals[:, 2] > 0
    middle = top & (np.abs(positions[:, :2] - 0.5) < 0.2).all(1)
    deviation = np.where(top, 0.3, 0.0)
    deviation[middle] = np.nan
    field = warp(tmp_path, positions, normals, faces, deviation)
    assert middle.sum() == 9
    np.testing.assert_allclose(field[middle, 2], 0.3, atol=0.03)
