from firebase_admin import auth, firestore, storage
from firebase_functions import https_fn
from google.cloud.firestore_v1.base_query import FieldFilter

from _http import CORS, HttpError, handle, json_field, respond
from _user_utils import delete_scan_data, managed_user_level
from config import BUCKET_NAME, SUPERUSER_LEVEL


@https_fn.on_request(cors=CORS)
def delete_user(request: https_fn.Request) -> https_fn.Response:
    """Delete a user with their scans, results and CAD models. JSON body: uid."""
    return handle(request, _delete, SUPERUSER_LEVEL)


def _delete(request: https_fn.Request, caller: str) -> https_fn.Response:
    uid = json_field(request, "uid")
    if uid == caller:
        raise HttpError(403, "Forbidden: Cannot delete yourself.")
    db, bucket = firestore.client(), storage.bucket(BUCKET_NAME)
    managed_user_level(db, uid)
    try:
        auth.delete_user(uid)
    except auth.UserNotFoundError:
        print(f"User {uid} has no login; deleting the data only.")

    owned = FieldFilter("user", "==", uid)
    scans = [doc.id for doc in db.collection("scans").where(filter=owned).stream()]
    for scan_id in scans:
        _delete_file(bucket, f"scans/{scan_id}.ply")
        delete_scan_data(db, bucket, scan_id)
    # Deleting the file triggers delete_step, which also cleans up Firestore.
    steps = [doc.id for doc in db.collection("steps").where(filter=owned).stream()]
    for step_id in steps:
        _delete_file(bucket, f"steps/{step_id}.step")
        db.collection("steps").document(step_id).delete()

    db.collection("fcm_tokens").document(uid).delete()
    # Last, so that a failure above can be retried from the users page.
    db.collection("users").document(uid).delete()
    return respond(
        f"User {uid} and all associated data successfully deleted.",
        {"deleted_scans_count": len(scans), "deleted_steps_count": len(steps)},
    )


def _delete_file(bucket, path: str) -> None:
    blob = bucket.blob(path)
    if blob.exists():
        blob.delete()
