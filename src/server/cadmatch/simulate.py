"""Virtual scanner: depth cameras orbiting a part on a table.

It produces the same data as the phone (depth map, intrinsics, pose), with
noise, so the whole pipeline can be measured against defects known exactly.
"""

from dataclasses import dataclass

import cadquery as cq
import numpy as np
import open3d as o3d
from scipy.spatial.transform import Rotation

from cadmatch.cad import build_cad_model


@dataclass(frozen=True)
class ScannerSpec:
    name: str
    width: int
    height: int
    focal_px: float
    frames: int
    # Random error per depth reading, and its share common to a whole frame.
    noise_mm: float
    frame_bias_mm: float
    # Tracking error of the camera position between frames.
    pose_noise_mm: float
    pose_noise_deg: float


# ARKit depth maps are 256 x 192. Noise values are plausible, not measured.
PHONE_LIDAR = ScannerSpec("lidar", 256, 192, 212.0, 90, 2.0, 0.6, 0.6, 0.12)
PHONE_PHOTOS = ScannerSpec("photogrammetry", 512, 384, 424.0, 40, 0.15, 0.03, 0.03, 0.005)


@dataclass(frozen=True)
class DepthFrame:
    depth_m: np.ndarray  # (H, W) float32, 0 where nothing was measured
    intrinsics: np.ndarray  # (3, 3) in depth-map pixels
    # ARKit convention: camera to world, +y up, looking along -z. Metres.
    camera_to_world: np.ndarray  # (4, 4)


def simulate_frames(
    shape: cq.Shape, spec: ScannerSpec, seed: int = 0, distance_mm: float = 330.0
) -> list[DepthFrame]:
    """Film a part standing on a table from two rings of viewpoints."""
    rng = np.random.default_rng(seed)
    scene = _scene(shape, rng)
    intrinsics = np.array(
        [[spec.focal_px, 0, spec.width / 2], [0, spec.focal_px, spec.height / 2], [0, 0, 1]]
    )
    frames = []
    for index in range(spec.frames):
        turn = 2 * np.pi * index / spec.frames * 2
        elevation = np.radians(28 if index < spec.frames / 2 else 58)
        eye = distance_mm * np.array(
            [np.cos(elevation) * np.cos(turn), np.cos(elevation) * np.sin(turn), np.sin(elevation)]
        )
        true_pose = _look_at(eye, np.array([0, 0, 18.0]))
        depth = _render_depth(scene, true_pose, intrinsics, spec, rng)
        believed = true_pose.copy()
        wobble = Rotation.from_rotvec(np.radians(rng.normal(0, spec.pose_noise_deg, 3)))
        believed[:3, :3] = wobble.as_matrix() @ true_pose[:3, :3]
        believed[:3, 3] += rng.normal(0, spec.pose_noise_mm, 3)
        believed[:3, 3] /= 1000
        frames.append(DepthFrame((depth / 1000).astype(np.float32), intrinsics, believed))
    return frames


def frames_to_cloud(frames: list[DepthFrame]) -> tuple[np.ndarray, np.ndarray]:
    """Merge frames into world points (N, 3) in metres and camera-facing normals (N, 3)."""
    clouds, normals = [], []
    for frame in frames:
        grid = _back_project(frame)  # (H, W, 3), camera space
        across = grid[1:-1, 2:] - grid[1:-1, :-2]
        down = grid[2:, 1:-1] - grid[:-2, 1:-1]
        normal = np.cross(down, across)
        length = np.linalg.norm(normal, axis=2)
        inner, depth = grid[1:-1, 1:-1], frame.depth_m
        # A jump in depth between neighbours is a silhouette, not a surface.
        steps = np.maximum(
            np.abs(depth[1:-1, 2:] - depth[1:-1, :-2]), np.abs(depth[2:, 1:-1] - depth[:-2, 1:-1])
        )
        valid = (depth[1:-1, 1:-1] > 0) & (length > 0) & (steps < 0.02)
        for neighbour in (depth[1:-1, 2:], depth[1:-1, :-2], depth[2:, 1:-1], depth[:-2, 1:-1]):
            valid &= neighbour > 0
        unit = normal[valid] / length[valid][:, None]
        unit[np.einsum("ij,ij->i", unit, inner[valid]) > 0] *= -1
        rotation, origin = frame.camera_to_world[:3, :3], frame.camera_to_world[:3, 3]
        clouds.append(inner[valid] @ rotation.T + origin)
        normals.append(unit @ rotation.T)
    return np.concatenate(clouds), np.concatenate(normals)


