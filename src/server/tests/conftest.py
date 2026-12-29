"""Shared virtual scans. Building them takes most of the test time, so they are cached."""

from pathlib import Path

import cadquery as cq
import pytest

from cadmatch import demo, simulate
from cadmatch.cad import CadModel, build_cad_model
from cadmatch.simulate import ScannerSpec

# A lighter version of the photo-quality scanner: the same accuracy, fewer points.
FAST = ScannerSpec("photogrammetry", 400, 300, 331.0, 32, 0.15, 0.03, 0.03, 0.005)


@pytest.fixture(scope="session")
def bracket() -> CadModel:
    return build_cad_model(demo.bracket())


@pytest.fixture(scope="session")
def step_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("cad") / "bracket.step"
    cq.exporters.export(cq.Workplane(obj=demo.bracket()), str(path))
    return path


@pytest.fixture(scope="session")
def make_scan(tmp_path_factory: pytest.TempPathFactory):
    folder = tmp_path_factory.mktemp("scans")

    return _scan_maker(folder)


@pytest.fixture(scope="session")
def make_shape_scan(tmp_path_factory: pytest.TempPathFactory):
    """Scan any CAD shape: make_shape_scan(name, shape)."""
    folder = tmp_path_factory.mktemp("shapes")

    def make(name: str, shape: cq.Shape) -> Path:
        path = folder / f"{name}.ply"
        frames = simulate.simulate_frames(shape, FAST, 3)
        simulate.write_scan_ply(str(path), *simulate.frames_to_cloud(frames))
        return path

    return make


def _scan_maker(folder: Path):
    def make(key: str, seed: int = 3, spec: ScannerSpec = FAST) -> Path:
        path = folder / f"{key}_{spec.name}_{spec.frames}_{seed}.ply"
        if not path.exists():
            frames = simulate.simulate_frames(demo.demo_part(key).build(), spec, seed)
            simulate.write_scan_ply(str(path), *simulate.frames_to_cloud(frames))
        return path

    return make
