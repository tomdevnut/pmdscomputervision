"""What every HTTP function needs: who is calling, and one JSON shape for answers."""

import json
from collections.abc import Callable
from typing import Any

from firebase_admin import auth, firestore
from firebase_functions import https_fn, options

# The callers are web and mobile apps with a bearer token and no cookies, so any
# origin is safe: another site cannot obtain the token.
CORS = options.CorsOptions(cors_origins="*", cors_methods=["get", "post"])

Handler = Callable[[https_fn.Request, str], https_fn.Response]


class HttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def respond(message: str, data: dict[str, Any] | None = None) -> https_fn.Response:
    body: dict[str, Any] = {"status": "success", "message": message}
    if data is not None:
        body["data"] = data
    return _json(body, 200)


def handle(
    request: https_fn.Request,
    handler: Handler,
    min_level: int = 0,
    denied: str = "Forbidden: Insufficient privileges.",
) -> https_fn.Response:
    """Authenticate the caller, run ``handler(request, caller_uid)``, translate errors."""
    if request.method == "OPTIONS":
        return https_fn.Response(status=204)
    try:
        caller = _caller(request, min_level, denied)
        return handler(request, caller)
    except HttpError as error:
        return _json({"status": "error", "message": error.message}, error.status)
    except Exception as error:
        # Details go to the log only: they can reveal how the project is built.
        print(f"Unexpected error: {error!r}")
        return _json({"status": "error", "message": "Internal Server Error"}, 500)


def json_field(request: https_fn.Request, name: str) -> Any:
    """A required field of the JSON body."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise HttpError(400, "Bad Request: Missing or invalid JSON request body.")
    value = body.get(name)
    if value is None or value == "":
        raise HttpError(400, f"Bad Request: The '{name}' field is required.")
    return value


def _caller(request: https_fn.Request, min_level: int, denied: str) -> str:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        raise HttpError(401, "Unauthorized")
    try:
        uid = auth.verify_id_token(header.removeprefix("Bearer "))["uid"]
    except Exception as error:
        print(f"Rejected token: {error}")
        raise HttpError(401, "Unauthorized: Invalid or expired token.") from error
    profile = firestore.client().collection("users").document(uid).get().to_dict()
    # A disabled user keeps a valid token for up to an hour.
    if not profile or not profile.get("enabled", False) or profile.get("level", -1) < min_level:
        raise HttpError(403, denied)
    return uid


def _json(body: dict[str, Any], status: int) -> https_fn.Response:
    return https_fn.Response(json.dumps(body), status=status, mimetype="application/json")
