"""Measure how far the aligned scan is from the CAD surface, and how surely.

Raw point distances mix manufacturing errors with scanner noise. Following the
idea of M3C2 (Lague et al., 2013), the CAD surface is covered with measuring
spots; each spot averages the scan points around it and gets its own
uncertainty. A spot is out of tolerance only when noise cannot explain it.
"""

from dataclasses import dataclass

import numpy as np
import open3d as o3d
from scipy.spatial import cKDTree

from cadmatch.cad import CadModel
from cadmatch.config import InspectionConfig
from cadmatch.registration import Registration, apply
from cadmatch.segmentation import IsolatedPart

MIN_POINTS_PER_SPOT = 5
MAX_POINTS_PER_SPOT = 48

# Spot states. The two "sure" states already include the uncertainty.
NOT_SEEN, IN_TOLERANCE, UNCERTAIN, OUT_OF_TOLERANCE = 0, 1, 2, 3


@dataclass(frozen=True)
class PointDeviations:
    """Every scan point of the part, in CAD coordinates."""

    points: np.ndarray  # (N, 3)
    normals: np.ndarray  # (N, 3)
    signed_mm: np.ndarray  # (N,) positive = extra material
    foot: np.ndarray  # (N, 3) matching point on the CAD surface
    triangle: np.ndarray  # (N,) CAD triangle that holds the foot
    # False when no CAD surface nearby faces the way this point does.
    matched: np.ndarray  # (N,) bool


@dataclass(frozen=True)
class SurfaceDeviations:
    """Measuring spots spread evenly on the CAD surface."""

    points: np.ndarray  # (S, 3)
    normals: np.ndarray  # (S, 3)
    triangle: np.ndarray  # (S,)
    deviation_mm: np.ndarray  # (S,) NaN where not seen
    uncertainty_mm: np.ndarray  # (S,) 95 %, NaN where not seen
    state: np.ndarray  # (S,) one of the constants above
    # Scanners round sharp edges, so spots next to one are shown but not judged,
    # unless they are off by more than any rounding.
    near_edge: np.ndarray  # (S,) bool
    spot_area_mm2: float
    spot_radius_mm: float

    @property
    def seen(self) -> np.ndarray:
        return self.state != NOT_SEEN

    @property
    def judged(self) -> np.ndarray:
        return self.seen & ~self.near_edge


def measure_points(
    part: IsolatedPart, registration: Registration, cad: CadModel
) -> PointDeviations:
    points = apply(registration.transform, part.points)
    normals = part.normals @ registration.transform[:3, :3].T
    signed = cad.signed_distance(points)
    foot, triangle = cad.closest(points)

    def faces_same_way(index: np.ndarray, triangles: np.ndarray) -> np.ndarray:
        agreement = np.einsum("ij,ij->i", normals[index], cad.triangle_normals[triangles])
        # Without a trusted sign, at least the surface must lie along the same plane.
        return (agreement if part.normals_oriented else np.abs(agreement)) > 0.3

    matched = faces_same_way(np.arange(len(points)), triangle)
    # On thin walls the closest surface can be the opposite one. The point's own
    # normal tells which side was seen: look for that surface along the normal.
    # A point lying on a surface but facing away just has a bad normal: skip it.
    wrong = np.flatnonzero(~matched & (np.abs(signed) > 3 * part.noise_mm))
    for direction in (1.0, -1.0):
        if len(wrong) == 0:
            break
        rays = np.hstack([points[wrong], direction * normals[wrong]]).astype(np.float32)
        hit = cad.scene.cast_rays(o3d.core.Tensor(rays))
        distance = hit["t_hit"].numpy().astype(np.float64)
        hit_triangle = hit["primitive_ids"].numpy().astype(np.int64)
        valid = np.isfinite(distance) & (distance < 0.05 * cad.diagonal_mm)
        index = np.flatnonzero(valid)
        index = index[faces_same_way(wrong[index], hit_triangle[index])]
        fixed = wrong[index]
        # Hitting the matching surface forwards means the point is inside the part.
        signed[fixed] = -direction * distance[index]
        foot[fixed] = points[fixed] + direction * distance[index, None] * normals[fixed]
        triangle[fixed] = hit_triangle[index]
        matched[fixed] = True
        wrong = np.setdiff1d(wrong, fixed)
    return PointDeviations(points, normals, signed, foot, triangle, matched)


