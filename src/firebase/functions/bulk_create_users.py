import csv
import io

from firebase_admin import firestore
from firebase_functions import https_fn

from _http import CORS, HttpError, handle, respond
from _user_utils import create_user
from config import SUPERUSER_LEVEL

COLUMNS = ("email", "password", "level", "name", "surname")


@https_fn.on_request(cors=CORS)
def bulk_create_users(request: https_fn.Request) -> https_fn.Response:
    """Create users from a CSV file with columns email, password, level, name, surname.

    A bad row does not stop the others: the answer lists what failed and why.
    """
    return handle(request, _create_all, SUPERUSER_LEVEL)


def _create_all(request: https_fn.Request, caller: str) -> https_fn.Response:
    if "file" not in request.files:
        raise HttpError(400, "CSV file not found in the request.")
    try:
        # utf-8-sig: Excel puts an invisible mark before the first column name.
        text = request.files["file"].read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise HttpError(400, "Bad Request: The CSV file must be saved as UTF-8.") from error

    db = firestore.client()
    created, failed = [], []
    for row in csv.DictReader(io.StringIO(text)):
        email = row.get("email") or "N/A"
        try:
            values = {column: _value(row, column) for column in COLUMNS}
            if not values["level"].isdigit():
                raise ValueError("Level must be an integer.")
            uid = create_user(db, **{**values, "level": int(values["level"])})
            created.append({"email": email, "uid": uid})
        except Exception as error:
            failed.append({"email": email, "error": str(error)})
    return respond(
        "User creation process completed.",
        {
            "success_count": len(created),
            "failure_count": len(failed),
            "created_users": created,
            "failed_users": failed,
        },
    )


def _value(row: dict[str, str | None], column: str) -> str:
    value = row.get(column)
    if value is None or not value.strip():
        raise ValueError(f"Missing value: '{column}'")
    return value.strip()
