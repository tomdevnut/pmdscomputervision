from pathlib import PurePosixPath

from firebase_admin import firestore
from firebase_functions import storage_fn
from google.cloud.firestore_v1.base_query import FieldFilter

from config import BUCKET_NAME


@storage_fn.on_object_deleted(bucket=BUCKET_NAME)
def delete_step(event: storage_fn.CloudEvent) -> None:
    """Forget a deleted CAD model. Its scans stay, no longer linked to it."""
    path = PurePosixPath(event.data.name)
    if path.parent != PurePosixPath("steps"):
        return
    db = firestore.client()
    db.collection("steps").document(path.stem).delete()
    linked = FieldFilter("step", "==", path.stem)
    for scan in db.collection("scans").where(filter=linked).stream():
        scan.reference.update({"step": None})
