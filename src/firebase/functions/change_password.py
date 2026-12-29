from firebase_admin import auth, firestore
from firebase_functions import https_fn

from _http import CORS, HttpError, handle, json_field, respond
from _user_utils import notify
from config import SUPERUSER_LEVEL


@https_fn.on_request(cors=CORS)
def change_password(request: https_fn.Request) -> https_fn.Response:
    """Set another user's password and sign them out. JSON body: uid, new_password."""
    return handle(
        request,
        _change,
        SUPERUSER_LEVEL,
        denied="Forbidden: You do not have permission to change other users' passwords.",
    )


def _change(request: https_fn.Request, caller: str) -> https_fn.Response:
    uid, password = json_field(request, "uid"), json_field(request, "new_password")
    db = firestore.client()
    profile = db.collection("users").document(uid).get().to_dict() or {}
    # Otherwise one superuser could take over the account of another.
    if uid != caller and profile.get("level", 0) >= SUPERUSER_LEVEL:
        raise HttpError(403, "Forbidden: Superusers cannot be modified.")
    try:
        auth.update_user(uid, password=password)
        auth.revoke_refresh_tokens(uid)
    except auth.UserNotFoundError as error:
        raise HttpError(404, f"User with UID '{uid}' not found.") from error
    except ValueError as error:
        raise HttpError(400, f"Bad Request: {error}") from error
    notify(
        db,
        uid,
        "Session ended",
        "Your password has been changed by an administrator. Please log in again.",
    )
    return respond("Password updated and sessions revoked successfully.")
