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
MAX_MESH_SAMPLES = 3_000_000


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
    suffix = path.suffix.lower()
    if suffix not in SCAN_SUFFIXES:
        supported = ", ".join(sorted(SCAN_SUFFIXES))
        raise InspectionError(
            "scan_unsupported", f"Unsupported scan format {suffix!r}. Use one of: {supported}."
        )
    if suffix == ".ply":
        _check_ply_is_complete(path)
    mesh = _read_mesh(path)
    if mesh is not None:
        units, guessed = _units(path, np.asarray(mesh.vertices), cad_diagonal_mm, config)
        points, normals = _sample_mesh(mesh, UNIT_TO_MM[units], cad_diagonal_mm, config.seed)
        return Scan(points, normals, units, guessed)

    points, normals = _read_cloud(path)
    finite = np.isfinite(points).all(axis=1)
    points = points[finite]
    normals = normals[finite] if normals is not None else None
    if len(points) < MIN_POINTS:
        raise InspectionError(
            "scan_too_small",
            f"The scan has only {len(points)} valid points; at least {MIN_POINTS} are needed.",
        )
    units, guessed = _units(path, points, cad_diagonal_mm, config)
    return Scan(points * UNIT_TO_MM[units], normals, units, guessed)


def _units(
    path: Path, points: np.ndarray, cad_diagonal_mm: float, config: InspectionConfig
) -> tuple[str, bool]:
    """Unit of the file, and whether it had to be guessed."""
    if config.scan_units != "auto":
        return config.scan_units, False
    declared = _declared_units(path)
    if declared is not None:
        return declared, False
    return guess_units(points, cad_diagonal_mm), True


def guess_units(points: np.ndarray, cad_diagonal_mm: float) -> str:
    """Pick the unit that makes the scan a plausible view of a part this big.

    A scan always holds most of the part and sometimes the table around it, so
    it should measure between about one and a few tens of part diagonals.
    """
    low, high = np.percentile(points, [1, 99], axis=0)
    extent = float(np.linalg.norm(high - low))
    ratios = {units: extent * to_mm / cad_diagonal_mm for units, to_mm in UNIT_TO_MM.items()}
    # Metres and millimetres cover nearly every scanner, unless the scene would be
    # so large that another unit explains it better.
    for units, largest in (("mm", 15), ("m", 15), ("cm", 1.7), ("in", 15), ("mm", 40), ("m", 40)):
        if 0.5 <= ratios[units] <= largest:
            return units
    raise InspectionError(
        "scan_wrong_size",
        "In no common unit does the scan have a size compatible with the CAD model. "
        "Check that the right STEP file was selected.",
    )


def _read_mesh(path: Path) -> o3d.geometry.TriangleMesh | None:
    suffix = path.suffix.lower()
    if suffix not in MESH_SUFFIXES and not (suffix == ".ply" and _ply_has_faces(path)):
        return None
    mesh = o3d.io.read_triangle_mesh(str(path))
    return mesh if len(mesh.triangles) > 0 else None


def _read_cloud(path: Path) -> tuple[np.ndarray, np.ndarray | None]:
    cloud = o3d.io.read_point_cloud(str(path))
    normals = np.asarray(cloud.normals) if cloud.has_normals() else None
    if normals is not None:
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        normals = normals / lengths if (lengths > 1e-6).all() else None
    return np.asarray(cloud.points).copy(), normals


def _sample_mesh(
    mesh: o3d.geometry.TriangleMesh, to_mm: float, cad_diagonal_mm: float, seed: int
) -> tuple[np.ndarray, np.ndarray]:
    """Vertices alone would skip flat areas, where meshes have few of them.

    The density follows the size of the part, not of the mesh, because the mesh
    often holds a whole table around it.
    """
    mesh.scale(to_mm, center=(0, 0, 0))
    mesh.compute_triangle_normals()
    wanted = 2 * mesh.get_surface_area() / (cad_diagonal_mm / 300) ** 2
    count = int(np.clip(wanted, 100_000, MAX_MESH_SAMPLES))
    o3d.utility.random.seed(seed)
    cloud = mesh.sample_points_uniformly(count, use_triangle_normal=True)
    return np.asarray(cloud.points).copy(), np.asarray(cloud.normals).copy()


def _ply_header(path: Path) -> str:
    with path.open("rb") as file:
        head = file.read(8192)
    return head.split(b"end_header")[0].decode("ascii", errors="replace")


def _check_ply_is_complete(path: Path) -> None:
    """Open3D reads a file cut short as if the missing points were all at the origin."""
    sizes = {
        "char": 1, "uchar": 1, "int8": 1, "uint8": 1, "short": 2, "ushort": 2, "int16": 2,
        "uint16": 2, "int": 4, "uint": 4, "int32": 4, "uint32": 4, "float": 4, "float32": 4,
        "double": 8, "float64": 8,
    }  # fmt: skip
    header = _ply_header(path)
    needed = len(header) + len("end_header\n")
    count = 0
    for words in (line.split() for line in header.splitlines()):
        if words[:1] == ["element"]:
            count = int(words[2])
        elif words[:2] == ["property", "list"]:
            # Lists vary in length: count the shortest possible one.
            needed += count * sizes.get(words[2], 0)
        elif words[:1] == ["property"]:
            needed += count * sizes.get(words[1], 0)
    if "format ascii" in header:
        needed = 0
        with path.open("rb") as file:
            lines = sum(block.count(b"\n") for block in iter(lambda: file.read(1 << 20), b""))
        elements = re.findall(r"^element\s+\w+\s+(\d+)", header, re.MULTILINE)
        # The last line may lack its newline.
        if lines + 1 < header.count("\n") + 1 + sum(map(int, elements)):
            needed = path.stat().st_size + 1
    if path.stat().st_size < needed:
        raise InspectionError(
            "scan_incomplete",
            "The scan file is incomplete: it was probably cut short while being sent or saved. "
            "Export it again.",
        )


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
