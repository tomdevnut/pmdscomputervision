"""Take a scan, inspect it, publish the result, repeat."""

import logging
import signal
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import firebase_admin

from app.repository import Repository, ScanJob
from app.settings import Settings
from cadmatch import artifacts, pipeline
from cadmatch.config import InspectionConfig
from cadmatch.errors import InspectionError

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.from_environment()
    firebase_admin.initialize_app(
        options={"projectId": settings.project_id, "storageBucket": settings.bucket}
    )
    stop, wake = threading.Event(), threading.Event()

    def request_stop(*_: object) -> None:
        logger.info("Stopping after the current scan")
        stop.set()
        wake.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    run(Repository(settings), settings, stop, wake)


def run(
    repository: Repository, settings: Settings, stop: threading.Event, wake: threading.Event
) -> None:
    unsubscribe = repository.watch(wake.set)
    logger.info("Worker %s is waiting for scans", settings.worker_name)
    next_recovery = 0.0
    try:
        while not stop.is_set():
            settings.heartbeat_file.touch()
            if time.monotonic() >= next_recovery:
                next_recovery = time.monotonic() + settings.recovery_seconds
                _recover_uploads(repository)
            # Cleared before looking, so a scan that arrives meanwhile is not missed.
            wake.clear()
            try:
                job = repository.claim_next()
            except Exception:
                logger.exception("Firestore is not reachable")
                job = None
            if job is None:
                wake.wait(settings.poll_seconds)
            else:
                process(repository, settings, job)
    finally:
        unsubscribe()


def _recover_uploads(repository: Repository) -> None:
    try:
        for scan_id in repository.recover_uploads():
            logger.warning("Scan %s: its upload was not registered, recovered it", scan_id)
    except Exception:
        # A safety net must not stop the scans that did arrive.
        logger.exception("Could not look for lost uploads")


def process(repository: Repository, settings: Settings, job: ScanJob) -> None:
    started = time.monotonic()
    logger.info("Scan %s: started", job.scan_id)
    try:
        with (
            _keep_alive(repository, settings, job),
            tempfile.TemporaryDirectory(prefix=f"scan_{job.scan_id}_") as name,
        ):
            folder = Path(name)
            repository.report_progress(job, 2, "Downloading the files")
            step, scan = repository.download(job, folder)
            result = pipeline.inspect(
                step, scan, config_for(job),
                lambda percent, stage: repository.report_progress(job, percent, stage),
            )  # fmt: skip
            repository.report_progress(job, 90, "Drawing the report")
            artifacts.write_all(result, folder, job.name)
            repository.save_result(job, result, folder)
        logger.info(
            "Scan %s: %s in %.0f s", job.scan_id, result.verdict, time.monotonic() - started
        )
    except InspectionError as error:
        logger.warning("Scan %s: %s", job.scan_id, error.code)
        _fail(repository, job, error.message)
    except FileNotFoundError as error:
        logger.warning("Scan %s: %s is missing", job.scan_id, error)
        _fail(repository, job, "The scan or its CAD model has been deleted.")
    except Exception:
        logger.exception("Scan %s: crashed", job.scan_id)
        _fail(repository, job, "The analysis failed for an internal error. Try again later.")


def config_for(job: ScanJob) -> InspectionConfig:
    """Settings chosen when the CAD model and the scan were uploaded."""
    values = {"tolerance_mm": job.tolerance_mm, "source": job.source, "scan_units": job.units}
    try:
        return InspectionConfig.from_mapping({k: v for k, v in values.items() if v is not None})
    except (TypeError, ValueError) as error:
        raise InspectionError(
            "bad_settings", f"The scan settings are not valid: {error}"
        ) from error


def _fail(repository: Repository, job: ScanJob, message: str) -> None:
    try:
        repository.save_failure(job, message)
    except Exception:
        # The scan was deleted meanwhile, or Firestore is down and the lease will expire.
        logger.exception("Scan %s: could not save the failure", job.scan_id)


@contextmanager
def _keep_alive(repository: Repository, settings: Settings, job: ScanJob) -> Iterator[None]:
    """Renew the lease while the inspection computes, so nobody else takes the scan."""
    finished = threading.Event()

    def renew() -> None:
        while not finished.wait(settings.lease_seconds / 3):
            settings.heartbeat_file.touch()
            try:
                repository.renew_lease(job)
            except Exception:
                logger.warning("Scan %s: lease not renewed", job.scan_id)

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield
    finally:
        finished.set()
        thread.join()


if __name__ == "__main__":
    main()
