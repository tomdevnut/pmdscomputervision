from firebase_admin import auth, firestore
from firebase_functions import https_fn

from _http import CORS, HttpError, handle, json_field, respond
from config import SUPERUSER_LEVEL


@https_fn.on_request(cors=CORS)
def enable_user(request: https_fn.Request) -> https_fn.Response:
    """Let a disabled user sign in again. JSON body: uid."""
    return handle(request, _enable, SUPERUSER_LEVEL)


def _enable(request: https_fn.Request, caller: str) -> https_fn.Response:
    uid = json_field(request, "uid")
    try:
        auth.update_user(uid, disabled=False)
    except auth.UserNotFoundError as error:
        raise HttpError(404, "Not Found: User not found in Firebase Auth.") from error
    firestore.client().collection("users").document(uid).update({"enabled": True})
    return respond(f"User {uid} successfully enabled.")
