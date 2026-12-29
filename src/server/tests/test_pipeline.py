"""The engine must find defects that are known exactly, and nothing else."""

import json

import cadquery as cq
import numpy as np
import open3d as o3d
import pytest

from cadmatch import artifacts, demo
from cadmatch.cad import build_cad_model, load_step
from cadmatch.config import InspectionConfig
from cadmatch.errors import InspectionError
from cadmatch.pipeline import InspectionResult, inspect, inspect_against
from cadmatch.simulate import PHONE_LIDAR

PHOTOS = InspectionConfig(tolerance_mm=1.0, source="photogrammetry")


def feature(result: InspectionResult, name: str):
    return next(f for f in result.features if f.name == name)


def measured(result: InspectionResult, name: str, label: str) -> float:
    return next(m.measured for m in feature(result, name).measurements if m.label == label)


def test_good_part_passes(bracket, make_scan):
    result = inspect_against(bracket, make_scan("good"), PHOTOS)
    assert result.verdict == "pass", result.reasons
    assert result.defects == ()
    assert result.statistics.rmse_mm < 0.15
    assert result.statistics.conformity_pct > 99


def test_bent_flange_angle_is_measured(bracket, make_scan):
    result = inspect_against(bracket, make_scan("bent"), PHOTOS)
    assert result.verdict == "fail"
    assert measured(result, "Plane 3", "Angle to Plane 2") == pytest.approx(87.0, abs=0.4)


def test_undersized_hole_is_measured(bracket, make_scan):
    result = inspect_against(bracket, make_scan("small_hole"), PHOTOS)
    assert result.verdict == "fail"
    assert feature(result, "Hole 1").status == "out"
    assert measured(result, "Hole 1", "Diameter") == pytest.approx(9.0, abs=0.6)
    assert feature(result, "Hole 2").status == "ok"


def test_misplaced_hole_is_measured(bracket, make_scan):
    result = inspect_against(bracket, make_scan("shifted_hole"), PHOTOS)
    assert result.verdict == "fail"
    assert measured(result, "Hole 1", "Position") == pytest.approx(3.0, abs=0.3)


def test_missing_hole_is_named(bracket, make_scan):
    result = inspect_against(bracket, make_scan("missing_hole"), PHOTOS)
    assert result.verdict == "fail"
    statuses = {f.name: f.status for f in result.features if f.kind == "hole"}
    assert statuses == {"Hole 1": "ok", "Hole 2": "missing", "Hole 3": "ok"}


@pytest.mark.parametrize(
    ("key", "kind", "height", "centre"),
    [("burr", "excess", 2.5, (-5, -25, 8)), ("gouge", "missing", -2.5, (48, 8, 8))],
)
def test_surface_defect_has_size_and_place(bracket, make_scan, key, kind, height, centre):
    result = inspect_against(bracket, make_scan(key), PHOTOS)
    assert result.verdict == "fail"
    defect = result.defects[0]
    assert defect.kind == kind
    assert defect.peak_mm == pytest.approx(height, abs=0.4)
    assert np.linalg.norm(np.subtract(defect.position, centre)) < 6


def test_phone_lidar_never_certifies_what_it_cannot_measure(bracket, make_scan):
    config = InspectionConfig(tolerance_mm=1.0, source="lidar")
    result = inspect_against(bracket, make_scan("good", spec=PHONE_LIDAR), config)
    assert result.verdict == "inconclusive"
    assert "accurate to about 3 mm" in result.reasons[0]


def test_a_scan_without_table_or_normals_works(bracket, tmp_path):
    """A mesh from another app, in millimetres and in a random pose."""
    model = build_cad_model(demo.bracket())
    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(model.vertices), o3d.utility.Vector3iVector(model.triangles)
    )
    mesh.rotate(mesh.get_rotation_matrix_from_xyz((0.7, -1.9, 2.4)), center=(0, 0, 0))
    mesh.translate((300, -50, 20))
    path = tmp_path / "clean.stl"
    mesh.compute_triangle_normals()
    o3d.io.write_triangle_mesh(str(path), mesh)
    result = inspect_against(bracket, path, InspectionConfig(tolerance_mm=0.5))
    assert result.verdict == "pass", result.reasons
    assert result.scan_units == "mm"
    assert result.warnings  # the unit was a guess, and the user must know


