"""Bad input must be explained, not crash or give a made-up answer."""

import numpy as np
import open3d as o3d
import pytest

from cadmatch.cli import main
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


def test_a_part_in_inches_is_not_taken_for_metres():
    points = np.random.default_rng(0).uniform(0, 1, (5000, 3)) * [120, 70, 60] / 25.4
    assert guess_units(points, cad_diagonal_mm=151) == "in"


@pytest.mark.parametrize(
    "arguments",
    [
        ["inspect", "part.step", "scan.ply", "--tolerance", "0,5"],
        ["inspect", "missing.step", "missing.ply"],
        ["mat", "--out", "/no/such/folder/mat.pdf"],
        ["nonsense"],
    ],
)
def test_mistakes_never_look_like_a_verdict(arguments, capsys):
    """Exit codes 1 and 2 mean "bad part" and "cannot tell" to a production line."""
    try:
        code = main(arguments)
    except SystemExit as stop:
        code = stop.code
    assert code == 3
    assert "Error" in capsys.readouterr().err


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


@pytest.mark.parametrize("ascii_format", [True, False])
@pytest.mark.parametrize("share", [0.5, 1.0])
def test_a_file_cut_short_is_refused(tmp_path, ascii_format, share):
    """Otherwise the missing points would silently become (0, 0, 0)."""
    points = np.random.default_rng(0).uniform(10, 100, (3000, 3))
    cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
    path = tmp_path / "scan.ply"
    o3d.io.write_point_cloud(str(path), cloud, write_ascii=ascii_format)
    content = path.read_bytes()
    path.write_bytes(content[: int(len(content) * share)])
    if share == 1.0:
        assert len(load_scan(path, 150, InspectionConfig()).points) == 3000
        return
    with pytest.raises(InspectionError) as error:
        load_scan(path, 150, InspectionConfig())
    assert error.value.code == "scan_incomplete"
