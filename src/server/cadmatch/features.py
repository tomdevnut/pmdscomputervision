"""Check the dimensions a drawing would call out: planes, holes and bosses."""

from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from scipy.optimize import least_squares

from cadmatch.cad import CadFeature, CadModel
from cadmatch.config import InspectionConfig
from cadmatch.deviation import PointDeviations, distance_to_sharp_edges
from cadmatch.segmentation import IsolatedPart, SupportPlane

FeatureStatus = Literal["ok", "out", "uncertain", "missing", "not_seen"]

MIN_FEATURE_POINTS = 30
MIN_POINTS_ACROSS_HOLE = 6
# A plane has to be visible on a reasonable share of its area to be judged.
MIN_PLANE_AREA_SHARE = 0.004


@dataclass(frozen=True)
class Measurement:
    """One quantity: deviation from nominal, both in the same unit as the tolerance."""

    label: str
    nominal: float | None
    measured: float
    deviation: float
    uncertainty: float
    unit: str = "mm"


@dataclass(frozen=True)
class FeatureResult:
    name: str
    kind: str
    status: FeatureStatus
    message: str
    measurements: tuple[Measurement, ...]
    points_used: int
    position: tuple[float, float, float]


def measure_features(
    scan: PointDeviations,
    part: IsolatedPart,
    support: SupportPlane | None,
    cad: CadModel,
    config: InspectionConfig,
) -> list[FeatureResult]:
    """Measure every plane, hole and boss. ``support`` is the table, in CAD coordinates."""
    away_from_edges = distance_to_sharp_edges(scan.foot, cad) > max(
        2 * part.spacing_mm, part.noise_mm
    )
    planes, cylinders = [], []
    for feature in cad.features:
        if feature.kind != "plane":
            cylinders.append(_measure_cylinder(feature, scan, part, support, cad, config))
        elif feature.area_mm2 >= MIN_PLANE_AREA_SHARE * cad.area_mm2:
            use = _on_feature(feature, scan, cad) & away_from_edges
            planes.append(_measure_plane(feature, scan, use, part, config))
    return [*cylinders, *_with_angles(planes, config)]


def _on_feature(feature: CadFeature, scan: PointDeviations, cad: CadModel) -> np.ndarray:
    return scan.matched & np.isin(cad.triangle_face[scan.triangle], feature.face_ids)


def _judge(measurements: list[Measurement], tolerance: float) -> FeatureStatus:
    millimetres = [m for m in measurements if m.unit == "mm"]
    if any(abs(m.deviation) - m.uncertainty > tolerance for m in millimetres):
        return "out"
    if all(abs(m.deviation) + m.uncertainty <= tolerance for m in millimetres):
        return "ok"
    return "uncertain"


def _result(
    feature: CadFeature,
    status: FeatureStatus,
    message: str,
    points_used: int,
    measurements: tuple[Measurement, ...] = (),
) -> FeatureResult:
    x, y, z = (float(v) for v in feature.point)
    return FeatureResult(
        feature.name, feature.kind, status, message, measurements, points_used, (x, y, z)
    )


