from firebase_admin import firestore
from firebase_functions import https_fn

from _http import CORS, handle, json_field, respond


@https_fn.on_request(cors=CORS)
def save_fcm_token(request: https_fn.Request) -> https_fn.Response:
    """Remember the caller's device for push notifications. JSON body: fcm_token."""
    return handle(request, _save)


def _save(request: https_fn.Request, caller: str) -> https_fn.Response:
    token = json_field(request, "fcm_token")
    db = firestore.client()
    # Not in the profile: other users can read profiles, and a token is private.
    db.collection("fcm_tokens").document(caller).set({"token": token})
    db.collection("users").document(caller).update({"fcm_token": firestore.DELETE_FIELD})
    return respond("FCM token saved successfully.")
