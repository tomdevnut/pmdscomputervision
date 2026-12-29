"""Files written for people and for the viewers."""

import json
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from cadmatch.cad import CadModel
from cadmatch.deviation import SurfaceDeviations
from cadmatch.palette import deviation_rgb
from cadmatch.pipeline import InspectionResult

SCAN_HEATMAP = "scan_heatmap.ply"
CAD_HEATMAP = "cad_heatmap.ply"
SUMMARY = "summary.json"
REPORT = "report.html"

MAX_HEATMAP_POINTS = 150_000


def write_all(result: InspectionResult, folder: Path, title: str) -> None:
    # Imported here: rendering is the slow part and the library works without it.
    from cadmatch.report import write_report

    folder.mkdir(parents=True, exist_ok=True)
    write_scan_heatmap(result, folder / SCAN_HEATMAP)
    write_cad_heatmap(result, folder / CAD_HEATMAP)
    (folder / SUMMARY).write_text(json.dumps(result.summary(), indent=2, allow_nan=False))
    write_report(result, folder / REPORT, title)


def write_scan_heatmap(result: InspectionResult, path: Path) -> None:
    """The scan laid on the CAD, coloured by deviation. Plain PLY viewers can open it."""
    use = np.flatnonzero(result.scan.matched)
    if len(use) > MAX_HEATMAP_POINTS:
        use = np.random.default_rng(0).choice(use, MAX_HEATMAP_POINTS, replace=False)
    _write_ply(
        path,
        result.scan.points[use],
        result.scan.signed_mm[use],
        result.config.tolerance_mm,
        faces=None,
    )


def write_cad_heatmap(result: InspectionResult, path: Path) -> None:
    """The CAD surface, finely divided and coloured by the deviation measured there."""
    vertices, faces, owner = subdivide(result.cad, result.cad.diagonal_mm / 90)
    deviation = interpolate(
        result.surface, vertices, result.cad.triangle_normals[owner_of_vertices(faces, owner)]
    )
    _write_ply(path, vertices, deviation, result.config.tolerance_mm, faces)


def owner_of_vertices(faces: np.ndarray, owner: np.ndarray) -> np.ndarray:
    result = np.zeros(faces.max() + 1, dtype=np.int64)
    result[faces.reshape(-1)] = np.repeat(owner, 3)
    return result


def interpolate(surface: SurfaceDeviations, points: np.ndarray, normals: np.ndarray) -> np.ndarray:
    """Deviation (N,) at arbitrary CAD points; NaN where the scan saw nothing."""
    reach = 2.5 * np.sqrt(surface.spot_area_mm2)
    distance, index = cKDTree(surface.points).query(
        points, k=12, distance_upper_bound=reach, workers=-1
    )
    found = np.isfinite(distance)
    index = np.where(found, index, 0)
    found &= np.einsum("nkj,nj->nk", surface.normals[index], normals) > 0.7
    weight = np.where(found, 1.0 / (distance + 0.05 * reach) ** 2, 0.0)
    seen = surface.seen[index]
    measured = np.where(seen, weight, 0.0)
    total, known = weight.sum(axis=1), measured.sum(axis=1)
    value = (measured * np.nan_to_num(surface.deviation_mm[index])).sum(axis=1)
    # Paint a point only if most of its neighbourhood was really measured.
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where((known > 0.5 * total) & (known > 0), value / known, np.nan)


def subdivide(cad: CadModel, longest: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Split triangles until no edge exceeds ``longest``.

    Returns vertices, faces and, for each face, the CAD triangle it comes from.
    Triangles are cut in two across their longest edge.
    """
    corners = cad.vertices[cad.triangles]  # (T, 3, 3)
    owner = np.arange(len(corners))
    done_corners, done_owner = [], []
    while len(corners):
        edges = np.linalg.norm(np.roll(corners, -1, axis=1) - corners, axis=2)
        long = edges.max(axis=1) > longest
        done_corners.append(corners[~long])
        done_owner.append(owner[~long])
        corners, owner, edges = corners[long], owner[long], edges[long]
        # Rotate each triangle so that its longest edge is a-b.
        shift = (edges.argmax(axis=1)[:, None] + np.arange(3)) % 3
        corners = np.take_along_axis(corners, shift[:, :, None], axis=1)
        a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
        middle = (a + b) / 2
        corners = np.concatenate(
            [np.stack([a, middle, c], axis=1), np.stack([middle, b, c], axis=1)]
        )
        owner = np.concatenate([owner, owner])
    corners, owner = np.concatenate(done_corners), np.concatenate(done_owner)
    # Share vertices inside a CAD face, but keep faces apart to have crisp edges.
    face = np.repeat(cad.triangle_face[owner], 3)
    keys = np.round(corners.reshape(-1, 3) / (1e-6 * cad.diagonal_mm)).astype(np.int64)
    _, first, inverse = np.unique(
        np.column_stack([face, keys]), axis=0, return_index=True, return_inverse=True
    )
    return corners.reshape(-1, 3)[first], inverse.reshape(-1, 3).astype(np.int32), owner


def _write_ply(
    path: Path,
    points: np.ndarray,
    deviation: np.ndarray,
    tolerance_mm: float,
    faces: np.ndarray | None,
) -> None:
    layout = [("position", "<f4", 3), ("rgb", "u1", 3), ("deviation", "<f4")]
    vertices = np.empty(len(points), dtype=layout)
    vertices["position"] = points
    vertices["rgb"] = deviation_rgb(deviation, tolerance_mm)
    vertices["deviation"] = deviation
    header = [
        "ply",
        "format binary_little_endian 1.0",
        "comment units mm",
        f"comment tolerance_mm {tolerance_mm:g}",
        f"element vertex {len(points)}",
        *(f"property float {axis}" for axis in "xyz"),
        *(f"property uchar {channel}" for channel in ("red", "green", "blue")),
        "property float deviation",
    ]
    if faces is not None:
        header += [f"element face {len(faces)}", "property list uchar int vertex_indices"]
    with path.open("wb") as file:
        file.write(("\n".join([*header, "end_header"]) + "\n").encode("ascii"))
        file.write(vertices.tobytes())
        if faces is not None:
            rows = np.empty(len(faces), dtype=[("count", "u1"), ("index", "<i4", 3)])
            rows["count"], rows["index"] = 3, faces
            file.write(rows.tobytes())
