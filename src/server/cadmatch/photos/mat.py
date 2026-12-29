"""Printable mat with coded markers. It gives photos a real size in millimetres.

Pictures alone cannot tell a 10 cm part from a 10 m one. The mat lies under the
part, its markers have known positions, and they show where every photo was
taken from, in millimetres.
"""

from dataclasses import dataclass
from functools import cached_property

import cv2
import numpy as np

DICTIONARY = cv2.aruco.DICT_5X5_250
_CELLS = 7  # 5 data cells plus the black border
_POINTS_PER_MM = 72 / 25.4


@dataclass(frozen=True)
class Mat:
    name: str
    width_mm: float
    height_mm: float
    marker_mm: float
    columns: int
    rows: int
    first_id: int
    margin_mm: float = 12.0

    @cached_property
    def markers(self) -> dict[int, tuple[float, float]]:
        """Marker id -> its top-left corner on paper (x right, y down, mm)."""
        across = np.linspace(
            self.margin_mm, self.width_mm - self.margin_mm - self.marker_mm, self.columns
        )
        # The last strip of paper holds the text and the ruler.
        down = np.linspace(
            self.margin_mm, self.height_mm - self.margin_mm - 14 - self.marker_mm, self.rows
        )
        corners = [
            (float(x), float(y))
            for row, y in enumerate(down)
            for column, x in enumerate(across)
            # Only the frame: the part stands in the middle.
            if row in (0, self.rows - 1) or column in (0, self.columns - 1)
        ]
        return {self.first_id + index: corner for index, corner in enumerate(corners)}

    def corners_mm(self, marker_id: int) -> np.ndarray:
        """The four corners (4, 3), in detection order, with z = 0 on the paper and z up."""
        x, y = self.markers[marker_id]
        side = self.marker_mm
        paper = np.array([(x, y), (x + side, y), (x + side, y + side), (x, y + side)])
        # Flip y so that x, y, z form a right-handed frame with z leaving the paper.
        return np.column_stack([paper[:, 0], -paper[:, 1], np.zeros(4)])


MATS: dict[str, Mat] = {
    "a4": Mat("A4", 210, 297, 30, 5, 7, first_id=0),
    "a3": Mat("A3", 297, 420, 40, 6, 8, first_id=100),
}


def mat_for_marker(marker_id: int) -> Mat | None:
    return next((mat for mat in MATS.values() if marker_id in mat.markers), None)


def _rectangles(mat: Mat) -> list[tuple[float, float, float, float]]:
    """Every black rectangle of the drawing: x, y, width, height in mm, y down."""
    dictionary = cv2.aruco.getPredefinedDictionary(DICTIONARY)
    cell = mat.marker_mm / _CELLS
    shapes = []
    for marker_id, (left, top) in mat.markers.items():
        bits = cv2.aruco.generateImageMarker(dictionary, marker_id, _CELLS, borderBits=1)
        for row, column in zip(*(bits == 0).nonzero(), strict=True):
            shapes.append((left + column * cell, top + row * cell, cell, cell))
    shapes.extend(_speckles(mat))
    return shapes


def _speckles(mat: Mat) -> list[tuple[float, float, float, float]]:
    """Random dots in the middle: plain paper gives the software nothing to follow."""
    rng = np.random.default_rng(7)
    inner_left = mat.margin_mm + mat.marker_mm + 6
    inner_top = inner_left
    inner_right = mat.width_mm - inner_left
    inner_bottom = mat.height_mm - inner_top - 14
    count = int((inner_right - inner_left) * (inner_bottom - inner_top) / 14)
    sizes = rng.choice([0.8, 1.2, 1.8, 2.6], count, p=[0.4, 0.3, 0.2, 0.1])
    xs = rng.uniform(inner_left, inner_right, count)
    ys = rng.uniform(inner_top, inner_bottom, count)
    return [(float(x), float(y), float(s), float(s)) for x, y, s in zip(xs, ys, sizes, strict=True)]


def mat_pdf(mat: Mat) -> bytes:
    """A one-page vector PDF in exact size."""
    height = mat.height_mm
    drawing = [f"{_POINTS_PER_MM:.6f} 0 0 {_POINTS_PER_MM:.6f} 0 0 cm 0 g"]
    for x, y, w, h in _rectangles(mat):
        drawing.append(f"{x:.4f} {height - y - h:.4f} {w:.4f} {h:.4f} re")
    drawing.append("f")
    # A 100 mm ruler: the one thing to check before trusting the measurements.
    drawing.append("0.3 w 12 14 m 112 14 l S 12 12 m 12 16 l S 112 12 m 112 16 l S")
    drawing.append(
        "BT /F1 3.6 Tf 116 12.8 Td (This line must measure 100 mm. Print at 100%.) Tj ET"
        if mat.width_mm > 250
        else "BT /F1 2.9 Tf 115 13 Td (This line must measure 100 mm. Print at 100% scale.) Tj ET"
    )
    drawing.append(
        f"BT /F1 2.9 Tf 12 7 Td (cadmatch {mat.name} mat. Keep it flat, put the part in the "
        "middle, keep the markers in view.) Tj ET"
    )
    return _pdf("\n".join(drawing).encode("ascii"), mat.width_mm, mat.height_mm)


def _pdf(content: bytes, width_mm: float, height_mm: float) -> bytes:
    box = f"0 0 {width_mm * _POINTS_PER_MM:.3f} {height_mm * _POINTS_PER_MM:.3f}"
    objects = [
        # Viewers honour PrintScaling and do not shrink the page to its margins.
        b"<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /PrintScaling /None >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [{box}] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>"
        ).encode("ascii"),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % start
    return bytes(out)


def mat_image(mat: Mat, pixels_per_mm: float) -> np.ndarray:
    """The same drawing as pixels (H, W) uint8, for simulated photos and tests."""
    shape = (round(mat.height_mm * pixels_per_mm), round(mat.width_mm * pixels_per_mm))
    image = np.full(shape, 255, dtype=np.uint8)
    for x, y, w, h in _rectangles(mat):
        left, top = round(x * pixels_per_mm), round(y * pixels_per_mm)
        right, bottom = round((x + w) * pixels_per_mm), round((y + h) * pixels_per_mm)
        image[top:bottom, left:right] = 0
    return image
