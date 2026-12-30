"""The apps read what the worker writes: keep the two sides from drifting apart."""

import json
import re
from pathlib import Path

import numpy as np
import pytest

from cadmatch import palette
from cadmatch.config import InspectionConfig
from cadmatch.pipeline import inspect_against

pytest.importorskip("firebase_admin")
from app.repository import ScanJob, stats_document

ROOT = Path(__file__).parents[3]
FLUTTER = ROOT / "src/flutter"
FIXTURE = FLUTTER / "cad_match/test/fixtures/stats.json"
JOB = ScanJob("scan-1", "user-1", "step-1", "Part", 1.0, "photogrammetry", "m")


def shape(value):
    """Structure without values: keys and types only."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [shape(value[0])] if value else []
    return "number" if isinstance(value, int | float) else type(value).__name__


def test_stats_document_matches_the_fixture_of_the_apps(bracket, make_scan):
    result = inspect_against(
        bracket, make_scan("small_hole"), InspectionConfig(source="photogrammetry")
    )
    document = stats_document(JOB, result)
    del document["completed_at"]  # a server-side timestamp
    text = json.dumps(document, indent=2, allow_nan=False)
    if not FIXTURE.exists():
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(text + "\n")
    assert shape(json.loads(text)) == shape(json.loads(FIXTURE.read_text()))


def test_shared_files_are_identical():
    studio = ROOT / "src/server/cadmatch/studio/static"
    web = FLUTTER / "cad_match_webapp/web/viewer"
    pairs = [
        (studio / "viewer.js", web / "viewer.js"),
        (studio / "warp.js", web / "warp.js"),
        (studio / "vendor/three.bundle.js", web / "vendor/three.bundle.js"),
        (
            FLUTTER / "cad_match/lib/scan_result.dart",
            FLUTTER / "cad_match_webapp/lib/scan_result.dart",
        ),
    ]
    for source, copy in pairs:
        assert source.read_bytes() == copy.read_bytes(), f"run `make sync`: {copy} is stale"


def test_every_viewer_uses_the_same_colours():
    script = (ROOT / "src/server/cadmatch/studio/static/viewer.js").read_text()
    block = script.split("PALETTE = [")[1].split("];")[0]
    stops = [[float(n) for n in row.split(",")] for row in re.findall(r"\[([^\]]+)\]", block)]
    np.testing.assert_allclose(stops, palette._STOPS)

    legend = (FLUTTER / "cad_match/lib/screens/ply_viewer_page.dart").read_text()
    colors = [int(c, 16) for c in re.findall(r"Color\(0xFF([0-9A-F]{6})\)", legend)]
    assert colors == [int(r) << 16 | int(g) << 8 | int(b) for _, r, g, b in palette._STOPS]
