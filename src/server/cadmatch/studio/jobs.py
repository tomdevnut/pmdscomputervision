"""Runs inspections one at a time in the background."""

import logging
import queue
import shutil
import threading
from dataclasses import replace
from pathlib import Path

from cadmatch import artifacts, pipeline
from cadmatch.config import InspectionConfig
from cadmatch.errors import InspectionError
from cadmatch.photos import neural
from cadmatch.photos.reconstruct import (
    PHOTO_SUFFIXES,
    VIDEO_SUFFIXES,
    Reconstruction,
    reconstruct,
)
from cadmatch.studio.store import Store

logger = logging.getLogger(__name__)

STEP_NAME = "part.step"


class JobRunner:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._queue: queue.Queue[str] = queue.Queue()
        # What the last session left halfway starts again.
        for inspection in reversed(store.all()):
            if inspection.status in ("queued", "running"):
                self.submit(inspection.id)
            elif inspection.status == "done" and inspection.stage:
                # Closed while drawing the photorealistic view: go without it.
                self._clean_up(inspection.id)
        threading.Thread(target=self._loop, name="inspections", daemon=True).start()

    def submit(self, inspection_id: str) -> None:
        self._store.update(
            inspection_id, status="queued", progress=0, stage="Waiting its turn", error=None
        )
        self._queue.put(inspection_id)

    def wait_until_idle(self) -> None:
        self._queue.join()

    def _loop(self) -> None:
        while True:
            inspection_id = self._queue.get()
            try:
                self._run(inspection_id)
            except KeyError:
                logger.info("Inspection %s was deleted before it ran", inspection_id)
            except Exception:
                # For example a full disk. The next inspections must still run.
                logger.exception("The state of inspection %s could not be saved", inspection_id)
            finally:
                self._queue.task_done()

    def _run(self, inspection_id: str) -> None:
        store = self._store
        inspection = store.update(inspection_id, status="running", stage="Starting")
        folder = store.folder(inspection_id)

        def progress(percent: int, stage: str) -> None:
            store.update(inspection_id, progress=percent, stage=stage)

        try:
            config = InspectionConfig.from_mapping(inspection.settings)
            files = [folder / "input" / name for name in inspection.inputs]
            photos: Reconstruction | None = None
            if _are_photos(files):
                # Reconstruction takes most of the time: give it most of the bar.
                photos = reconstruct(files, folder, lambda p, s: progress(round(p * 0.7), s))
                scan = photos.model
                config = replace(config, scan_units="mm")
                offset, share = 70, 0.3
            else:
                scan, offset, share = files[0], 0, 1.0
            result = pipeline.inspect(
                folder / "input" / STEP_NAME, scan, config,
                lambda p, s: progress(offset + round(p * share), s),
            )  # fmt: skip
            progress(offset + round(90 * share), "Drawing the report")
            artifacts.write_all(result, folder, inspection.title)
            store.update(
                inspection_id, status="done", progress=100, stage="", verdict=result.verdict
            )
            if photos is not None:
                self._finish_photos(inspection_id, photos, folder)
        except InspectionError as error:
            store.update(inspection_id, status="error", stage="", error=error.message)
        except Exception:
            logger.exception("Inspection %s crashed", inspection_id)
            store.update(
                inspection_id, status="error", stage="",
                error="Something went wrong inside the program. The terminal shows the details.",
            )  # fmt: skip

    def _finish_photos(self, inspection_id: str, photos: Reconstruction, folder: Path) -> None:
        """The verdict is already out: whatever fails here must not touch it."""
        try:
            if neural.is_available():
                self._store.update(inspection_id, stage="Building the photorealistic view")
                neural.train(photos, folder, folder / "splat.ply")
        except Exception:
            logger.exception("Inspection %s has no photorealistic view", inspection_id)
        finally:
            self._clean_up(inspection_id)

    def _clean_up(self, inspection_id: str) -> None:
        for name in ("photos", "reconstruction", "splat"):
            shutil.rmtree(self._store.folder(inspection_id) / name, ignore_errors=True)
        self._store.update(inspection_id, stage="")


def _are_photos(files: list[Path]) -> bool:
    return all(file.suffix.lower() in PHOTO_SUFFIXES | VIDEO_SUFFIXES for file in files)
