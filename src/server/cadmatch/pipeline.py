"""The whole inspection, from two files to a verdict."""

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import open3d as o3d

from cadmatch import __version__
from cadmatch.cad import CadModel, load_step
from cadmatch.config import InspectionConfig
from cadmatch.defects import (
    Defect,
    find_defects,
    find_gaps,
    find_unexplained,
    flag_scanner_artefacts,
)
from cadmatch.deviation import (
    IN_TOLERANCE,
    PointDeviations,
    SurfaceDeviations,
    measure_points,
    measure_surface,
    overall_size_error,
)
from cadmatch.features import FeatureResult, measure_features
from cadmatch.registration import Registration, register
from cadmatch.scan_io import load_scan
from cadmatch.segmentation import isolate_part

logger = logging.getLogger(__name__)

Verdict = Literal["pass", "fail", "inconclusive"]
Progress = Callable[[int, str], None]

# Share of judged spots that may be too close to call in a part that passes.
MAX_UNCERTAIN_SHARE = 0.05
# One or two bad spots among thousands are chance.
MIN_SCATTERED_SPOTS = 3


@dataclass(frozen=True)
class Statistics:
    """Deviations in millimetres; positive means extra material."""

    # Share (%) of the judged CAD surface measured within tolerance.
    conformity_pct: float
    # Share (%) of the raw scan points within tolerance.
    points_within_tolerance_pct: float
    mean_mm: float
    std_mm: float
    rmse_mm: float
    # 1st and 99th percentiles: the true extremes are always noise.
    min_mm: float
    max_mm: float
    coverage_pct: float
    uncertainty_mm: float
    # How much bigger (+) or smaller (-) the whole part is, in percent.
    overall_size_error_pct: float


@dataclass(frozen=True)
class InspectionResult:
    verdict: Verdict
    reasons: tuple[str, ...]
    statistics: Statistics
    features: tuple[FeatureResult, ...]
    defects: tuple[Defect, ...]
    warnings: tuple[str, ...]
    config: InspectionConfig
    scan_units: str
    noise_mm: float
    cad: CadModel
    registration: Registration
    scan: PointDeviations
    surface: SurfaceDeviations

    def summary(self) -> dict[str, Any]:
        """JSON-safe description, without the heavy geometry."""
        return {
            "engine_version": __version__,
            "verdict": self.verdict,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
            "statistics": asdict(self.statistics),
            "features": [asdict(feature) for feature in self.features],
            "defects": [asdict(defect) for defect in self.defects],
            "settings": {**asdict(self.config), "sensor_accuracy_mm": self.config.accuracy_mm},
            "scan": {
                "units": self.scan_units,
                "noise_mm": self.noise_mm,
                "points_on_part": len(self.scan.points),
                "alignment_residual_mm": self.registration.residual_mm,
                "overlap": self.registration.overlap,
                # Row-major 4x4, takes scan millimetres to CAD coordinates.
                "transform": self.registration.transform.tolist(),
            },
            "part_size_mm": self.cad.size_mm.tolist(),
        }


def inspect(
    step_path: Path,
    scan_path: Path,
    config: InspectionConfig | None = None,
    progress: Progress = lambda percent, stage: None,
) -> InspectionResult:
    """Compare a scan file with a STEP file."""
    config = config or InspectionConfig()
    progress(5, "Reading the CAD model")
    cad = load_step(step_path)
    return inspect_against(cad, scan_path, config, progress)


def inspect_against(
    cad: CadModel,
    scan_path: Path,
    config: InspectionConfig,
    progress: Progress = lambda percent, stage: None,
) -> InspectionResult:
    # Open3D prints recoverable RANSAC notices straight to stdout.
    with o3d.utility.VerbosityContextManager(o3d.utility.VerbosityLevel.Error):
        progress(20, "Reading the scan")
        scan = load_scan(scan_path, cad.diagonal_mm, config)
        progress(30, "Isolating the part")
        part = isolate_part(scan, cad, config.max_scan_points, config.seed)
        config = config.for_noise(part.noise_mm)
        progress(45, "Aligning the scan with the CAD model")
        registration = register(part, cad, config.seed)
        progress(70, "Measuring deviations")
        points = measure_points(part, registration, cad)
        surface = measure_surface(points, part, cad, config)
        progress(80, "Checking holes and planes")
        support = part.support.moved(registration.transform) if part.support else None
        features = measure_features(points, part, support, cad, config)
        found = find_defects(surface, cad)
        closed = {f.name for f in features if f.status == "missing"}
        unexplained = find_unexplained(points, part, support, surface, found, cad, config)
        # A hole reported as closed does not need its filling listed as well.
        defects = found.defects + [d for d in unexplained if d.where not in closed]
        defects = flag_scanner_artefacts(defects, features, config.source)
        gaps = find_gaps(surface, cad, config)

    warnings = []
    if scan.units_were_guessed:
        warnings.append(
            f"The scan file does not declare its unit; '{scan.units}' was assumed from its size."
        )
    if registration.ambiguous:
        warnings.append(
            "The part looks the same in more than one orientation, so a defect may be "
            "reported on its mirror location."
        )
    statistics = _statistics(points, surface, config)
    size_error = statistics.overall_size_error_pct
    # Below this, the scanner's own error could explain the difference.
    if abs(size_error) / 100 * cad.diagonal_mm > max(2 * config.accuracy_mm, 0.5):
        warnings.append(
            f"The whole part measures {abs(size_error):.1f}% "
            f"{'bigger' if size_error > 0 else 'smaller'} than drawn. If photos were used, "
            "check with a ruler that the mat was printed at 100% scale."
        )
    verdict, reasons = _decide(surface, features, defects, found.scattered, gaps, config)
    logger.info("Inspection finished: %s", verdict)
    return InspectionResult(
        verdict=verdict,
        reasons=tuple(reasons),
        statistics=statistics,
        features=tuple(features),
        defects=tuple(defects),
        warnings=tuple(warnings),
        config=config,
        scan_units=scan.units,
        noise_mm=part.noise_mm,
        cad=cad,
        registration=registration,
        scan=points,
        surface=surface,
    )


