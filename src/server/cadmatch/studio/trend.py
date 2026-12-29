"""Statistical process control: is the production drifting, before parts go bad?"""

from collections import defaultdict
from typing import Any

import numpy as np

from cadmatch.studio.store import Inspection, Store

# Capability indices from fewer parts than this are mostly luck.
MIN_PARTS_FOR_CPK = 5
GOOD_CPK = 1.33


def part_trend(store: Store, part_id: str) -> dict[str, Any]:
    """Every measured dimension across all the inspected copies of one part."""
    finished = [i for i in store.all() if i.part_id == part_id and i.status == "done"]
    finished.reverse()
    series: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for inspection in finished:
        summary = store.summary(inspection.id)
        if summary is None:
            continue
        for feature in summary["features"]:
            for measurement in feature["measurements"]:
                if measurement["unit"] == "mm":
                    key = f"{feature['name']} – {measurement['label'].lower()}"
                    series[key].append(_sample(inspection, measurement, summary))
    dimensions = [
        {"name": name, "samples": samples, **_capability(samples)}
        for name, samples in series.items()
    ]
    # The most worrying dimension first.
    dimensions.sort(key=lambda d: d["cpk"] if d["cpk"] is not None else np.inf)
    return {"part_id": part_id, "inspected": len(finished), "dimensions": dimensions}


def _sample(
    inspection: Inspection, measurement: dict[str, Any], summary: dict[str, Any]
) -> dict[str, Any]:
    return {
        "id": inspection.id,
        "title": inspection.title,
        "created": inspection.created,
        "deviation": measurement["deviation"],
        "uncertainty": measurement["uncertainty"],
        "tolerance": summary["settings"]["tolerance_mm"],
        # Position and tilt are distances: they can only grow away from zero.
        "one_sided": measurement["nominal"] == 0 and measurement["label"] != "Offset",
    }


def _capability(samples: list[dict[str, Any]]) -> dict[str, Any]:
    values = np.array([s["deviation"] for s in samples])
    limit = samples[-1]["tolerance"]
    one_sided = samples[0]["one_sided"]
    mean = float(values.mean())
    result: dict[str, Any] = {
        "mean": mean, "std": None, "cpk": None, "capable": None,
        "tolerance": limit, "one_sided": one_sided,
    }  # fmt: skip
    if len(values) < MIN_PARTS_FOR_CPK:
        return result
    std = float(values.std(ddof=1))
    margin = limit - mean if one_sided else limit - abs(mean)
    # Identical values would give an infinite index, which JSON cannot carry.
    cpk = float(np.clip(margin / max(3 * std, 1e-6), -10, 10))
    return {**result, "std": std, "cpk": cpk, "capable": cpk >= GOOD_CPK}
