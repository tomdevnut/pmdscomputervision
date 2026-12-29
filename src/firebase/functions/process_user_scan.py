from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from firebase_admin import firestore
from firebase_functions import storage_fn
from google.api_core.exceptions import AlreadyExists

from config import BUCKET_NAME, STATUS_FAILED, STATUS_RECEIVED


@storage_fn.on_object_finalized(bucket=BUCKET_NAME)
def process_user_scan(event: storage_fn.CloudEvent) -> None:
    """Queue an uploaded scan for analysis by creating its document in ``scans``.

    The backend worker watches that collection, so nothing else has to be called.
    """
    path = PurePosixPath(event.data.name)
    if path.parent != PurePosixPath("scans"):
        return
    metadata = event.data.metadata or {}
    user, step_id = metadata.get("user"), metadata.get("step")
    if not user:
        print(f"{path} has no owner in its metadata. Ignoring it.")
        return

    db = firestore.client()
    step = db.collection("steps").document(step_id).get().to_dict() if step_id else None
    scan: dict[str, Any] = {
        "user": user,
        "step": step_id,
        "name": metadata.get("scan_name") or "Untitled scan",
        "timestamp": datetime.fromisoformat(event.data.time_created),
        "progress": 0,
        "status": STATUS_RECEIVED,
        # How the scan was taken decides how far its measurements can be trusted.
        "source": metadata.get("source"),
        "units": metadata.get("units"),
    }
    if step is None:
        scan["status"] = STATUS_FAILED
        scan["error"] = "The CAD model of this scan does not exist any more."
    elif step.get("tolerance_mm") is not None:
        scan["tolerance_mm"] = step["tolerance_mm"]
    try:
        # Events can be delivered twice. A plain write would restart a finished scan.
        db.collection("scans").document(path.stem).create(scan)
    except AlreadyExists:
        print(f"Scan {path.stem} was already registered.")