def write_scan_ply(path: str, points_m: np.ndarray, normals: np.ndarray) -> None:
    """Same layout as the mobile app: metres, binary, with normals."""
    header = (
        "ply\nformat binary_little_endian 1.0\ncomment units m\n"
        f"element vertex {len(points_m)}\n"
        + "".join(f"property float {name}\n" for name in ("x", "y", "z", "nx", "ny", "nz"))
        + "end_header\n"
    )
    with open(path, "wb") as file:
        file.write(header.encode("ascii"))
        file.write(np.hstack([points_m, normals]).astype("<f4").tobytes())


def _scene(shape: cq.Shape, rng: np.random.Generator) -> o3d.t.geometry.RaycastingScene:
    model = build_cad_model(shape)
    yaw = Rotation.from_euler("z", rng.uniform(0, 360), degrees=True).as_matrix()
    vertices = (model.vertices - [0, 0, model.vertices[:, 2].min()]) @ yaw.T
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(
        o3d.core.Tensor(vertices.astype(np.float32)),
        o3d.core.Tensor(model.triangles.astype(np.uint32)),
    )
    table = o3d.t.geometry.TriangleMesh.create_box(700, 500, 20).translate((-350, -250, -20))
    scene.add_triangles(table)
    mug = o3d.t.geometry.TriangleMesh.create_cylinder(35, 90).translate((190, 120, 45))
    scene.add_triangles(mug)
    return scene


def _look_at(eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    back = (eye - target) / np.linalg.norm(eye - target)
    right = np.cross([0, 0, 1.0], back)
    right /= np.linalg.norm(right)
    pose = np.eye(4)
    pose[:3, :3] = np.stack([right, np.cross(back, right), back], axis=1)
    pose[:3, 3] = eye
    return pose


def _pixel_rays(intrinsics: np.ndarray, width: int, height: int) -> np.ndarray:
    """Camera-space directions with unit depth, (H, W, 3)."""
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    x = (u - intrinsics[0, 2]) / intrinsics[0, 0]
    y = (v - intrinsics[1, 2]) / intrinsics[1, 1]
    # Image rows grow downwards while the camera's y axis points up.
    return np.stack([x, -y, -np.ones_like(x)], axis=2)


def _back_project(frame: DepthFrame) -> np.ndarray:
    height, width = frame.depth_m.shape
    return _pixel_rays(frame.intrinsics, width, height) * frame.depth_m[..., None]


def _render_depth(
    scene: o3d.t.geometry.RaycastingScene,
    pose: np.ndarray,
    intrinsics: np.ndarray,
    spec: ScannerSpec,
    rng: np.random.Generator,
) -> np.ndarray:
    directions = _pixel_rays(intrinsics, spec.width, spec.height) @ pose[:3, :3].T
    origins = np.broadcast_to(pose[:3, 3], directions.shape)
    rays = np.concatenate([origins, directions], axis=2).astype(np.float32)
    hit = scene.cast_rays(o3d.core.Tensor(rays))
    # Directions have unit depth, so the ray parameter is the depth itself.
    depth = hit["t_hit"].numpy().astype(np.float64)
    unit = directions / np.linalg.norm(directions, axis=2, keepdims=True)
    facing = np.abs(np.einsum("hwi,hwi->hw", hit["primitive_normals"].numpy(), unit))
    seen = np.isfinite(depth) & (facing > 0.2)
    noise = rng.normal(0, spec.noise_mm, depth.shape) + rng.normal(0, spec.frame_bias_mm)
    return np.where(seen, depth + noise, 0.0)
