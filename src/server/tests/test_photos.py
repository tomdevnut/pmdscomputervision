"""Real size from the printed mat."""

import cv2
import numpy as np
import pytest

from cadmatch.errors import InspectionError
from cadmatch.photos.mat import MATS, mat_image, mat_pdf
from cadmatch.photos.scale import find_mat, fit_similarity

FOCAL, SIZE = 1500.0, (1600, 1200)


def camera(eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    """World-to-camera rotation in the OpenCV convention (y down, looking along +z)."""
    forward = (target - eye) / np.linalg.norm(target - eye)
    right = np.cross(forward, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    return np.stack([right, np.cross(forward, right), forward])


def photograph(mat, eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    paper = mat_image(mat, 5)
    height, width = paper.shape
    pixels = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
    world = np.column_stack([pixels[:, 0] / 5, -pixels[:, 1] / 5, np.zeros(4)])
    seen = (world - eye) @ camera(eye, target).T
    image = seen[:, :2] / seen[:, 2:] * FOCAL + np.array(SIZE) / 2
    warp = cv2.getPerspectiveTransform(pixels, image.astype(np.float32))
    return cv2.warpPerspective(paper, warp, SIZE, borderValue=128, flags=cv2.INTER_AREA)


@pytest.mark.parametrize("name", ["a4", "a3"])
def test_camera_positions_and_scale_are_recovered(tmp_path, name):
    mat = MATS[name]
    centre = np.array([mat.width_mm / 2, -mat.height_mm / 2, 0])
    eyes, photos = [], []
    for index in range(14):
        turn = 2 * np.pi * index / 14
        height = 330 if index % 2 else 480
        eye = centre + np.array([330 * np.cos(turn), 330 * np.sin(turn), height])
        path = tmp_path / f"{index:02d}.png"
        cv2.imwrite(str(path), photograph(mat, eye, centre))
        eyes.append(eye)
        photos.append(path)
    views = find_mat(photos)
    assert views.mat is mat
    found = np.array([views.cameras[p.name].position for p in photos])
    np.testing.assert_allclose(found, eyes, atol=2.0)

    # The reconstruction lives in its own frame, with an arbitrary scale.
    turn = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1.0]])
    reconstruction = (np.array(eyes) @ turn.T + [10, 20, 30]) / 137.0
    similarity = fit_similarity(reconstruction, found)
    assert similarity.scale == pytest.approx(137.0, rel=0.003)


def test_photos_without_the_mat_are_refused(tmp_path):
    photos = []
    for index in range(10):
        path = tmp_path / f"{index}.png"
        cv2.imwrite(str(path), np.full((300, 400), 120, np.uint8))
        photos.append(path)
    with pytest.raises(InspectionError) as error:
        find_mat(photos)
    assert error.value.code == "mat_not_visible"


def test_moving_the_part_between_photos_is_noticed():
    rng = np.random.default_rng(0)
    source = rng.uniform(-1, 1, (30, 3))
    with pytest.raises(InspectionError) as error:
        fit_similarity(source, 100 * source + rng.normal(0, 40, (30, 3)))
    assert error.value.code == "scale_unreliable"


def test_mat_pdf_has_the_size_of_the_paper():
    pdf = mat_pdf(MATS["a4"])
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    assert b"/MediaBox [0 0 595.276 841.890]" in pdf  # 210 x 297 mm in points
    assert b"/PrintScaling /None" in pdf