def test_wrong_part_is_refused(bracket, tmp_path):
    ball = o3d.geometry.TriangleMesh.create_sphere(70)
    path = tmp_path / "ball.ply"
    o3d.io.write_triangle_mesh(str(path), ball)
    try:
        result = inspect_against(bracket, path, PHOTOS)
    except InspectionError as error:
        assert error.code == "registration_failed"
    else:
        assert result.verdict == "fail"


def test_step_file_and_artifacts(step_file, make_scan, tmp_path):
    steps = []
    result = inspect(step_file, make_scan("burr"), PHOTOS, lambda p, s: steps.append(p))
    assert steps == sorted(steps)
    artifacts.write_all(result, tmp_path, "Batch <7>")

    summary = json.loads((tmp_path / artifacts.SUMMARY).read_text())
    assert summary["verdict"] == "fail"
    report = (tmp_path / artifacts.REPORT).read_text()
    assert "Batch &lt;7&gt;" in report and "Batch <7>" not in report
    # Third-party viewers, like the one in the iOS app, must be able to open both.
    cloud = o3d.io.read_point_cloud(str(tmp_path / artifacts.SCAN_HEATMAP))
    assert cloud.has_colors() and len(cloud.points) > 1000
    surface = o3d.io.read_triangle_mesh(str(tmp_path / artifacts.CAD_HEATMAP))
    assert surface.has_vertex_colors() and len(surface.triangles) > len(result.cad.triangles)


def test_features_of_the_bracket(step_file):
    cad = load_step(step_file)
    np.testing.assert_allclose(cad.size_mm, [120, 70, 60], atol=0.01)
    holes = [f for f in cad.features if f.kind == "hole"]
    assert [round(h.diameter_mm, 3) for h in holes] == [12.0, 10.0, 10.0]
    bosses = [f for f in cad.features if f.kind == "boss"]
    assert [round(b.diameter_mm, 3) for b in bosses] == [22.0]
    assert cad.signed_distance(np.array([[0, -20, 4.0], [0, -20, 10.0]])) == pytest.approx([-4, 2])


def test_a_uniform_size_error_is_recognised(bracket, tmp_path):
    """Like a mat printed at 97%: everything shrinks, and no single defect explains it."""
    model = build_cad_model(demo.bracket())
    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(model.vertices * 0.97),
        o3d.utility.Vector3iVector(model.triangles),
    )
    path = tmp_path / "small.ply"
    o3d.io.write_triangle_mesh(str(path), mesh)
    result = inspect_against(bracket, path, PHOTOS)
    assert result.statistics.overall_size_error_pct == pytest.approx(-3, abs=0.3)
    assert any("mat was printed at 100%" in warning for warning in result.warnings)


def test_a_film_across_a_hole_needs_a_person(bracket, tmp_path):
    """The typical artefact of photogrammetry must not reject a good part by itself."""
    # The top quarter of the flange hole (Ø12 at x=20, z=38) is closed.
    hole = cq.Workplane("XZ", origin=(20, 35, 38)).circle(6).extrude(8)
    film = hole.intersect(cq.Workplane("XY").box(20, 20, 10).translate((20, 31, 46)))
    model = build_cad_model(demo.bracket().fuse(film.val()))
    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(model.vertices), o3d.utility.Vector3iVector(model.triangles)
    )
    path = tmp_path / "film.ply"
    o3d.io.write_triangle_mesh(str(path), mesh)
    result = inspect_against(bracket, path, PHOTOS)
    assert result.verdict == "inconclusive", result.reasons
    assert any("Hole 1 looks partly closed" in reason for reason in result.reasons)
    strict = InspectionConfig(tolerance_mm=1.0, source="structured_light")
    assert inspect_against(bracket, path, strict).verdict == "fail"


def test_the_table_seen_through_a_hole_is_not_material(bracket, tmp_path):
    """Photos often rebuild the bottom of a dark hole one or two millimetres too high."""
    model = build_cad_model(demo.bracket())
    scene = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(model.vertices), o3d.utility.Vector3iVector(model.triangles)
    )
    # One sheet: no camera ever sees the underside of the table.
    corners = [[-200, -150, 0], [200, -150, 0], [200, 150, 0], [-200, 150, 0]]
    scene += o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(corners), o3d.utility.Vector3iVector([[0, 1, 2], [0, 2, 3]])
    )
    for x in (-42, 42):
        scene += o3d.geometry.TriangleMesh.create_cylinder(4.9, 0.2).translate((x, -18, 1.6))
    path = tmp_path / "table.ply"
    o3d.io.write_triangle_mesh(str(path), scene)
    result = inspect_against(bracket, path, PHOTOS)
    assert {f.name for f in result.features if f.status == "missing"} == set()
    assert result.verdict == "pass", result.reasons


