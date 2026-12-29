"""Isolate the part from the table, the walls and the clutter around it."""

from dataclasses import dataclass

import numpy as np
import open3d as o3d
from scipy.spatial import cKDTree

from cadmatch.cad import CadModel
from cadmatch.errors import InspectionError
from cadmatch.scan_io import MIN_POINTS, Scan

# No face of the part can be longer than its diagonal, so a flat patch that is
# must be the table or a wall. Never drop a plane just because it is the
# largest: on a flat part, that would be the part itself.
SUPPORT_TO_PART_RATIO = 1.15
MAX_SUPPORT_PLANES = 4


@dataclass(frozen=True)
class SupportPlane:
    """The surface the part rests on; ``normal`` points towards the part."""

    normal: np.ndarray  # (3,)
    offset: float  # normal @ x + offset == 0

    def height(self, points: np.ndarray) -> np.ndarray:
        return points @ self.normal + self.offset

    def moved(self, transform: np.ndarray) -> "SupportPlane":
        """The same plane after a rigid motion (4, 4)."""
        normal = transform[:3, :3] @ self.normal
        return SupportPlane(normal, self.offset - float(normal @ transform[:3, 3]))


@dataclass(frozen=True)
class IsolatedPart:
    points: np.ndarray  # (N, 3) mm
    normals: np.ndarray  # (N, 3) unit
    # False when the normals were estimated here, so their sign means nothing.
    normals_oriented: bool
    support: SupportPlane | None
    noise_mm: float
    spacing_mm: float


def isolate_part(scan: Scan, cad: CadModel, max_points: int, seed: int) -> IsolatedPart:
    """Find the part on a thinned scan, then take its points from the full one."""
    thinned = scan.points[_thin_out(len(scan.points), max_points, seed)]
    thinned = thinned[_without_outliers(thinned)]
    noise = _estimate_noise(thinned, seed)
    clearance = max(4 * noise, 0.004 * cad.diagonal_mm)

    planes: list[SupportPlane] = []
    while len(planes) < MAX_SUPPORT_PLANES:
        plane = _find_support(thinned, cad.diagonal_mm, noise, seed)
        if plane is None:
            break
        thinned = thinned[plane.height(thinned) > clearance]
        if len(thinned) < 50:
            raise InspectionError(
                "part_not_found",
                "Only a flat surface was found in the scan. Move closer to the part and "
                "make sure it was captured from above and from the sides.",
            )
        planes.append(plane)

    keep = _near(scan.points, _part_skeleton(thinned, cad), cad.diagonal_mm / 40)
    for plane in planes:
        keep = keep[plane.height(scan.points[keep]) > clearance]
    keep = keep[_thin_out(len(keep), max_points, seed)]
    if len(keep) >= MIN_POINTS:
        keep = keep[_without_outliers(scan.points[keep])]
    if len(keep) < MIN_POINTS:
        raise InspectionError(
            "part_not_found",
            f"Only {len(keep)} points belong to the part. Scan longer and closer.",
        )

    points = scan.points[keep]
    noise, spacing = _estimate_noise(points, seed), _spacing(points)
    normals = scan.normals[keep] if scan.normals is not None else None
    if normals is None or noise > spacing:
        # Normals computed on noisy neighbours are useless one by one: smooth
        # them, but keep the side of the surface they were seen from.
        smooth = _estimate_normals(points, max(4 * spacing, 4 * noise))
        if normals is not None:
            _, index = cKDTree(points).query(points, k=min(40, len(points)), workers=-1)
            seen_from = normals[index].sum(axis=1)
            smooth *= np.where(np.einsum("ij,ij->i", smooth, seen_from) < 0, -1, 1)[:, None]
        normals = smooth
    support = planes[0] if planes else None
    return IsolatedPart(points, normals, scan.normals is not None, support, noise, spacing)


def _thin_out(count: int, limit: int, seed: int) -> np.ndarray:
    if count <= limit:
        return np.arange(count)
    return np.sort(np.random.default_rng(seed).choice(count, limit, replace=False))


def _near(points: np.ndarray, skeleton: np.ndarray, reach: float) -> np.ndarray:
    """Indices of the points within ``reach`` of the skeleton."""
    low, high = skeleton.min(axis=0) - reach, skeleton.max(axis=0) + reach
    inside = np.flatnonzero(((points >= low) & (points <= high)).all(axis=1))
    distance, _ = cKDTree(skeleton).query(points[inside], distance_upper_bound=reach, workers=-1)
    return inside[np.isfinite(distance)]


def _cloud(points: np.ndarray) -> o3d.geometry.PointCloud:
    return o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))


def _without_outliers(points: np.ndarray) -> np.ndarray:
    _, keep = _cloud(points).remove_statistical_outlier(nb_neighbors=20, std_ratio=3.0)
    return np.asarray(keep)