def _measure_plane(
    feature: CadFeature,
    scan: PointDeviations,
    use: np.ndarray,
    part: IsolatedPart,
    config: InspectionConfig,
) -> "_Plane":
    points, signed = scan.points[use], scan.signed_mm[use]
    if len(points) < MIN_FEATURE_POINTS:
        return _Plane(_result(feature, "not_seen", "Not visible in the scan.", len(points)))
    centre = np.median(points, axis=0)
    seen_size = np.percentile(np.linalg.norm(points - centre, axis=1), 90) * 2
    # Random points at a typical distance d from their neighbour cover 4 d² each.
    seen_area = len(points) * 4 * part.spacing_mm**2
    if seen_size < 0.25 * np.sqrt(feature.area_mm2) or seen_area < 0.05 * feature.area_mm2:
        unseen = _result(feature, "not_seen", "Too little of it is visible.", len(points))
        return _Plane(unseen)

    # Fit height above the nominal plane as a linear function: offset plus tilt.
    first = np.cross(feature.direction, np.eye(3)[np.argmin(np.abs(feature.direction))])
    first /= np.linalg.norm(first)
    second = np.cross(feature.direction, first)
    local = points - centre
    design = np.stack([np.ones(len(points)), local @ first, local @ second], axis=1)
    keep = np.ones(len(points), dtype=bool)
    for _ in range(4):
        solution, *_ = np.linalg.lstsq(design[keep], signed[keep], rcond=None)
        residual = signed - design @ solution
        sigma = 1.4826 * np.median(np.abs(residual[keep]))
        keep = np.abs(residual) < max(3.5 * sigma, 1e-6)
    slope = float(np.hypot(solution[1], solution[2]))
    tilt = float(np.degrees(np.arctan(slope)))
    random_error = 1.96 * sigma / np.sqrt(keep.sum())
    uncertainty = float(np.hypot(random_error, config.accuracy_mm))
    offset = float(solution[0])
    # What a tilt means on this face: the height difference between its two ends.
    rise = float(slope * seen_size / 2)
    measurements = [
        Measurement("Offset", 0.0, offset, offset, uncertainty),
        Measurement("Tilt at the ends", 0.0, rise, rise, uncertainty),
        Measurement(
            "Tilt angle", 0.0, tilt, tilt, float(np.degrees(uncertainty / seen_size)), "deg"
        ),
    ]
    status = _judge(measurements, config.tolerance_mm)
    message = {
        "ok": "In position.",
        "uncertain": "Too close to the limit to call with this scan.",
        "out": f"Off by {offset:+.2f} mm and tilted by {tilt:.2f}°.",
    }[status]
    normal = feature.direction - solution[1] * first - solution[2] * second
    return _Plane(
        _result(feature, status, message, len(points), tuple(measurements)),
        nominal=feature.direction,
        normal=normal / np.linalg.norm(normal),
        size_mm=float(seen_size),
    )


@dataclass(frozen=True)
class _Plane:
    result: FeatureResult
    nominal: np.ndarray | None = None
    normal: np.ndarray | None = None  # as measured
    size_mm: float = 0.0


def _with_angles(planes: list[_Plane], config: InspectionConfig) -> list[FeatureResult]:
    """Add the angle to the largest measured plane.

    Best-fit alignment shares a bend between the two sides of it. The angle
    between faces does not depend on the alignment, so it shows the whole bend.
    """
    # Planes arrive sorted by area, so the first one measured is the reference.
    datum = next((plane for plane in planes if plane.normal is not None), None)
    results = []
    for plane in planes:
        if datum is None or plane is datum or plane.normal is None:
            results.append(plane.result)
            continue
        nominal = _angle_deg(plane.nominal, datum.nominal)
        measured = _angle_deg(plane.normal, datum.normal)
        # The angle is trusted only as far as the smaller face can define it.
        size = min(plane.size_mm, datum.size_mm)
        uncertainty = float(np.degrees(np.sqrt(2) * config.accuracy_mm / size))
        angle = Measurement(
            f"Angle to {datum.result.name}", nominal, measured, measured - nominal,
            uncertainty, "deg",
        )  # fmt: skip
        result = replace(plane.result, measurements=(*plane.result.measurements, angle))
        # Out when the far end of the face leaves the tolerance because of the angle.
        proven = max(0.0, abs(angle.deviation) - uncertainty)
        if result.status != "out" and np.radians(proven) * plane.size_mm > config.tolerance_mm:
            message = f"Makes {measured:.2f}° with {datum.result.name} instead of {nominal:.2f}°."
            result = replace(result, status="out", message=message)
        elif result.status == "out":
            message = (
                f"{result.message[:-1]}, {measured:.2f}° from {datum.result.name} "
                f"instead of {nominal:.2f}°."
            )
            result = replace(result, message=message)
        results.append(result)
    return results


def _angle_deg(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b)), a @ b)))


