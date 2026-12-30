"""Everything the worker reads from and writes to Firebase.

``scans/{id}``  status: 0 received, 1 processing, 2 done, -1 error
``stats/{id}``  the result; creating it triggers the push notification
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from firebase_admin import firestore, storage
from google.api_core.exceptions import AlreadyExists
from google.cloud.firestore_v1.base_query import FieldFilter

from app.settings import Settings
from cadmatch import artifacts
from cadmatch.pipeline import InspectionResult

logger = logging.getLogger(__name__)

RECEIVED, PROCESSING, DONE, FAILED = 0, 1, 2, -1

# Younger uploads may still be on their way through the upload trigger. Older ones are
# leftovers: nobody is waiting for them any more.
RECOVERY_WINDOW = (timedelta(minutes=2), timedelta(days=1))

# Suffixes under comparisons/{scan id}, and the local file each one comes from.
UPLOADS = {
    ".ply": (artifacts.SCAN_HEATMAP, "application/octet-stream"),
    ".cad.ply": (artifacts.CAD_HEATMAP, "application/octet-stream"),
    ".report.html": (artifacts.REPORT, "text/html; charset=utf-8"),
}


@dataclass(frozen=True)
class ScanJob:
    scan_id: str
    user_id: str
    step_id: str
    name: str
    tolerance_mm: float | None
    source: str | None
    units: str | None


class Repository:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._db = firestore.client()
        self._bucket = storage.bucket(settings.bucket)
        self._scans = self._db.collection("scans")

    def watch(self, on_change: Callable[[], None]) -> Callable[[], None]:
        """Call back when a scan arrives. Returns the function that stops watching."""
        query = self._scans.where(filter=FieldFilter("status", "==", RECEIVED))
        return query.on_snapshot(lambda *_: on_change()).unsubscribe

    def recover_uploads(self, window: tuple[timedelta, timedelta] = RECOVERY_WINDOW) -> list[str]:
        """Register the uploads whose trigger failed: Firebase does not retry it."""
        youngest, oldest = window
        now, recovered = datetime.now(UTC), []
        for blob in self._bucket.list_blobs(prefix="scans/"):
            path = PurePosixPath(blob.name)
            if path.parent != PurePosixPath("scans") or not (blob.metadata or {}).get("user"):
                continue
            reference = self._scans.document(path.stem)
            if not youngest <= now - blob.time_created <= oldest or reference.get().exists:
                continue
            try:
                reference.create(self._received_scan(blob))
            except AlreadyExists:
                continue
            recovered.append(path.stem)
        return recovered

    def _received_scan(self, blob: Any) -> dict[str, Any]:
        """The document that the process_user_scan function writes; a test compares them."""
        step_id = blob.metadata.get("step")
        step = self._db.document(f"steps/{step_id}").get().to_dict() if step_id else None
        scan = {
            "user": blob.metadata["user"],
            "step": step_id,
            "name": blob.metadata.get("scan_name") or "Untitled scan",
            "timestamp": blob.time_created,
            "progress": 0,
            "status": RECEIVED,
            "source": blob.metadata.get("source"),
            "units": blob.metadata.get("units"),
        }
        if step is None:
            scan["status"] = FAILED
            scan["error"] = "The CAD model of this scan does not exist any more."
        elif step.get("tolerance_mm") is not None:
            scan["tolerance_mm"] = step["tolerance_mm"]
        return scan

    def claim_next(self) -> ScanJob | None:
        """Take the oldest scan nobody is working on. Safe with several workers."""
        received = self._scans.where(filter=FieldFilter("status", "==", RECEIVED)).stream()
        processing = self._scans.where(filter=FieldFilter("status", "==", PROCESSING)).stream()
        waiting = [*received, *(scan for scan in processing if _abandoned(scan.to_dict()))]
        waiting.sort(key=lambda scan: str((scan.to_dict() or {}).get("timestamp", "")))
        for scan in waiting:
            job = self._claim(self._db.transaction(), scan.reference)
            if job is not None:
                return job
        return None

    def _claim(self, transaction: Any, reference: Any) -> ScanJob | None:
        @firestore.transactional
        def run(transaction: Any) -> ScanJob | None:
            snapshot = reference.get(transaction=transaction)
            scan = snapshot.to_dict()
            if not scan:
                return None
            free = scan.get("status") == RECEIVED or (
                scan.get("status") == PROCESSING and _abandoned(scan)
            )
            if not free:
                return None
            attempts = int(scan.get("attempts", 0)) + 1
            if attempts > self._settings.max_attempts:
                message = "The analysis stopped several times on this scan. Try scanning again."
                transaction.update(reference, {"status": FAILED, "error": message})
                return None
            transaction.update(
                reference,
                {
                    "status": PROCESSING,
                    "progress": 0,
                    "attempts": attempts,
                    "worker": self._settings.worker_name,
                    "lease_until": self._lease(),
                    "error": None,
                },
            )
            return ScanJob(
                scan_id=reference.id,
                user_id=scan.get("user") or "",
                step_id=scan.get("step") or "",
                name=scan.get("name") or reference.id,
                tolerance_mm=scan.get("tolerance_mm"),
                source=scan.get("source"),
                units=scan.get("units"),
            )

        return run(transaction)

    def report_progress(self, job: ScanJob, percent: int, stage: str) -> None:
        self._scans.document(job.scan_id).update(
            {"progress": percent, "stage": stage, "lease_until": self._lease()}
        )

    def renew_lease(self, job: ScanJob) -> None:
        self._scans.document(job.scan_id).update({"lease_until": self._lease()})

    def download(self, job: ScanJob, folder: Path) -> tuple[Path, Path]:
        """Fetch the CAD model and the scan. Raises FileNotFoundError if one is gone."""
        step, scan = folder / "part.step", folder / "scan.ply"
        for source, target in (
            (f"steps/{job.step_id}.step", step),
            (f"scans/{job.scan_id}.ply", scan),
        ):
            blob = self._bucket.get_blob(source)
            if blob is None:
                raise FileNotFoundError(source)
            blob.download_to_filename(str(target))
            if target.stat().st_size != blob.size:
                raise OSError(f"{source} was only partly downloaded")
        return step, scan

    def save_result(self, job: ScanJob, result: InspectionResult, folder: Path) -> None:
        for suffix, (name, content_type) in UPLOADS.items():
            blob = self._bucket.blob(f"comparisons/{job.scan_id}{suffix}")
            blob.upload_from_filename(str(folder / name), content_type=content_type)
        batch = self._db.batch()
        batch.set(self._db.collection("stats").document(job.scan_id), stats_document(job, result))
        # Together with the stats: a finished scan always has a result to show.
        batch.update(
            self._scans.document(job.scan_id),
            {"status": DONE, "progress": 100, "stage": "", "verdict": result.verdict},
        )
        batch.commit()

    def save_failure(self, job: ScanJob, message: str) -> None:
        self._scans.document(job.scan_id).update({"status": FAILED, "stage": "", "error": message})

    def _lease(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self._settings.lease_seconds)


def _abandoned(scan: dict[str, Any] | None) -> bool:
    lease = (scan or {}).get("lease_until")
    return lease is None or lease < datetime.now(UTC)


def stats_document(job: ScanJob, result: InspectionResult) -> dict[str, Any]:
    """The contract with the mobile and web apps. Lengths in mm, shares in percent."""
    stats, summary = result.statistics, result.summary()
    return {
        "user": job.user_id,
        "step": job.step_id,
        "verdict": result.verdict,
        "reasons": summary["reasons"],
        "warnings": summary["warnings"],
        "accuracy": stats.conformity_pct,
        "ppwt": stats.points_within_tolerance_pct,
        "avg_deviation": stats.mean_mm,
        "std_deviation": stats.std_mm,
        "min_deviation": stats.min_mm,
        "max_deviation": stats.max_mm,
        "rmse": stats.rmse_mm,
        "coverage": stats.coverage_pct,
        "uncertainty": stats.uncertainty_mm,
        "tolerance": result.config.tolerance_mm,
        "features": [_plain(feature) for feature in summary["features"]],
        # Firestore documents are limited to 1 MB; nobody reads a hundred defects.
        "defects": [_plain_defect(defect) for defect in summary["defects"][:25]],
        "engine_version": summary["engine_version"],
        "completed_at": firestore.SERVER_TIMESTAMP,
    }


def _plain(feature: dict[str, Any]) -> dict[str, Any]:
    """Firestore stores lists and dicts only, so tuples become lists."""
    return {
        **feature,
        "measurements": list(feature["measurements"]),
        "position": list(feature["position"]),
    }


def _plain_defect(defect: dict[str, Any]) -> dict[str, Any]:
    return {**defect, "position": list(defect["position"])}
