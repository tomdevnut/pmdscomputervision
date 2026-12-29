"""Entry point: every function that Firebase deploys."""

import os

from firebase_admin import credentials, initialize_app
from firebase_functions.options import set_global_options
from google.auth.credentials import AnonymousCredentials


class EmulatorCredentials(credentials.Base):
    """Lets the emulators run on a computer that is not signed in to Google Cloud."""

    def get_credential(self) -> AnonymousCredentials:
        return AnonymousCredentials()


set_global_options(max_instances=10, region="europe-west3")
initialize_app(EmulatorCredentials() if os.getenv("FUNCTIONS_EMULATOR") == "true" else None)

# The functions read the global options above when they are imported.
from bulk_create_users import bulk_create_users  # noqa: E402
from change_password import change_password  # noqa: E402
from clean_scans import clean_scans  # noqa: E402
from delete_scan import delete_scan  # noqa: E402
from delete_step import delete_step  # noqa: E402
from delete_user import delete_user  # noqa: E402
from disable_user import disable_user  # noqa: E402
from enable_user import enable_user  # noqa: E402
from new_stats import new_stats  # noqa: E402
from new_user import new_user  # noqa: E402
from process_user_scan import process_user_scan  # noqa: E402
from save_fcm_token import save_fcm_token  # noqa: E402
from upload_step import upload_step  # noqa: E402

__all__ = [
    "bulk_create_users",
    "change_password",
    "clean_scans",
    "delete_scan",
    "delete_step",
    "delete_user",
    "disable_user",
    "enable_user",
    "new_stats",
    "new_user",
    "process_user_scan",
    "save_fcm_token",
    "upload_step",
]
