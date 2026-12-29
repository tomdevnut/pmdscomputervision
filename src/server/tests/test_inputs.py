"""Bad input must be explained, not crash or give a made-up answer."""

import numpy as np
import pytest

from cadmatch.config import InspectionConfig
from cadmatch.errors import InspectionError
from cadmatch.scan_io import guess_units, load_scan


@pytest.mark.parametrize(
    "values",
    [
        {"tolerance_mm": 0},
        {"tolerance_mm": float("nan")},
        {"scan_units": "miles"},
        {"source": "guess"},
        {"sensor_accuracy_mm": -1},
        {"min_coverage_to_pass": 2},
        {"tolerence_mm": 1},
    ],
)
def test_invalid_settings_are_refused(values):
    with pytest.raises(ValueError):
        InspectionConfig.from_mapping(values)


def test_calibrated_accuracy_wins_over_the_default():
    assert InspectionConfig(source="lidar").accuracy_mm == 3.0
    assert InspectionConfig(source="lidar", sensor_accuracy_mm=0.8).accuracy_mm == 0.8


@pytest.mark.parametrize(("scale", "expected"), [(1.0, "mm"), (0.001, "m")])
def test_units_are_guessed_from_the_size(scale, expected):
    points = np.random.default_rng(0).uniform(0, 300, (2000, 3)) * scale
    assert guess_units(points, cad_diagonal_mm=150) == expected


def test_absurd_size_is_refused():
    points = np.random.default_rng(0).uniform(0, 1e7, (2000, 3))
    with pytest.raises(InspectionError, match="right STEP file"):
        guess_units(points, cad_diagonal_mm=150)


def test_nearly_empty_and_unknown_files(tmp_path):
    few = tmp_path / "few.xyz"
    np.savetxt(few, np.random.default_rng(0).uniform(0, 100, (20, 3)))
    with pytest.raises(InspectionError) as error:
        load_scan(few, 150, InspectionConfig())
    assert error.value.code == "scan_too_small"
    with pytest.raises(InspectionError) as error:
        load_scan(tmp_path / "scan.docx", 150, InspectionConfig())
    assert error.value.code == "scan_unsupported"
