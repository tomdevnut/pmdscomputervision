"""Recover the real size of a photo reconstruction from the printed mat."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from cadmatch.errors import InspectionError
from cadmatch.photos.mat import DICTIONARY, Mat, mat_for_marker

MIN_VIEWS = 8
MIN_MARKERS_PER_VIEW = 4


@dataclass(frozen=True)
class PhotoCamera:
    """Lens and pose of one photo, in the OpenCV convention and mat millimetres."""

    lens: np.ndarray  # (3, 3) pixels
    distortion: np.ndarray  # OpenCV coefficients
    rotation: np.ndarray  # (3, 3) mat -> camera
    translation: np.ndarray  # (3,) mat -> camera

    @property
    def position(self) -> np.ndarray:
        return -self.rotation.T @ self.translation


@dataclass(frozen=True)
class MatViews:
    mat: Mat
    cameras: dict[str, PhotoCamera]  # by photo file name


@dataclass(frozen=True)
class Similarity:
    """Maps reconstruction coordinates to mat millimetres."""

    scale: float
    rotation: np.ndarray  # (3, 3)
    translation: np.ndarray  # (3,)
    # How well the two sets of camera positions agree.
    error_mm: float

    def apply(self, points: np.ndarray) -> np.ndarray:
        return self.scale * points @ self.rotation.T + self.translation


def find_mat(photos: list[Path]) -> MatViews:
    """Locate the camera of each photo with respect to the mat."""
    detector = _detector()
    seen: dict[str, tuple[np.ndarray, np.ndarray, tuple[int, int]]] = {}
    votes: Counter[str] = Counter()
    raw = {}
    for photo in photos:
        # Orientation tags are ignored: only the camera position matters here.
        grey = cv2.imread(str(photo), cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
        if grey is None:
            continue
        corners, ids, _ = detector.detectMarkers(grey)
        if ids is None:
            continue
        raw[photo.name] = (corners, ids.ravel(), (grey.shape[1], grey.shape[0]))
        votes.update(m.name for i in ids.ravel() if (m := mat_for_marker(int(i))))
    if not votes:
        raise _no_mat(0, len(photos))
    winner = votes.most_common(1)[0][0]
    mat = next(m for i in range(250) if (m := mat_for_marker(i)) and m.name == winner)
    for name, (corners, ids, size) in raw.items():
        known = [(c, int(i)) for c, i in zip(corners, ids, strict=True) if int(i) in mat.markers]
        if len(known) >= MIN_MARKERS_PER_VIEW:
            world = np.concatenate([mat.corners_mm(i) for _, i in known]).astype(np.float32)
            image = np.concatenate([c.reshape(4, 2) for c, _ in known]).astype(np.float32)
            seen[name] = (world, image, size)
    if len(seen) < MIN_VIEWS:
        raise _no_mat(len(seen), len(photos))
    return MatViews(mat, _calibrate(seen))


def _no_mat(found: int, total: int) -> InspectionError:
    return InspectionError(
        "mat_not_visible",
        f"The printed mat is clearly visible in {found} of {total} pictures; at least "
        f"{MIN_VIEWS} are needed to know the real size. Put the part on the mat, and keep "
        "the markers around it in the picture and in focus.",
    )


def _detector() -> cv2.aruco.ArucoDetector:
    parameters = cv2.aruco.DetectorParameters()
    parameters.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    return cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(DICTIONARY), parameters)


def _calibrate(
    seen: dict[str, tuple[np.ndarray, np.ndarray, tuple[int, int]]],
) -> dict[str, PhotoCamera]:
    """Calibrate the lens from the mat itself, so any phone works without setup."""
    groups: dict[tuple[int, int], list[str]] = defaultdict(list)
    for name, (_, _, size) in seen.items():
        groups[size].append(name)
    cameras = {}
    for size, names in groups.items():
        if len(names) < MIN_VIEWS:
            continue
        guess = np.array(
            [[max(size) * 0.8, 0, size[0] / 2], [0, max(size) * 0.8, size[1] / 2], [0, 0, 1]]
        )
        flags = (
            cv2.CALIB_USE_INTRINSIC_GUESS
            | cv2.CALIB_FIX_ASPECT_RATIO
            | cv2.CALIB_ZERO_TANGENT_DIST
            | cv2.CALIB_FIX_K3
        )
        _, lens, distortion, turns, moves = cv2.calibrateCamera(
            [seen[n][0] for n in names], [seen[n][1] for n in names], size, guess, None, flags=flags
        )
        for name, turn, move in zip(names, turns, moves, strict=True):
            rotation, _ = cv2.Rodrigues(turn)
            cameras[name] = PhotoCamera(lens, distortion.ravel(), rotation, move.ravel())
    if len(cameras) < MIN_VIEWS:
        raise _no_mat(len(cameras), len(seen))
    return cameras


def fit_similarity(source: np.ndarray, target: np.ndarray) -> Similarity:
    """Least-squares scale, rotation and translation (Umeyama), ignoring bad views."""
    keep = np.ones(len(source), dtype=bool)
    for _ in range(6):
        scale, rotation, translation = _umeyama(source[keep], target[keep])
        error = np.linalg.norm(scale * source @ rotation.T + translation - target, axis=1)
        limit = max(3.5 * 1.4826 * float(np.median(error[keep])), 1e-6)
        updated = error < limit
        if updated.sum() < MIN_VIEWS or (updated == keep).all():
            break
        keep = updated
    rms = float(np.sqrt((error[keep] ** 2).mean()))
    spread = float(np.sqrt(((target[keep] - target[keep].mean(axis=0)) ** 2).sum()))
    if rms > 0.05 * spread / np.sqrt(keep.sum()):
        raise InspectionError(
            "scale_unreliable",
            "The pictures do not agree on the size of the part. Keep the part still on the mat, "
            "keep the mat flat, and move around them slowly.",
        )
    return Similarity(scale, rotation, translation, rms)


def _umeyama(source: np.ndarray, target: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    source_mean, target_mean = source.mean(axis=0), target.mean(axis=0)
    a, b = source - source_mean, target - target_mean
    u, singular, vt = np.linalg.svd(b.T @ a / len(a))
    sign = np.array([1.0, 1.0, np.sign(np.linalg.det(u @ vt))])
    rotation = u @ np.diag(sign) @ vt
    scale = float((singular * sign).sum() / (a**2).sum(axis=1).mean())
    return scale, rotation, target_mean - scale * rotation @ source_mean
