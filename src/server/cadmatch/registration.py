"""Find the rigid motion that lays the scan on the CAD model.

There is no initial guess, scans are partial, and parts are often almost
symmetric. So many starting poses are generated from three independent ideas,
ranked cheaply, and only the best ones are refined against the exact surface.
"""

from dataclasses import dataclass
from itertools import permutations, product

import numpy as np
import open3d as o3d
from scipy.spatial import ConvexHull, cKDTree
from scipy.spatial.transform import Rotation

from cadmatch.cad import CadModel
from cadmatch.errors import InspectionError
from cadmatch.segmentation import IsolatedPart

YAW_STEPS = 24
RANSAC_RUNS = 6
# Real scans, defects included, stay above 0.7. Far below, the pose is wrong and
# every number computed from it would be nonsense.
MIN_OVERLAP = 0.65


@dataclass(frozen=True)
class Registration:
    transform: np.ndarray  # (4, 4), scan mm -> CAD mm
    # Robust spread of the residuals on the area that matches the CAD.
    residual_mm: float
    # Share of scan points that ended up on the CAD surface.
    overlap: float
    # Another, clearly different pose fits equally well: the part is symmetric.
    ambiguous: bool


def apply(transform: np.ndarray, points: np.ndarray) -> np.ndarray:
    return points @ transform[:3, :3].T + transform[:3, 3]


def register(part: IsolatedPart, cad: CadModel, seed: int) -> Registration:
    points, normals = _even_subset(part, cad.diagonal_mm / 70, seed)
    solver = _Solver(cad, part.normals_oriented, seed)

    candidates = [
        *_resting_poses(part, points, cad),
        *_box_poses(points, cad),
        *_feature_poses(points, normals, cad, seed),
    ]
    rng = np.random.default_rng(seed)
    probe = rng.choice(len(points), min(400, len(points)), replace=False)
    diagonal = cad.diagonal_mm

    # Funnel: a few cheap steps for everyone, more work for the most promising.
    roughly = [
        solver.refine(pose, points[probe], normals[probe], (0.15 * diagonal, 0.07 * diagonal), 4)
        for pose in candidates
    ]
    roughly = _best(roughly, lambda t: solver.cost(t, points[probe], normals[probe]), 14)
    refined = [
        solver.refine(pose, points, normals, (0.05 * diagonal, 0.015 * diagonal), 25)
        for pose in roughly
    ]
    refined = _best(refined, lambda t: solver.cost(t, points, normals), 3)

    # Below the noise level, more points add time but no information.
    detail = max(diagonal / 250, part.spacing_mm, 1.5 * part.noise_mm)
    dense_points, dense_normals = _even_subset(part, detail, seed)
    finals = [solver.polish(pose, dense_points, dense_normals) for pose in refined]
    costs = [solver.cost(pose, dense_points, dense_normals) for pose, _, _ in finals]
    order = np.argsort(costs)
    transform, residual, overlap = finals[order[0]]
    if overlap < MIN_OVERLAP:
        raise InspectionError(
            "registration_failed",
            "The scan could not be aligned with the CAD model. Check that the right STEP file "
            "was selected and scan the part from more sides.",
        )
    ambiguous = any(
        costs[i] < costs[order[0]] * 1.05 + 1e-3
        and _pose_gap(finals[i][0], transform, cad) > 0.05 * diagonal
        for i in order[1:]
    )
    return Registration(transform, residual, overlap, ambiguous)


