"""STEP model loading: triangles for distances, faces for feature measurement."""

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal

import cadquery as cq
import numpy as np
import open3d as o3d
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location

from cadmatch.errors import InspectionError

FeatureKind = Literal["plane", "hole", "boss"]


@dataclass(frozen=True)
class CadFeature:
    """A nominal plane or cylinder, possibly spread over several CAD faces."""

    name: str
    kind: FeatureKind
    face_ids: tuple[int, ...]
    area_mm2: float
    # Plane: outward normal. Cylinder: axis direction. Always unit length.
    direction: np.ndarray  # (3,)
    point: np.ndarray  # (3,) on the plane, or mid-length on the cylinder axis
    diameter_mm: float | None = None
    length_mm: float | None = None


@dataclass(frozen=True)
class CadModel:
    """Triangulated STEP model in millimetres that remembers its CAD faces."""

    vertices: np.ndarray  # (V, 3) float64
    triangles: np.ndarray  # (T, 3) int32, outward oriented
    triangle_face: np.ndarray  # (T,) int32, index of the CAD face
    features: tuple[CadFeature, ...]

    @cached_property
    def size_mm(self) -> np.ndarray:
        return self.vertices.max(axis=0) - self.vertices.min(axis=0)

    @cached_property
    def diagonal_mm(self) -> float:
        return float(np.linalg.norm(self.size_mm))

    @cached_property
    def triangle_normals(self) -> np.ndarray:
        """Unit outward normals, (T, 3)."""
        cross = self._triangle_cross
        length = np.linalg.norm(cross, axis=1, keepdims=True)
        return cross / np.maximum(length, 1e-12)

    @cached_property
    def triangle_areas(self) -> np.ndarray:
        return 0.5 * np.linalg.norm(self._triangle_cross, axis=1)

    @cached_property
    def area_mm2(self) -> float:
        return float(self.triangle_areas.sum())

    @cached_property
    def _triangle_cross(self) -> np.ndarray:
        a, b, c = (self.vertices[self.triangles[:, i]] for i in range(3))
        return np.cross(b - a, c - a)

    @cached_property
    def scene(self) -> o3d.t.geometry.RaycastingScene:
        """Exact closest-point and inside/outside queries against the surface."""
        scene = o3d.t.geometry.RaycastingScene()
        scene.add_triangles(
            o3d.core.Tensor(self.vertices.astype(np.float32)),
            o3d.core.Tensor(self.triangles.astype(np.uint32)),
        )
        return scene

    def closest(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Closest surface point (N, 3) and its triangle index (N,)."""
        query = o3d.core.Tensor(points.astype(np.float32))
        answer = self.scene.compute_closest_points(query)
        return (
            answer["points"].numpy().astype(np.float64),
            answer["primitive_ids"].numpy().astype(np.int64),
        )

    def signed_distance(self, points: np.ndarray) -> np.ndarray:
        """Distance to the surface: positive outside the part, negative inside."""
        query = o3d.core.Tensor(points.astype(np.float32))
        # Several rays vote, so one ray grazing an edge cannot flip the sign.
        return self.scene.compute_signed_distance(query, nsamples=5).numpy().astype(np.float64)

    def sample(self, count: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Area-uniform surface samples: points (N, 3), normals (N, 3), triangle ids (N,)."""
        rng = np.random.default_rng(seed)
        cumulative = np.cumsum(self.triangle_areas)
        # Stratified along cumulative area: even coverage without clumps.
        picks = (np.arange(count) + rng.random(count)) / count * cumulative[-1]
        ids = np.minimum(np.searchsorted(cumulative, picks), len(cumulative) - 1)
        root, v = np.sqrt(rng.random(count)), rng.random(count)
        weights = np.stack([1 - root, root * (1 - v), root * v], axis=1)
        corners = self.vertices[self.triangles[ids]]  # (N, 3, 3)
        points = np.einsum("ni,nij->nj", weights, corners)
        return points, self.triangle_normals[ids], ids


def load_step(path: Path) -> CadModel:
    """Read a STEP file. The reader converts whatever unit it declares to mm."""
    try:
        shape = cq.importers.importStep(str(path)).combine().val()
    except Exception as error:
        raise InspectionError(
            "cad_unreadable", f"The CAD file could not be read as STEP: {error}"
        ) from error
    return build_cad_model(shape)


def build_cad_model(shape: cq.Shape) -> CadModel:
    """Triangulate a CAD shape, keeping the link from triangles to CAD faces."""
    faces = shape.Faces()
    if not faces:
        raise InspectionError("cad_empty", "The STEP file contains no surfaces.")
    diagonal = shape.BoundingBox().DiagonalLength
    # A chord error of 1/5000 of the part stays far below any scanner's noise.
    BRepMesh_IncrementalMesh(shape.wrapped, max(diagonal / 5000, 0.005), False, 0.15, True)

    vertices: list[np.ndarray] = []
    triangles: list[np.ndarray] = []
    owners: list[np.ndarray] = []
    offset = 0
    for face_id, face in enumerate(faces):
        face_vertices, face_triangles = _triangulate(face)
        if len(face_triangles) == 0:
            continue
        vertices.append(face_vertices)
        triangles.append(face_triangles + offset)
        owners.append(np.full(len(face_triangles), face_id, dtype=np.int32))
        offset += len(face_vertices)
    if not vertices:
        raise InspectionError("cad_empty", "The STEP file could not be triangulated.")
    return CadModel(
        vertices=np.concatenate(vertices),
        triangles=np.concatenate(triangles).astype(np.int32),
        triangle_face=np.concatenate(owners),
        features=_extract_features(faces),
    )


def _triangulate(face: cq.Face) -> tuple[np.ndarray, np.ndarray]:
    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
    if mesh is None:
        return np.empty((0, 3)), np.empty((0, 3), dtype=np.int64)
    transform = location.Transformation()
    points = (mesh.Node(i + 1).Transformed(transform) for i in range(mesh.NbNodes()))
    vertices = np.array([(p.X(), p.Y(), p.Z()) for p in points])
    triangles = np.array([mesh.Triangle(i + 1).Get() for i in range(mesh.NbTriangles())]) - 1
    if face.wrapped.Orientation() == TopAbs_REVERSED:
        triangles = triangles[:, ::-1]
    return vertices, triangles


@dataclass
class _Cylinder:
    axis: np.ndarray
    point: np.ndarray
    radius: float
    hole: bool
    faces: list[int]
    area: float
    span: tuple[float, float]  # along the axis, measured from `point`


def _extract_features(faces: list[cq.Face]) -> tuple[CadFeature, ...]:
    planes: list[tuple[int, cq.Face]] = []
    cylinders: list[_Cylinder] = []
    for face_id, face in enumerate(faces):
        kind = face.geomType()
        if kind == "PLANE":
            planes.append((face_id, face))
        elif kind == "CYLINDER":
            _merge_cylinder(cylinders, _read_cylinder(face_id, face))

    features: list[CadFeature] = []
    # Largest first, so names stay meaningful when a report shows only the top ones.
    for index, (face_id, face) in enumerate(sorted(planes, key=lambda p: -p[1].Area()), 1):
        normal, centre = face.normalAt(), face.Center()
        features.append(
            CadFeature(
                name=f"Plane {index}",
                kind="plane",
                face_ids=(face_id,),
                area_mm2=float(face.Area()),
                direction=np.array(normal.toTuple()),
                point=np.array(centre.toTuple()),
            )
        )
    # A rounded edge is a cylinder too, but it wraps a small angle: not a feature.
    full = [c for c in cylinders if _wrap_angle(c) > np.pi * 0.95]
    for hole, label in ((True, "Hole"), (False, "Boss")):
        group = sorted((c for c in full if c.hole is hole), key=lambda c: -c.radius)
        for index, cylinder in enumerate(group, 1):
            low, high = cylinder.span
            features.append(
                CadFeature(
                    name=f"{label} {index}",
                    kind="hole" if hole else "boss",
                    face_ids=tuple(cylinder.faces),
                    area_mm2=cylinder.area,
                    direction=cylinder.axis,
                    point=cylinder.point + cylinder.axis * (low + high) / 2,
                    diameter_mm=2 * cylinder.radius,
                    length_mm=high - low,
                )
            )
    return tuple(features)


def _read_cylinder(face_id: int, face: cq.Face) -> _Cylinder:
    surface = BRepAdaptor_Surface(face.wrapped)
    cylinder = surface.Cylinder()
    location, direction = cylinder.Axis().Location(), cylinder.Axis().Direction()
    axis = np.array([direction.X(), direction.Y(), direction.Z()])
    point = np.array([location.X(), location.Y(), location.Z()])
    vertices, triangles = _triangulate(face)
    along = (vertices - point) @ axis
    # The outward normal of a hole wall points at the axis; a boss points away.
    corners = vertices[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    centres = corners.mean(axis=1) - point
    radial = centres - np.outer(centres @ axis, axis)
    return _Cylinder(
        axis=axis,
        point=point,
        radius=float(cylinder.Radius()),
        hole=float(np.einsum("ij,ij->", normals, radial)) < 0,
        faces=[face_id],
        area=float(face.Area()),
        span=(float(along.min()), float(along.max())),
    )


def _merge_cylinder(known: list[_Cylinder], new: _Cylinder) -> None:
    """CAD kernels often split one hole into halves: fold them back together."""
    for other in known:
        parallel = abs(float(other.axis @ new.axis)) > 1 - 1e-6
        same_size = abs(other.radius - new.radius) < 1e-4 * max(other.radius, 1.0)
        between = new.point - other.point
        gap = np.linalg.norm(between - (between @ other.axis) * other.axis)
        if not (parallel and same_size and gap < 1e-3 and other.hole == new.hole):
            continue
        shift = float(between @ other.axis)
        flip = 1.0 if other.axis @ new.axis > 0 else -1.0
        ends = sorted(shift + flip * end for end in new.span)
        # Coaxial holes on opposite walls of a part are separate features.
        if ends[0] > other.span[1] + 0.01 or ends[1] < other.span[0] - 0.01:
            continue
        other.faces.extend(new.faces)
        other.area += new.area
        other.span = (min(other.span[0], ends[0]), max(other.span[1], ends[1]))
        return
    known.append(new)


def _wrap_angle(cylinder: _Cylinder) -> float:
    length = max(cylinder.span[1] - cylinder.span[0], 1e-9)
    return cylinder.area / (cylinder.radius * length)
