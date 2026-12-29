from firebase_admin import auth, firestore
from firebase_functions import https_fn

from _http import CORS, HttpError, handle, json_field, respond
from _user_utils import managed_user_level
from config import SUPERUSER_LEVEL


@https_fn.on_request(cors=CORS)
def disable_user(request: https_fn.Request) -> https_fn.Response:
    """Stop a user from signing in, keeping their data. JSON body: uid."""
    return handle(request, _disable, SUPERUSER_LEVEL)


def _disable(request: https_fn.Request, caller: str) -> https_fn.Response:
    uid = json_field(request, "uid")
    db = firestore.client()
    managed_user_level(db, uid)
    try:
        auth.update_user(uid, disabled=True)
        auth.revoke_refresh_tokens(uid)
    except auth.UserNotFoundError as error:
        raise HttpError(404, "Not Found: User not found in Firebase Auth.") from error
    db.collection("users").document(uid).update({"enabled": False})
    return respond(f"User {uid} successfully disabled.")