def measure_surface(
    scan: PointDeviations, part: IsolatedPart, cad: CadModel, config: InspectionConfig
) -> SurfaceDeviations:
    points, normals, triangle = cad.sample(config.surface_samples, config.seed)
    spot_area = cad.area_mm2 / len(points)
    # At 3.2 spacings about 8 points fall in a spot, so chance leaves no gaps.
    radius = max(3.2 * part.spacing_mm, 1.2 * np.sqrt(spot_area / np.pi), 2.0 * part.noise_mm)

    use = np.flatnonzero(scan.matched)
    signed, foot_normal = scan.signed_mm[use], cad.triangle_normals[scan.triangle[use]]
    distance, index = cKDTree(scan.foot[use]).query(
        points, k=MAX_POINTS_PER_SPOT, distance_upper_bound=radius, workers=-1
    )
    found = np.isfinite(distance)
    safe = np.where(found, index, 0)
    # Do not average across an edge: only points on a surface facing the same way.
    found &= np.einsum("skj,sj->sk", foot_normal[safe], normals) > 0.8
    count = found.sum(axis=1)
    seen = count >= MIN_POINTS_PER_SPOT

    values = np.where(found, signed[safe], np.nan)
    deviation = np.full(len(points), np.nan)
    uncertainty = np.full(len(points), np.nan)
    deviation[seen] = np.nanmedian(values[seen], axis=1)
    spread = 1.4826 * np.nanmedian(np.abs(values[seen] - deviation[seen, None]), axis=1)
    # 1.2533 is the efficiency of the median compared with the mean.
    random_error = 1.96 * 1.2533 * spread / np.sqrt(count[seen])
    uncertainty[seen] = np.hypot(random_error, config.accuracy_mm)

    state = np.full(len(points), NOT_SEEN, dtype=np.int8)
    size = np.abs(deviation[seen])
    state[seen] = np.select(
        [
            size - uncertainty[seen] > config.tolerance_mm,
            size + uncertainty[seen] <= config.tolerance_mm,
        ],
        [OUT_OF_TOLERANCE, IN_TOLERANCE],
        UNCERTAIN,
    )
    margin = max(1.5 * radius, 0.005 * cad.diagonal_mm)
    near_edge = distance_to_sharp_edges(points, cad) < margin
    with np.errstate(invalid="ignore"):
        near_edge &= ~(np.abs(deviation) - uncertainty > config.tolerance_mm + margin)
    return SurfaceDeviations(
        points=points,
        normals=normals,
        triangle=triangle,
        deviation_mm=deviation,
        uncertainty_mm=uncertainty,
        state=state,
        near_edge=near_edge,
        spot_area_mm2=spot_area,
        spot_radius_mm=float(radius),
    )


def overall_size_error(surface: SurfaceDeviations) -> float:
    """How much bigger the whole part is than the CAD model, as a fraction.

    A uniform error points to the scale of the scan, or to shrinkage of the
    material, and not to a local defect. Returns 0 when growth does not explain
    at least half of the deviations.
    """
    use = surface.judged
    if use.sum() < 100:
        return 0.0
    points, normals = surface.points[use], surface.normals[use]
    # Unknowns: growth about the centre, plus the shift the alignment may have absorbed.
    design = np.column_stack(
        [np.einsum("ij,ij->i", points - points.mean(axis=0), normals), normals]
    )
    deviation = surface.deviation_mm[use]
    keep = np.ones(len(deviation), dtype=bool)
    for _ in range(5):
        solution, *_ = np.linalg.lstsq(design[keep], deviation[keep], rcond=None)
        residual = np.abs(deviation - design @ solution)
        keep = residual <= max(3 * 1.4826 * float(np.median(residual[keep])), 1e-6)
    explained = np.median(residual) < 0.5 * np.median(np.abs(deviation))
    return float(solution[0]) if explained else 0.0


def distance_to_sharp_edges(points: np.ndarray, cad: CadModel) -> np.ndarray:
    """Distance (N,) from each point to the nearest edge bent by more than 30 degrees."""
    samples = _sharp_edge_samples(cad)
    if len(samples) == 0:
        return np.full(len(points), np.inf)
    return cKDTree(samples).query(points, workers=-1)[0]


def _sharp_edge_samples(cad: CadModel) -> np.ndarray:
    # Faces do not share vertices: weld them first, or no edge has two sides.
    keys = np.round(cad.vertices / (1e-5 * cad.diagonal_mm)).astype(np.int64)
    _, first, welded = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    triangles = welded.reshape(-1)[cad.triangles]
    edges = np.sort(triangles[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    owner = np.repeat(np.arange(len(triangles)), 3)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    edges, owner = edges[order], owner[order]
    pair = np.flatnonzero((edges[1:] == edges[:-1]).all(axis=1))
    normals = cad.triangle_normals
    bend = np.einsum("ij,ij->i", normals[owner[pair]], normals[owner[pair + 1]])
    sharp = edges[pair[bend < np.cos(np.radians(30))]]
    if len(sharp) == 0:
        return np.empty((0, 3))
    start, end = cad.vertices[first[sharp[:, 0]]], cad.vertices[first[sharp[:, 1]]]
    step = cad.diagonal_mm / 400
    pieces = np.maximum(np.ceil(np.linalg.norm(end - start, axis=1) / step), 1).astype(int)
    return np.concatenate(
        [np.linspace(a, b, n + 1) for a, b, n in zip(start, end, pieces, strict=True)]
    )
