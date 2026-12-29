"""Inspection settings. Every length is in millimetres."""

from dataclasses import dataclass, fields, replace
from typing import Any, Literal

ScanUnits = Literal["auto", "m", "cm", "mm", "in"]
CaptureSource = Literal["unknown", "lidar", "photogrammetry", "structured_light"]

UNIT_TO_MM: dict[str, float] = {"m": 1000.0, "cm": 10.0, "mm": 1.0, "in": 25.4}

# Systematic error (95 %) assumed for each capture method when the caller does
# not supply a calibrated value. Averaging many points removes random noise but
# never this part, so it bounds what a scan can prove. These are conservative
# starting points, not a calibration: measure a reference part to replace them.
DEFAULT_SENSOR_ACCURACY_MM: dict[str, float] = {
    "lidar": 3.0,
    "photogrammetry": 0.4,
    "structured_light": 0.05,
    # Never better than a method we know: see for_noise().
    "unknown": 0.4,
}
# Scatter reveals a scan worse than its method should give, or a coarse scanner when
# nobody says which one was used; in that case there is more reason for caution.
ACCURACY_PER_NOISE = 3.0
ACCURACY_PER_NOISE_IF_UNKNOWN = 5.0


@dataclass(frozen=True)
class InspectionConfig:
    """Everything a caller may change about an inspection."""

    tolerance_mm: float = 1.0
    scan_units: ScanUnits = "auto"
    source: CaptureSource = "unknown"
    # None picks DEFAULT_SENSOR_ACCURACY_MM[source].
    sensor_accuracy_mm: float | None = None
    # Below this share of the CAD surface a scan can fail a part but not pass it.
    min_coverage_to_pass: float = 0.35
    surface_samples: int = 30_000
    max_scan_points: int = 400_000
    seed: int = 0

    def __post_init__(self) -> None:
        if not self.tolerance_mm > 0:
            raise ValueError(f"tolerance_mm must be positive, got {self.tolerance_mm}")
        if self.scan_units not in ("auto", *UNIT_TO_MM):
            raise ValueError(f"unknown scan_units {self.scan_units!r}")
        if self.source not in DEFAULT_SENSOR_ACCURACY_MM:
            raise ValueError(f"unknown source {self.source!r}")
        if self.sensor_accuracy_mm is not None and self.sensor_accuracy_mm < 0:
            raise ValueError("sensor_accuracy_mm cannot be negative")
        if not 0 <= self.min_coverage_to_pass <= 1:
            raise ValueError("min_coverage_to_pass must be between 0 and 1")
        if self.surface_samples < 1000 or self.max_scan_points < 1000:
            raise ValueError("surface_samples and max_scan_points must be at least 1000")

    @property
    def accuracy_mm(self) -> float:
        """Systematic sensor error in force for this inspection."""
        if self.sensor_accuracy_mm is not None:
            return self.sensor_accuracy_mm
        return DEFAULT_SENSOR_ACCURACY_MM[self.source]

    def for_noise(self, noise_mm: float) -> "InspectionConfig":
        """The same settings, trusting a noisy scan less. A calibrated value is kept."""
        if self.sensor_accuracy_mm is not None:
            return self
        unknown = self.source == "unknown"
        factor = ACCURACY_PER_NOISE_IF_UNKNOWN if unknown else ACCURACY_PER_NOISE
        accuracy = max(self.accuracy_mm, factor * noise_mm)
        return replace(self, sensor_accuracy_mm=accuracy)

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> "InspectionConfig":
        """Build a config from untrusted input, rejecting unknown keys."""
        known = {field.name for field in fields(cls)}
        unknown = sorted(set(values) - known)
        if unknown:
            raise ValueError(f"unknown inspection settings: {', '.join(unknown)}")
        return cls(**values)