def _measure_cylinder(
    feature: CadFeature,
    scan: PointDeviations,
    part: IsolatedPart,
    support: SupportPlane | None,
    cad: CadModel,
    config: InspectionConfig,
) -> FeatureResult:
    assert feature.diameter_mm is not None and feature.length_mm is not None
    radius = feature.diameter_mm / 2
    relative = scan.points - feature.point
    along = relative @ feature.direction
    radial = np.linalg.norm(relative - np.outer(along, feature.direction), axis=1)
    if feature.kind == "hole" and _is_filled(
        feature, scan, along, radial, support, part, cad, config
    ):
        return _result(feature, "missing", "The hole is closed, or much smaller than drawn.", 0)

    use = _on_feature(feature, scan, cad) & (np.abs(along) < feature.length_mm / 2)
    # An oversized or misplaced hole can cut deep: keep a generous band.
    use &= np.abs(radial - radius) < max(0.5 * radius, 3 * config.tolerance_mm)
    points = relative[use]
    if len(points) < MIN_FEATURE_POINTS:
        return _result(feature, "not_seen", "Its wall is not visible in the scan.", len(points))

    first = np.cross(feature.direction, np.eye(3)[np.argmin(np.abs(feature.direction))])
    first /= np.linalg.norm(first)
    second = np.cross(feature.direction, first)
    flat = np.stack([points @ first, points @ second], axis=1)
    fit = least_squares(
        lambda x: np.linalg.norm(flat - x[:2], axis=1) - x[2],
        x0=[0.0, 0.0, radius],
        loss="soft_l1",
        f_scale=max(2 * part.noise_mm, 0.02),
    )
    angles = np.arctan2(flat[:, 1] - fit.x[1], flat[:, 0] - fit.x[0])
    arc = np.unique(np.floor((angles + np.pi) / (2 * np.pi) * 24)).size / 24
    if arc < 0.4:
        return _result(feature, "not_seen", "Less than half of its wall is visible.", len(points))

    residual = np.linalg.norm(flat - fit.x[:2], axis=1) - fit.x[2]
    sigma = 1.4826 * float(np.median(np.abs(residual - np.median(residual))))
    # Neighbouring points share their error: count angular sectors, not points.
    covariance = np.linalg.pinv(fit.jac.T @ fit.jac) * sigma**2 * max(1.0, len(flat) / 200)
    spread = 1.96 * np.sqrt(np.diag(covariance))
    diameter = float(2 * fit.x[2])
    shift = float(np.hypot(fit.x[0], fit.x[1]))
    measurements = [
        Measurement(
            "Diameter", feature.diameter_mm, diameter, diameter - feature.diameter_mm,
            float(np.hypot(2 * spread[2], config.accuracy_mm)),
        ),
        Measurement(
            "Position", 0.0, shift, shift,
            float(np.hypot(max(spread[0], spread[1]), config.accuracy_mm)),
        ),
    ]  # fmt: skip
    status = _judge(measurements, config.tolerance_mm)
    message = {
        "ok": "Size and position are right.",
        "uncertain": "Too close to the limit to call with this scan.",
        "out": f"Diameter {diameter:.2f} mm instead of {feature.diameter_mm:.2f} mm, "
        f"centre off by {shift:.2f} mm.",
    }[status]
    return _result(feature, status, message, len(points), tuple(measurements))


def _is_filled(
    feature: CadFeature,
    scan: PointDeviations,
    along: np.ndarray,
    radial: np.ndarray,
    support: SupportPlane | None,
    part: IsolatedPart,
    cad: CadModel,
    config: InspectionConfig,
) -> bool:
    """True when the scan shows a surface closing the middle of the hole."""
    assert feature.length_mm is not None and feature.diameter_mm is not None
    radius = feature.diameter_mm / 2
    # The normal tells a surface that closes the hole from the blurred wall of a smaller one.
    closing = np.abs(scan.normals @ feature.direction) > 0.85
    level = np.abs(along) < feature.length_mm / 2 + max(config.tolerance_mm, 2 * part.noise_mm)
    surface = closing & level
    # The surface around the hole tells how many points a closed hole would have.
    core, inner, outer = 0.6 * radius, 1.25 * radius, 2.0 * radius
    around = int((surface & (radial > inner) & (radial < outer)).sum())
    expected = around * core**2 / (outer**2 - inner**2)
    if expected < MIN_POINTS_ACROSS_HOLE:
        return False
    inside = surface & (radial < core)
    # The floor of a blind hole or of a counterbore is meant to be there.
    foot = scan.foot - feature.point
    foot_radial = np.linalg.norm(
        foot - np.outer(foot @ feature.direction, feature.direction), axis=1
    )
    on_floor = np.abs(cad.triangle_normals[scan.triangle] @ feature.direction) > 0.85
    on_floor &= (foot_radial < radius) & (np.abs(scan.signed_mm) < feature.length_mm / 2)
    inside &= ~on_floor
    if support is not None and abs(float(support.normal @ feature.direction)) > 0.7:
        # At the bottom of a through hole one sees the table, dark and badly measured.
        middle = support.height(feature.point[None])[0]
        inside &= support.height(scan.points) > middle
    return bool(inside.sum() > 0.5 * expected)