class _Solver:
    """Point-to-plane alignment against the exact CAD surface with robust weights."""

    def __init__(self, cad: CadModel, oriented: bool, seed: int) -> None:
        self.cad = cad
        self.oriented = oriented
        self.samples, self.sample_normals, _ = cad.sample(1500, seed)

    def _match(
        self, transform: np.ndarray, points: np.ndarray, normals: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        moved = apply(transform, points)
        closest, triangle = self.cad.closest(moved)
        surface_normal = self.cad.triangle_normals[triangle]
        agreement = np.einsum("ij,ij->i", normals @ transform[:3, :3].T, surface_normal)
        if not self.oriented:
            agreement = np.abs(agreement)
        return moved, closest, surface_normal, agreement > 0.5

    def cost(self, transform: np.ndarray, points: np.ndarray, normals: np.ndarray) -> float:
        """Lower is better. Mixes how badly the scan fits with how much CAD it explains."""
        cap = 0.03 * self.cad.diagonal_mm
        moved, closest, _, facing = self._match(transform, points, normals)
        distance = np.linalg.norm(moved - closest, axis=1)
        misfit = np.where(facing, np.minimum(distance / cap, 1.0), 1.0).mean()
        reach, _ = cKDTree(moved).query(self.samples, distance_upper_bound=2 * cap)
        return float(misfit - 0.25 * np.isfinite(reach).mean()) + 0.25

    def refine(
        self,
        transform: np.ndarray,
        points: np.ndarray,
        normals: np.ndarray,
        gates: tuple[float, float],
        steps: int,
    ) -> np.ndarray:
        """Iterate while the matching distance shrinks from the first gate to the second."""
        for gate in np.geomspace(*gates, steps):
            transform, _ = self._step(transform, points, normals, float(gate))
        return transform

    def polish(
        self, transform: np.ndarray, points: np.ndarray, normals: np.ndarray
    ) -> tuple[np.ndarray, float, float]:
        """Let the residuals set the gate, so real defects stop pulling the fit."""
        diagonal = self.cad.diagonal_mm
        gate = 0.015 * diagonal
        for _ in range(60):
            moved, closest, surface_normal, facing = self._match(transform, points, normals)
            residual = np.einsum("ij,ij->i", moved - closest, surface_normal)
            near = facing & (np.linalg.norm(moved - closest, axis=1) < gate)
            if near.sum() < 50:
                return transform, float("inf"), 0.0
            sigma = 1.4826 * float(np.median(np.abs(residual[near])))
            gate = float(np.clip(4.685 * sigma, 2e-4 * diagonal, gate))
            transform, change = self._step(transform, points, normals, gate)
            if change < 1e-5 * diagonal:
                break
        moved, closest, _, facing = self._match(transform, points, normals)
        distance = np.linalg.norm(moved - closest, axis=1)
        overlap = float((facing & (distance < max(3 * gate, 0.01 * diagonal))).mean())
        return transform, sigma, overlap

    def _step(
        self, transform: np.ndarray, points: np.ndarray, normals: np.ndarray, gate: float
    ) -> tuple[np.ndarray, float]:
        moved, closest, surface_normal, facing = self._match(transform, points, normals)
        offset = moved - closest
        distance = np.linalg.norm(offset, axis=1)
        use = facing & (distance < gate)
        if use.sum() < 12:
            return transform, 0.0
        weight = (1 - (distance[use] / gate) ** 2) ** 2  # Tukey
        p, n, d = moved[use], surface_normal[use], offset[use]
        # Rotating about the centroid keeps the normal equations well conditioned.
        centre = np.average(p, axis=0, weights=weight)
        lever = p - centre
        rows = np.hstack([np.cross(lever, n), n])  # (M, 6)
        residual = np.einsum("ij,ij->i", d, n)
        weighted = rows * weight[:, None]
        hessian = weighted.T @ rows
        # A light pull towards zero motion fixes directions the scan leaves free,
        # such as sliding along a plate or spinning a cylinder.
        scale = self.cad.diagonal_mm**2
        damping = 1e-6 * weight.sum() * np.diag([scale, scale, scale, 1, 1, 1])
        update = np.linalg.solve(hessian + damping, -weighted.T @ residual)

        rotation = Rotation.from_rotvec(update[:3]).as_matrix()
        motion = np.eye(4)
        motion[:3, :3] = rotation
        motion[:3, 3] = centre - rotation @ centre + update[3:]
        change = float(
            np.linalg.norm(update[3:]) + np.linalg.norm(update[:3]) * self.cad.diagonal_mm
        )
        return motion @ transform, change


def _best(poses: list[np.ndarray], cost, count: int) -> list[np.ndarray]:
    return sorted(poses, key=cost)[:count]


def _even_subset(part: IsolatedPart, voxel: float, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """One random point per voxel: every area of the part weighs the same."""
    order = np.random.default_rng(seed).permutation(len(part.points))
    cells = np.floor(part.points[order] / voxel).astype(np.int64)
    _, first = np.unique(cells, axis=0, return_index=True)
    chosen = order[first]
    return part.points[chosen], part.normals[chosen]


def _pose(rotation: np.ndarray, source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Rotation that also carries the point ``source`` onto ``target``."""
    transform = np.eye(4)
    transform[:3, :3] = rotation
    transform[:3, 3] = target - rotation @ source
    return transform


def _resting_poses(part: IsolatedPart, points: np.ndarray, cad: CadModel) -> list[np.ndarray]:
    """The part lies on the table on one flat side of its convex hull, at some yaw."""
    if part.support is None:
        return []
    hull = ConvexHull(cad.vertices)
    corners = cad.vertices[hull.simplices]
    areas = np.linalg.norm(
        np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1
    )
    sides: list[tuple[np.ndarray, float]] = []
    for normal in np.unique(np.round(hull.equations[:, :3], 2), axis=0):
        unit = normal / np.linalg.norm(normal)
        same = hull.equations[:, :3] @ unit > 0.999
        sides.append((unit, float(areas[same].sum())))
    sides = sorted(sides, key=lambda side: -side[1])[:10]

    up = part.support.normal
    centre = (points.min(axis=0) + points.max(axis=0)) / 2
    middle = (cad.vertices.min(axis=0) + cad.vertices.max(axis=0)) / 2
    foot = centre - part.support.height(centre[None])[0] * up
    poses = []
    for down, _ in sides:
        level = Rotation.align_vectors([-down], [up])[0].as_matrix()
        floor = middle + ((cad.vertices @ down).max() - middle @ down) * down
        for yaw in np.linspace(0, 2 * np.pi, YAW_STEPS, endpoint=False):
            turn = Rotation.from_rotvec(-down * yaw).as_matrix()
            poses.append(_pose(turn @ level, foot, floor))
    return poses


def _box_poses(points: np.ndarray, cad: CadModel) -> list[np.ndarray]:
    """Match the principal boxes in all 24 orientations a box can take."""
    scan_axes, scan_centre = _principal_box(points)
    cad_axes, cad_centre = _principal_box(cad.sample(4000, 0)[0])
    poses = []
    for order in permutations(range(3)):
        for signs in product((1, -1), repeat=3):
            flip = np.zeros((3, 3))
            flip[range(3), order] = signs
            rotation = cad_axes.T @ flip @ scan_axes
            if np.linalg.det(rotation) > 0:
                poses.append(_pose(rotation, scan_centre, cad_centre))
    return poses


def _principal_box(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = points.mean(axis=0)
    _, _, axes = np.linalg.svd(points - mean, full_matrices=False)
    local = (points - mean) @ axes.T
    return axes, mean + ((local.min(axis=0) + local.max(axis=0)) / 2) @ axes


def _feature_poses(
    points: np.ndarray, normals: np.ndarray, cad: CadModel, seed: int
) -> list[np.ndarray]:
    """Classic FPFH + RANSAC, with a radius that follows the size of the part."""
    reg = o3d.pipelines.registration
    samples, sample_normals, _ = cad.sample(max(2000, len(points)), seed)

    def describe(p: np.ndarray, n: np.ndarray) -> tuple[o3d.geometry.PointCloud, object]:
        cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(p))
        cloud.normals = o3d.utility.Vector3dVector(n)
        radius = cad.diagonal_mm / 8
        search = o3d.geometry.KDTreeSearchParamHybrid(radius=radius, max_nn=150)
        return cloud, reg.compute_fpfh_feature(cloud, search)

    source, source_feature = describe(points, normals)
    target, target_feature = describe(samples, sample_normals)
    reach = cad.diagonal_mm / 30
    poses = []
    for run in range(RANSAC_RUNS):
        o3d.utility.random.seed(seed + run)
        result = reg.registration_ransac_based_on_feature_matching(
            source, target, source_feature, target_feature, False, reach,
            reg.TransformationEstimationPointToPoint(False), 3,
            [
                reg.CorrespondenceCheckerBasedOnEdgeLength(0.9),
                reg.CorrespondenceCheckerBasedOnDistance(reach),
            ],
            reg.RANSACConvergenceCriteria(20_000, 0.999),
        )  # fmt: skip
        poses.append(np.asarray(result.transformation))
    return poses


def _pose_gap(a: np.ndarray, b: np.ndarray, cad: CadModel) -> float:
    """Largest distance between where two poses would put the same part."""
    corners = cad.sample(200, 0)[0]
    into_scan = np.linalg.inv(b)
    return float(np.linalg.norm(apply(a @ into_scan, corners) - corners, axis=1).max())
