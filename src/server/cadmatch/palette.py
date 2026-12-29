"""One colour scale for every picture: blue lacks material, red has too much."""

import numpy as np

# (position between -1 and 1, RGB). The middle is a calm grey, so that only
# real deviations catch the eye; blue/red also works for colour-blind readers.
_STOPS = np.array(
    [
        (-1.0, 22, 62, 148),
        (-0.55, 66, 133, 214),
        (-0.25, 168, 200, 226),
        (0.0, 222, 224, 219),
        (0.25, 240, 196, 160),
        (0.55, 226, 112, 58),
        (1.0, 158, 24, 30),
    ]
)
NOT_SEEN_RGB = (128, 134, 134)


def scale_limit_mm(tolerance_mm: float) -> float:
    """Deviation painted with the strongest colour."""
    return 2.0 * tolerance_mm


def deviation_rgb(deviation_mm: np.ndarray, tolerance_mm: float) -> np.ndarray:
    """Colours (N, 3) uint8 for signed deviations; NaN means not measured."""
    position = np.clip(np.nan_to_num(deviation_mm) / scale_limit_mm(tolerance_mm), -1, 1)
    rgb = np.stack(
        [np.interp(position, _STOPS[:, 0], _STOPS[:, channel]) for channel in (1, 2, 3)], axis=1
    )
    rgb[np.isnan(deviation_mm)] = NOT_SEEN_RGB
    return np.round(rgb).astype(np.uint8)
