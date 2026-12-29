import math
from pathlib import PurePosixPath
from typing import Any

from firebase_admin import firestore
from firebase_functions import storage_fn

from config import BUCKET_NAME


@storage_fn.on_object_finalized(bucket=BUCKET_NAME)
def upload_step(event: storage_fn.CloudEvent) -> None:
    """Register an uploaded CAD model in ``steps``, from the metadata of its file."""
    path = PurePosixPath(event.data.name)
    if path.parent != PurePosixPath("steps"):
        return
    metadata = event.data.metadata or {}
    user = metadata.get("user")
    # The web app used to send "name", so files uploaded before are understood too.
    name = metadata.get("step_name") or metadata.get("name")
    if not user or not name:
        print(f"{path} needs 'user' and 'step_name' in its metadata. Ignoring it.")
        return
    step: dict[str, Any] = {
        "name": name,
        "user": user,
        "description": metadata.get("description") or "",
    }
    tolerance = _tolerance(metadata.get("tolerance_mm"))
    if tolerance is not None:
        step["tolerance_mm"] = tolerance
    firestore.client().collection("steps").document(path.stem).set(step)


def _tolerance(text: str | None) -> float | None:
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and value > 0):
        print(f"Ignoring the invalid tolerance {text!r}.")
        return None
    return value
