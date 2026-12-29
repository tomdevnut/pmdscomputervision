"""Photos or videos of a part on the printed mat -> 3D model in millimetres."""

import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import open3d as o3d

from cadmatch.errors import InspectionError
from cadmatch.photos.scale import MatViews, Similarity, find_mat, fit_similarity

logger = logging.getLogger(__name__)

PHOTO_SUFFIXES = {".jpg", ".jpeg", ".heic", ".heif", ".png"}
VIDEO_SUFFIXES = {".mov", ".mp4", ".m4v"}
MIN_PHOTOS = 20

_SOURCE = Path(__file__).with_name("photoscan.swift")
_build_lock = threading.Lock()

Progress = Callable[[int, str], None]


@dataclass(frozen=True)
class Reconstruction:
    model: Path  # PLY mesh, millimetres, z up from the mat
    photos: Path  # folder of the pictures that were used
    views: MatViews
    # Points matched between pictures, with colours: PLY, before scaling.
    sparse: Path
    to_mm: Similarity


def unavailable_reason() -> str | None:
    """Why photos cannot be used on this computer, or None when they can."""
    if platform.system() != "Darwin":
        return "Turning photos into 3D needs a Mac. Upload a 3D scan instead."
    if platform.machine() != "arm64":
        return "Turning photos into 3D needs a Mac with Apple silicon. Upload a 3D scan instead."
    if shutil.which("swiftc") is None:
        return (
            "Turning photos into 3D needs Apple's command line tools: run xcode-select --install."
        )
    return None


def reconstruct(
    files: list[Path], workdir: Path, progress: Progress, detail: str = "full"
) -> Reconstruction:
    reason = unavailable_reason()
    if reason:
        raise InspectionError("photos_unavailable", reason)
    progress(2, "Preparing the photo engine")
    tool = _tool()
    photos = workdir / "photos"
    shutil.rmtree(photos, ignore_errors=True)
    _run(
        [tool, "prepare", photos, *files],
        lambda f: progress(4 + round(8 * f), "Picking the sharpest pictures"),
    )
    pictures = sorted(photos.glob("*.jpg"))
    if len(pictures) < MIN_PHOTOS:
        raise InspectionError(
            "too_few_photos",
            f"Only {len(pictures)} pictures; at least {MIN_PHOTOS} are needed. Walk all the way "
            "around the part twice, once low and once from above.",
        )
    # Checked first: it takes seconds, while the reconstruction takes minutes.
    progress(13, "Looking for the printed mat")
    views = find_mat(pictures)

    output = workdir / "reconstruction"
    shutil.rmtree(output, ignore_errors=True)
    from_video = [file.suffix.lower() in VIDEO_SUFFIXES for file in files] == [True]
    _run(
        [tool, "reconstruct", photos, output, detail, *(["sequential"] if from_video else [])],
        lambda f: progress(16 + round(76 * f), "Building the 3D model from the pictures"),
    )
    progress(94, "Measuring the real size")
    cameras = output / "cameras.json"
    to_mm = _scale_from_mat(cameras, views)
    model = workdir / "model.ply"
    _write_model(output / "model", to_mm, model)
    return Reconstruction(model, photos, views, output / "sparse.ply", to_mm)


def _scale_from_mat(cameras: Path, views: MatViews) -> Similarity:
    if not cameras.is_file():
        raise _failed("the camera positions are missing")
    recovered = {c["photo"]: np.array(c["translation"]) for c in json.loads(cameras.read_text())}
    common = sorted(recovered.keys() & views.cameras.keys())
    if len(common) < 8:
        raise InspectionError(
            "photos_do_not_overlap",
            f"Only {len(common)} pictures could be connected to each other. Take more, moving in "
            "small steps, with even light and no reflections.",
        )
    return fit_similarity(
        np.array([recovered[name] for name in common]),
        np.array([views.cameras[name].position for name in common]),
    )


def _write_model(folder: Path, to_mm: Similarity, destination: Path) -> None:
    source = next(iter(sorted(folder.glob("*.obj"))), None)
    if source is None:
        raise _failed("no model was written")
    mesh = o3d.io.read_triangle_mesh(str(source))
    if len(mesh.triangles) == 0:
        raise _failed("the model is empty")
    result = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(to_mm.apply(np.asarray(mesh.vertices))), mesh.triangles
    )
    result.merge_close_vertices(1e-6)
    o3d.io.write_triangle_mesh(str(destination), result)
    logger.info("Model scaled with an error of %.2f mm on the cameras", to_mm.error_mm)


def _failed(detail: str) -> InspectionError:
    return InspectionError(
        "reconstruction_failed",
        f"The pictures could not be turned into a 3D model ({detail}). Use even light, avoid "
        "reflections (a light coat of matting spray helps on bare metal) and take more pictures.",
    )


def _tool() -> Path:
    """Compile the Swift helper once per version of its source."""
    digest = hashlib.sha256(_SOURCE.read_bytes()).hexdigest()[:12]
    tool = Path.home() / "Library/Caches/cadmatch" / f"photoscan-{digest}"
    with _build_lock:
        if not tool.is_file():
            tool.parent.mkdir(parents=True, exist_ok=True)
            build_swift([_SOURCE], tool)
    return tool


def build_swift(sources: list[Path], binary: Path) -> None:
    # Written elsewhere first: an interrupted build must not leave half a program.
    fresh = binary.with_suffix(f".{os.getpid()}")
    errors = []
    for sdk in _sdks():
        command = ["swiftc", "-O", "-sdk", sdk, *map(str, sources), "-o", str(fresh)]
        build = subprocess.run(command, capture_output=True, text=True, check=False)
        if build.returncode == 0:
            fresh.replace(binary)
            return
        errors.append(build.stderr[-600:])
    logger.error("Swift build failed: %s", "\n".join(errors))
    raise InspectionError(
        "photos_unavailable",
        "The photo engine could not be compiled. Update Apple's command line tools and retry.",
    )


def _sdks() -> list[str]:
    """The active SDK first, then the others: after an update, compiler and SDK can disagree."""
    active = subprocess.run(
        ["xcrun", "--show-sdk-path"], capture_output=True, text=True, check=False
    ).stdout.strip()
    others = sorted(Path("/Library/Developer/CommandLineTools/SDKs").glob("MacOSX*.sdk"))
    real = [str(path) for path in reversed(others) if not path.is_symlink()]
    return [sdk for sdk in dict.fromkeys([active, *real]) if sdk]


def _run(command: list[object], on_progress: Callable[[float], None]) -> None:
    message = "the photo engine stopped"
    with subprocess.Popen(
        [str(part) for part in command],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as process:
        assert process.stdout is not None
        for line in process.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event["event"] == "progress":
                on_progress(float(event["fraction"]))
            elif event["event"] == "error":
                message = event["message"]
    if process.returncode != 0:
        logger.error("photoscan failed: %s", message)
        raise _failed(message)
