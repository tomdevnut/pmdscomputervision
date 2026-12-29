"""Ray-traced pictures of the result. Needs no display, so it also runs in Docker."""

import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import open3d as o3d

from cadmatch.artifacts import interpolate
from cadmatch.palette import deviation_rgb
from cadmatch.pipeline import InspectionResult


@dataclass(frozen=True)
class View:
    name: str
    # Direction from the part towards the camera.
    direction: tuple[float, float, float]


VIEWS = (View("Front", (0.75, -1.15, 0.85)), View("Back", (-0.8, 1.1, 0.7)))


@dataclass(frozen=True)
class Picture:
    name: str
    png: bytes
    width: int
    height: int
    # Defect index and its pixel position, only for defects visible in this view.
    markers: tuple[tuple[int, float, float], ...]


def render_views(result: InspectionResult, width: int = 900, height: int = 640) -> list[Picture]:
    return [_render(result, view, width, height) for view in VIEWS]


def _render(result: InspectionResult, view: View, width: int, height: int) -> Picture:
    cad = result.cad
    back = np.array(view.direction) / np.linalg.norm(view.direction)
    right = np.cross([0.0, 0.0, 1.0], back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    centre = (cad.vertices.min(axis=0) + cad.vertices.max(axis=0)) / 2
    flat = (cad.vertices - centre) @ np.stack([right, up], axis=1)
    # Orthographic, like a drawing: sizes can be compared across the picture.
    span = np.ptp(flat, axis=0) * 1.12
    middle = (flat.max(axis=0) + flat.min(axis=0)) / 2
    pixel = max(span[0] / width, span[1] / height)

    scale = 2  # supersampling
    u = (np.arange(width * scale) + 0.5) / scale - width / 2
    v = height / 2 - (np.arange(height * scale) + 0.5) / scale
    grid_u, grid_v = np.meshgrid(u * pixel + middle[0], v * pixel + middle[1])
    origin = centre + grid_u[..., None] * right + grid_v[..., None] * up
    origin = origin + back * 2 * cad.diagonal_mm
    rays = np.concatenate([origin, np.broadcast_to(-back, origin.shape)], axis=2)
    hit = cad.scene.cast_rays(o3d.core.Tensor(rays.astype(np.float32)))
    distance = hit["t_hit"].numpy()
    seen = np.isfinite(distance)
    points = origin[seen] - back * distance[seen][:, None]
    normals = cad.triangle_normals[hit["primitive_ids"].numpy()[seen].astype(np.int64)]

    deviation = interpolate(result.surface, points, normals)
    colour = deviation_rgb(deviation, result.config.tolerance_mm).astype(np.float64)
    light = np.array([0.35, -0.45, 0.82])
    light /= np.linalg.norm(light)
    diffuse = np.clip(normals @ light, 0, 1)
    facing = np.clip(normals @ back, 0, 1)
    shade = 0.52 + 0.30 * diffuse + 0.20 * facing
    image = np.full((*seen.shape, 3), 255.0)
    image[seen] = np.clip(colour * shade[:, None], 0, 255)
    image = _draw_outlines(image, distance, seen, hit["primitive_normals"].numpy())
    image = image.reshape(height, scale, width, scale, 3).mean(axis=(1, 3))

    markers = []
    for index, defect in enumerate(result.defects):
        position = np.array(defect.position)
        towards = np.concatenate([position + back * 0.02 * cad.diagonal_mm, back])
        blocked = cad.scene.test_occlusions(o3d.core.Tensor(towards[None].astype(np.float32)))
        if not blocked.numpy()[0]:
            x, y = (position - centre) @ right - middle[0], (position - centre) @ up - middle[1]
            markers.append((index, width / 2 + x / pixel, height / 2 - y / pixel))
    return Picture(view.name, _png(image), width, height, tuple(markers))


def _draw_outlines(
    image: np.ndarray, distance: np.ndarray, seen: np.ndarray, normals: np.ndarray
) -> np.ndarray:
    """Darken creases and silhouettes so the shape reads even where colour is flat."""
    edge = np.zeros(seen.shape, dtype=bool)
    for axis in (0, 1):
        a = [slice(None)] * 2
        b = [slice(None)] * 2
        a[axis], b[axis] = slice(1, None), slice(None, -1)
        first, second = tuple(a), tuple(b)
        crease = (normals[first] * normals[second]).sum(axis=2) < 0.85
        with np.errstate(invalid="ignore"):
            jump = np.abs(distance[first] - distance[second]) > 2.0
        differs = (crease | jump) & (seen[first] & seen[second])
        edge[first] |= differs | (seen[first] != seen[second])
    image[edge] *= 0.55
    return image


def _png(image: np.ndarray) -> bytes:
    pixels = np.ascontiguousarray(np.round(image).astype(np.uint8))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "view.png"
        if not o3d.io.write_image(str(path), o3d.geometry.Image(pixels)):
            raise OSError("could not encode the report picture")
        return path.read_bytes()
