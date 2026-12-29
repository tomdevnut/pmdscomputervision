from firebase_admin import auth, firestore
from firebase_functions import https_fn

from _http import CORS, HttpError, handle, json_field, respond
from _user_utils import create_user
from config import SUPERUSER_LEVEL


@https_fn.on_request(cors=CORS)
def new_user(request: https_fn.Request) -> https_fn.Response:
    """Create a user. JSON body: email, password, level (0 or 1), name, surname."""
    return handle(request, _create, SUPERUSER_LEVEL)


def _create(request: https_fn.Request, caller: str) -> https_fn.Response:
    fields = {
        name: json_field(request, name)
        for name in ("email", "password", "level", "name", "surname")
    }
    try:
        uid = create_user(firestore.client(), **fields)
    except auth.EmailAlreadyExistsError as error:
        raise HttpError(409, "Conflict: Email already registered.") from error
    except ValueError as error:
        raise HttpError(400, f"Bad Request: {error}") from error
    return respond(f"User {fields['email']} created successfully!", {"uid": uid})
