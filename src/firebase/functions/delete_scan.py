from pathlib import PurePosixPath

from firebase_admin import firestore, storage
from firebase_functions import storage_fn

from _user_utils import delete_scan_data
from config import BUCKET_NAME


@storage_fn.on_object_deleted(bucket=BUCKET_NAME)
def delete_scan(event: storage_fn.CloudEvent) -> None:
    """When a scan file is deleted, delete its documents, heatmaps and report too."""
    path = PurePosixPath(event.data.name)
    if path.parent == PurePosixPath("scans"):
        delete_scan_data(firestore.client(), storage.bucket(event.data.bucket), path.stem)
