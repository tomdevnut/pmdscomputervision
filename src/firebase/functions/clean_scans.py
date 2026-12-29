from firebase_admin import firestore, storage
from firebase_functions import https_fn

from _http import CORS, handle, respond
from config import BUCKET_NAME, SUPERUSER_LEVEL


@https_fn.on_request(cors=CORS)
def clean_scans(request: https_fn.Request) -> https_fn.Response:
    """Delete every scan and every result of every user."""
    return handle(request, _clean, SUPERUSER_LEVEL)


def _clean(request: https_fn.Request, caller: str) -> https_fn.Response:
    print(f"User {caller} is deleting all scans.")
    db, bucket = firestore.client(), storage.bucket(BUCKET_NAME)
    files = 0
    for prefix in ("comparisons/", "scans/"):
        for blob in bucket.list_blobs(prefix=prefix):
            blob.delete()
            files += 1
    counts = {}
    for name in ("scans", "stats"):
        documents = list(db.collection(name).list_documents())
        writer = db.bulk_writer()
        for document in documents:
            writer.delete(document)
        writer.close()
        counts[f"deleted_{name}_docs"] = len(documents)
    return respond("Successfully deleted all data!", {"deleted_files": files, **counts})