def test_a_missing_boss_is_found(bracket, make_shape_scan):
    """No CAD surface resembles the flat area left behind, so it could go unnoticed."""
    boss = cq.Workplane("XY", origin=(10, -8, 8)).circle(11.01).extrude(20)
    without = cq.Workplane(obj=demo.bracket()).cut(boss).val()
    result = inspect_against(bracket, make_shape_scan("no_boss", without), PHOTOS)
    assert result.verdict == "fail"
    assert result.defects[0].kind == "missing" and result.defects[0].where == "Boss 1"


def test_a_hole_that_should_not_exist_is_found(bracket, make_shape_scan):
    hole = cq.Workplane("XY").center(45, 10).circle(6).extrude(8)
    drilled = cq.Workplane(obj=demo.bracket()).cut(hole).val()
    result = inspect_against(bracket, make_shape_scan("extra_hole", drilled), PHOTOS)
    assert result.verdict == "fail"
    assert np.linalg.norm(np.subtract(result.defects[0].position[:2], (45, 10))) < 8


def test_a_window_never_cut_is_found(make_shape_scan):
    """Only round holes are features: the opening is known from the surfaces alone."""
    window = cq.Workplane("XY").center(44, 8).rect(20, 16).extrude(8)
    drawn = build_cad_model(cq.Workplane(obj=demo.bracket()).cut(window).val())
    result = inspect_against(drawn, make_shape_scan("solid", demo.bracket()), PHOTOS)
    assert result.verdict == "fail"
    assert result.defects[0].kind == "excess"


def sampled(shape: cq.Shape, path, count: int):
    model = build_cad_model(shape)
    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(model.vertices), o3d.utility.Vector3iVector(model.triangles)
    )
    mesh.compute_triangle_normals()
    o3d.utility.random.seed(0)
    o3d.io.write_point_cloud(
        str(path), mesh.sample_points_uniformly(count, use_triangle_normal=True)
    )
    return path


@pytest.mark.parametrize(("depth", "passes"), [(0, True), (5, False)])
def test_a_small_pit_in_a_coarse_scan_never_passes(tmp_path, depth, passes):
    block = cq.Workplane("XY").box(120, 80, 30).faces(">Z").workplane().center(30, 20).hole(16)
    made = block
    if depth:
        made = block.cut(cq.Workplane("XY", origin=(-20, -10, 15 - depth)).rect(8, 8).extrude(9))
    scan = sampled(made.val(), tmp_path / "scan.ply", 8000)
    config = InspectionConfig(tolerance_mm=1.0, source="structured_light")
    result = inspect_against(build_cad_model(block.val()), scan, config)
    assert (result.verdict == "pass") == passes, result.reasons


def test_a_short_plate_never_passes(tmp_path):
    drawn = build_cad_model(cq.Workplane("XY").box(100, 60, 2).val())
    config = InspectionConfig(tolerance_mm=1.0, source="structured_light")
    good = sampled(cq.Workplane("XY").box(100, 60, 2).val(), tmp_path / "good.ply", 20000)
    assert inspect_against(drawn, good, config).verdict == "pass"
    short = sampled(cq.Workplane("XY").box(96, 60, 2).val(), tmp_path / "short.ply", 20000)
    assert inspect_against(drawn, short, config).verdict == "fail"


def test_the_floor_of_a_blind_hole_is_not_a_closed_hole(tmp_path):
    part = cq.Workplane("XY").box(80, 60, 40).faces(">Z").workplane().hole(12, 12)
    part = part.faces(">X").workplane().hole(20, 6).faces("<Y").workplane().cboreHole(6, 24, 8)
    scan = sampled(part.val(), tmp_path / "scan.ply", 150_000)
    config = InspectionConfig(tolerance_mm=1.0, source="structured_light")
    result = inspect_against(build_cad_model(part.val()), scan, config)
    assert result.verdict == "pass", result.reasons


def test_a_noisy_scan_of_unknown_origin_is_not_trusted(bracket, make_scan):
    """People do not always say how they scanned; the noise tells enough."""
    config = InspectionConfig(tolerance_mm=1.0, source="unknown")
    result = inspect_against(bracket, make_scan("good", spec=PHONE_LIDAR), config)
    assert result.verdict == "inconclusive", result.reasons
