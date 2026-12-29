"""Fixtures for tests that run against the Firebase emulators.

cd src/firebase && firebase emulators:exec --project demo-cadmatch "pytest tests"
"""

import json
import os
import time
from collections.abc import Callable
from urllib.parse import quote

import firebase_admin
import pytest
import requests
from firebase_admin import auth, credentials, firestore, storage
from google.auth.credentials import AnonymousCredentials

# --- Emulator Configuration ---
os.environ["FIREBASE_AUTH_EMULATOR_HOST"] = "127.0.0.1:9099"
os.environ["FIRESTORE_EMULATOR_HOST"] = "127.0.0.1:8080"
os.environ["STORAGE_EMULATOR_HOST"] = "http://127.0.0.1:9199"
# A demo-* project can never reach the real Firebase.
PROJECT_ID = "demo-cadmatch"
BUCKET_NAME = "demo-cadmatch.firebasestorage.app"
BASE_URL = f"http://127.0.0.1:5001/{PROJECT_ID}/europe-west3"


class NoCredentials(credentials.Base):
    """The emulators need none, and the tests must not pick up someone's real ones."""

    def get_credential(self) -> AnonymousCredentials:
        return AnonymousCredentials()


@pytest.fixture(scope="session", autouse=True)
def firebase_emulator_setup():
    """
    Initializes the Firebase Admin SDK to connect to the local emulators.
    This fixture runs once per test session.
    """
    if not firebase_admin._apps:
        firebase_admin.initialize_app(
            NoCredentials(), {"projectId": PROJECT_ID, "storageBucket": BUCKET_NAME}
        )
    yield


@pytest.fixture(autouse=True)
def clear_emulator_data():
    """
    Clears all data from Auth, Firestore, and Storage emulators before each test.
    This ensures that tests run in a clean, predictable environment.
    """
    # Clear Firestore
    db = firestore.client()
    for collection in db.collections():
        for doc in collection.stream():
            doc.reference.delete()

    # Clear Auth
    users = auth.list_users().iterate_all()
    uids_to_delete = [user.uid for user in users]
    if uids_to_delete:
        auth.delete_users(uids_to_delete)

    # Clear Storage
    bucket = storage.bucket(BUCKET_NAME)
    blobs = list(bucket.list_blobs())
    for blob in blobs:
        blob.delete()


@pytest.fixture
def create_user_in_emulator():
    """
    A factory fixture to create users in the Auth and Firestore emulators.
    Returns a function that can be called within tests to set up user data.
    """

    def _create_user(uid, email, password, level, disabled=False, name="Test", surname="User"):
        # Create user in Firebase Authentication
        user_record = auth.create_user(uid=uid, email=email, password=password, disabled=disabled)
        # Create user profile in Firestore
        db = firestore.client()
        db.collection("users").document(uid).set(
            {
                "level": level,
                "enabled": not disabled,
                "name": name,
                "surname": surname,
                "email": email,
            }
        )
        return user_record

    return _create_user


@pytest.fixture
def get_firebase_id_token():
    """
    Logs in a user via the emulator's REST API and returns a valid ID token.
    This is necessary for testing functions that require authentication.
    """

    def _get_token(email, password):
        rest_api_url = "http://127.0.0.1:9099/identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=fake-api-key"
        payload = {"email": email, "password": password, "returnSecureToken": True}
        try:
            response = requests.post(rest_api_url, json=payload)
            response.raise_for_status()
            return response.json()["idToken"]
        except requests.exceptions.RequestException as e:
            raise e

    return _get_token


@pytest.fixture(scope="session")
def get_storage_bucket_name():
    return BUCKET_NAME


@pytest.fixture(scope="session")
def get_base_url():
    return BASE_URL


def wait_until(condition: Callable[[], object], seconds: float = 20) -> object:
    """Triggers run in the background: poll instead of guessing how long they take."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("The condition was not met in time")


class Client:
    """What an app can do with a user's token, under the security rules."""

    def __init__(self, token: str) -> None:
        self.headers = {"Authorization": f"Bearer {token}"}

    def read_document(self, path: str) -> int:
        url = f"http://127.0.0.1:8080/v1/projects/{PROJECT_ID}/databases/(default)/documents/{path}"
        return requests.get(url, headers=self.headers).status_code

    def list_scans(self, owner: str | None = None) -> int:
        query: dict = {"from": [{"collectionId": "scans"}]}
        if owner:
            query["where"] = {
                "fieldFilter": {
                    "field": {"fieldPath": "user"},
                    "op": "EQUAL",
                    "value": {"stringValue": owner},
                }
            }
        url = (
            f"http://127.0.0.1:8080/v1/projects/{PROJECT_ID}/databases/(default)/documents:runQuery"
        )
        body = {"structuredQuery": query}
        return requests.post(url, headers=self.headers, json=body).status_code

    def read_file(self, path: str) -> int:
        return requests.get(self._file_url(path), headers=self.headers).status_code

    def delete_file(self, path: str) -> int:
        return requests.delete(self._file_url(path), headers=self.headers).status_code

    def upload(self, path: str, metadata: dict[str, str], content: bytes = b"data") -> int:
        boundary = "cadmatchboundary"
        body = (
            f"--{boundary}\r\nContent-Type: application/json\r\n\r\n".encode()
            + json.dumps({"name": path, "metadata": metadata}).encode()
            + f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode()
            + content
            + f"\r\n--{boundary}--".encode()
        )
        url = f"http://127.0.0.1:9199/v0/b/{BUCKET_NAME}/o?name={quote(path, safe='')}"
        headers = {
            **self.headers,
            "Content-Type": f"multipart/related; boundary={boundary}",
            "X-Goog-Upload-Protocol": "multipart",
        }
        return requests.post(url, headers=headers, data=body).status_code

    @staticmethod
    def _file_url(path: str) -> str:
        return f"http://127.0.0.1:9199/v0/b/{BUCKET_NAME}/o/{quote(path, safe='')}"


@pytest.fixture
def sign_in(create_user_in_emulator, get_firebase_id_token):
    """Create a user and return a client signed in as them."""

    def _sign_in(uid: str, level: int) -> Client:
        email = f"{uid}@test.com"
        create_user_in_emulator(uid=uid, email=email, password="password", level=level)
        return Client(get_firebase_id_token(email, "password"))

    return _sign_in