def _decide(
    surface: SurfaceDeviations,
    features: list[FeatureResult],
    defects: list[Defect],
    scattered: int,
    gaps: list[str],
    config: InspectionConfig,
) -> tuple[Verdict, list[str]]:
    """Fail or pass only what the measurement proves (the rule of ISO 14253-1)."""
    failures = [
        f"{feature.name}: {feature.message}"
        for feature in features
        if feature.status in ("out", "missing")
    ]
    for defect in defects:
        if defect.needs_check:
            continue
        what = "Extra material" if defect.kind == "excess" else "Missing material"
        failures.append(
            f"{what} up to {abs(defect.peak_mm):.2f} mm over {defect.area_mm2 / 100:.1f} cm² "
            f"on {defect.where}."
        )
    if failures:
        return "fail", failures

    if config.accuracy_mm >= config.tolerance_mm:
        return "inconclusive", [
            f"This scan is accurate to about {config.accuracy_mm:g} mm, which cannot prove a "
            f"tolerance of {config.tolerance_mm:g} mm. No larger defect was found."
        ]
    doubts = []
    coverage = float(surface.seen.mean())
    if coverage < config.min_coverage_to_pass:
        doubts.append(
            f"Only {coverage:.0%} of the surface was scanned; "
            f"{config.min_coverage_to_pass:.0%} is needed to pass a part."
        )
    judged = surface.judged
    sure = float((surface.state[judged] == IN_TOLERANCE).mean()) if judged.any() else 0.0
    if sure < 1 - MAX_UNCERTAIN_SHARE:
        doubts.append(f"{1 - sure:.0%} of the scanned surface is too close to the limit to call.")
    unclear = [f.name for f in features if f.status == "uncertain"]
    if unclear:
        doubts.append(f"Too close to the limit to call: {', '.join(unclear)}.")
    if scattered >= MIN_SCATTERED_SPOTS:
        doubts.append(
            "Some spots are out of tolerance, but too few and scattered to tell a small defect "
            "from a scanning error. Scan closer."
        )
    # Holes and bosses are what a drawing cares about most: never pass a part in
    # silence when one of them could not be checked.
    unseen = [f.name for f in features if f.status == "not_seen"]
    crucial = [f.name for f in features if f.status == "not_seen" and f.kind != "plane"]
    if crucial:
        doubts.append(f"Not visible well enough to be checked: {', '.join(crucial)}.")
    if gaps:
        doubts.append(
            f"Part of {', '.join(gaps)} was not scanned, although the area around it was. "
            "Something hid it, or there is a hole that should not be there."
        )
    for name in dict.fromkeys(defect.where for defect in defects if defect.needs_check):
        doubts.append(
            f"{name} looks partly closed. Photos often show a film across holes that are open: "
            "check it by eye."
        )
    if doubts:
        return "inconclusive", doubts
    reasons = [f"Everything that was scanned is within ±{config.tolerance_mm:g} mm."]
    if unseen:
        reasons.append(f"Not scanned, so not checked: {', '.join(unseen)}.")
    return "pass", reasons


def _statistics(
    scan: PointDeviations, surface: SurfaceDeviations, config: InspectionConfig
) -> Statistics:
    judged = surface.judged if surface.judged.any() else surface.seen
    deviation = surface.deviation_mm[judged]
    signed = scan.signed_mm[scan.matched]
    return Statistics(
        conformity_pct=float((np.abs(deviation) <= config.tolerance_mm).mean() * 100),
        points_within_tolerance_pct=float((np.abs(signed) <= config.tolerance_mm).mean() * 100),
        mean_mm=float(deviation.mean()),
        std_mm=float(deviation.std()),
        rmse_mm=float(np.sqrt((deviation**2).mean())),
        min_mm=float(np.percentile(deviation, 1)),
        max_mm=float(np.percentile(deviation, 99)),
        coverage_pct=float(surface.seen.mean() * 100),
        uncertainty_mm=float(np.median(surface.uncertainty_mm[judged])),
        overall_size_error_pct=overall_size_error(surface) * 100,
    )