def _spacing(points: np.ndarray) -> float:
    tree = cKDTree(points)
    probe = points[:: max(1, len(points) // 5000)]
    return float(np.median(tree.query(probe, k=2)[0][:, 1]))


def _estimate_noise(points: np.ndarray, seed: int) -> float:
    """Typical scatter around the local surface: median residual of small plane fits.

    Patches must be small, or on a thin plate they would mix its two sides. But in a
    dense and noisy cloud a small patch is a ball that shows no surface at all: when
    that happens, look wider.
    """
    rng = np.random.default_rng(seed)
    probe = points[rng.choice(len(points), min(2000, len(points)), replace=False)]
    tree = cKDTree(points)
    for neighbours in (12, 40):
        _, index = tree.query(probe, k=min(neighbours, len(points)), workers=-1)
        patches = points[index]  # (P, neighbours, 3)
        centred = patches - patches.mean(axis=1, keepdims=True)
        # The smallest singular value measures the spread across the fitted plane.
        spread = np.linalg.svd(centred, compute_uv=False)
        if np.median(spread[:, 2] / np.maximum(spread[:, 1], 1e-12)) < 0.25:
            break
    return float(np.median(spread[:, 2]) / np.sqrt(patches.shape[1]))


def _find_support(
    points: np.ndarray, part_diagonal: float, noise: float, seed: int
) -> SupportPlane | None:
    voxel = part_diagonal / 60
    coarse = np.asarray(_cloud(points).voxel_down_sample(voxel).points)
    if len(coarse) < 50:
        return None
    threshold = max(3 * noise, part_diagonal * 0.006)
    o3d.utility.random.seed(seed)
    model, inliers = _cloud(coarse).segment_plane(threshold, ransac_n=3, num_iterations=3000)
    if len(inliers) < 30:
        return None
    normal, offset = np.asarray(model[:3]), float(model[3])
    offset /= np.linalg.norm(normal)
    normal = normal / np.linalg.norm(normal)

    # Other objects can line up with a face of the part by chance: only one
    # unbroken patch may count as a table or a wall.
    flat = _largest_patch(coarse[inliers], 3.5 * voxel)
    in_plane = flat - np.outer(flat @ normal + offset, normal)
    centred = in_plane - np.median(in_plane, axis=0)
    # 97th percentile radius: a few stray coplanar points must not count as extent.
    reach = 2 * float(np.percentile(np.linalg.norm(centred, axis=1), 97))
    if reach < SUPPORT_TO_PART_RATIO * part_diagonal:
        return None

    # The part stands on the side where the remaining points are.
    height = coarse @ normal + offset
    if (height < -threshold).sum() > (height > threshold).sum():
        normal, offset = -normal, -offset
    plane = SupportPlane(normal, offset)
    return _refine_plane(points, plane, threshold)


def _largest_patch(points: np.ndarray, gap: float) -> np.ndarray:
    labels = np.asarray(_cloud(points).cluster_dbscan(eps=gap, min_points=3))
    if labels.max(initial=-1) < 0:
        return points
    return points[labels == np.bincount(labels[labels >= 0]).argmax()]


def _refine_plane(points: np.ndarray, plane: SupportPlane, threshold: float) -> SupportPlane:
    near = points[np.abs(plane.height(points)) < threshold]
    centre = near.mean(axis=0)
    _, _, axes = np.linalg.svd((near - centre)[:: max(1, len(near) // 20000)], full_matrices=False)
    normal = axes[2] if axes[2] @ plane.normal > 0 else -axes[2]
    return SupportPlane(normal, float(-normal @ centre))


def _part_skeleton(points: np.ndarray, cad: CadModel) -> np.ndarray:
    """Coarse points of the connected blob whose size best matches the CAD model."""
    voxel = cad.diagonal_mm / 80
    coarse = np.asarray(_cloud(points).voxel_down_sample(voxel).points)
    labels = np.asarray(_cloud(coarse).cluster_dbscan(eps=3.5 * voxel, min_points=4))
    if labels.max(initial=-1) < 0:
        return coarse

    clusters = [coarse[labels == label] for label in range(labels.max() + 1)]
    best = max(clusters, key=lambda c: _cluster_score(c, cad))
    # Occlusions can split one part in pieces: take back close pieces that still fit.
    chosen = best
    for other in sorted(clusters, key=len, reverse=True):
        if other is best or len(other) < 0.01 * len(best):
            continue
        gap = cKDTree(chosen).query(other)[0].min()
        merged = np.vstack([chosen, other])
        if gap < 0.12 * cad.diagonal_mm and _diameter(merged) < 1.08 * cad.diagonal_mm:
            chosen = merged
    return chosen


def _cluster_score(cluster: np.ndarray, cad: CadModel) -> float:
    """More surface is better, unless the blob is larger than the part can be."""
    oversize = max(0.0, _diameter(cluster) / cad.diagonal_mm - 1.1)
    return len(cluster) * float(np.exp(-8 * oversize))


def _diameter(points: np.ndarray) -> float:
    """Bounding-box diagonal in the principal frame."""
    centred = points - points.mean(axis=0)
    _, _, axes = np.linalg.svd(centred, full_matrices=False)
    local = centred @ axes.T
    return float(np.linalg.norm(local.max(axis=0) - local.min(axis=0)))


def _estimate_normals(points: np.ndarray, radius: float) -> np.ndarray:
    cloud = _cloud(points)
    cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=40))
    return np.asarray(cloud.normals).copy()
