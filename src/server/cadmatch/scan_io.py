"""Scan loading and unit handling."""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import open3d as o3d

from cadmatch.config import UNIT_TO_MM, InspectionConfig
from cadmatch.errors import InspectionError

MESH_SUFFIXES = {".obj", ".stl", ".glb", ".gltf", ".off"}
CLOUD_SUFFIXES = {".xyz", ".xyzn", ".xyzrgb", ".pcd", ".pts"}
SCAN_SUFFIXES = {".ply"} | MESH_SUFFIXES | CLOUD_SUFFIXES
MIN_POINTS = 500


@dataclass(frozen=True)
class Scan:
    """A scan in millimetres."""

    points: np.ndarray  # (N, 3) float64
    # Unit outward normals (N, 3), or None when the file has none to trust.
    normals: np.ndarray | None
    units: str
    units_were_guessed: bool


def load_scan(path: Path, cad_diagonal_mm: float, config: InspectionConfig) -> Scan:
    """Load a point cloud or mesh and bring it to millimetres."""
    points, normals = _read(path, config)
    finite = np.isfinite(points).all(axis=1)
    points = points[finite]
    normals = normals[finite] if normals is not None else None
    if len(points) < MIN_POINTS:
        raise InspectionError(
            "scan_too_small",
            f"The scan has only {len(points)} valid points; at least {MIN_POINTS} are needed.",
        )

    units, guessed = config.scan_units, False
    if units == "auto":
        declared = _declared_units(path)
        guessed = declared is None
        units = declared or guess_units(points, cad_diagonal_mm)
    return Scan(points * UNIT_TO_MM[units], normals, units, guessed)


def guess_units(points: np.ndarray, cad_diagonal_mm: float) -> str:
    """Pick the unit that makes the scan a plausible view of a part this big.

    A scan always holds most of the part and sometimes the table around it, so
    it should measure between about one and a few tens of part diagonals.
    """
    low, high = np.percentile(points, [1, 99], axis=0)
    extent = float(np.linalg.norm(high - low))
    # Metres and millimetres cover nearly every scanner; the rest are fallbacks.
    for units in ("mm", "m", "cm", "in"):
        ratio = extent * UNIT_TO_MM[units] / cad_diagonal_mm
        if 0.5 <= ratio <= 40:
            return units
    raise InspectionError(
        "scan_wrong_size",
        "In no common unit does the scan have a size compatible with the CAD model. "
        "Check that the right STEP file was selected.",
    )


def _read(path: Path, config: InspectionConfig) -> tuple[np.ndarray, np.ndarray | None]:
    suffix = path.suffix.lower()
    if suffix not in SCAN_SUFFIXES:
        supported = ", ".join(sorted(SCAN_SUFFIXES))
        raise InspectionError(
            "scan_unsupported", f"Unsupported scan format {suffix!r}. Use one of: {supported}."
        )
    if suffix in MESH_SUFFIXES or (suffix == ".ply" and _ply_has_faces(path)):
        mesh = o3d.io.read_triangle_mesh(str(path))
        if len(mesh.triangles) > 0:
            return _sample_mesh(mesh, config)
    cloud = o3d.io.read_point_cloud(str(path))
    normals = np.asarray(cloud.normals) if cloud.has_normals() else None
    if normals is not None:
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = normals / lengths if (lengths > 1e-6).all() else None
    return np.asarray(cloud.points).copy(), normals


def _sample_mesh(
    mesh: o3d.geometry.TriangleMesh, config: InspectionConfig
) -> tuple[np.ndarray, np.ndarray]:
    """Vertices alone would skip flat areas, where meshes have few of them."""
    mesh.compute_triangle_normals()
    o3d.utility.random.seed(config.seed)
    cloud = mesh.sample_points_uniformly(config.max_scan_points // 2, use_triangle_normal=True)
    return np.asarray(cloud.points).copy(), np.asarray(cloud.normals).copy()


def _ply_header(path: Path) -> str:
    with path.open("rb") as file:
        head = file.read(8192)
    return head.split(b"end_header")[0].decode("ascii", errors="replace")


def _ply_has_faces(path: Path) -> bool:
    match = re.search(r"element\s+face\s+(\d+)", _ply_header(path))
    return match is not None and int(match.group(1)) > 0


def _declared_units(path: Path) -> str | None:
    """The mobile app writes ``comment units m`` in the PLY header."""
    if path.suffix.lower() != ".ply":
        return None
    match = re.search(r"comment\s+units\s+(\w+)", _ply_header(path))
    if match and match.group(1) in UNIT_TO_MM:
        return match.group(1)
    return None
