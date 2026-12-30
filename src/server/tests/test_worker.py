"""The real worker against the Firebase emulators, from upload to notification document.

Skipped unless the emulators are running: `make test-firebase` starts them.
"""

import os
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

if "FIRESTORE_EMULATOR_HOST" not in os.environ:
    pytest.skip("needs the Firebase emulators", allow_module_level=True)

import firebase_admin
from firebase_admin import credentials, firestore, storage
from google.auth.credentials import AnonymousCredentials

from app import worker
from app.repository import DONE, FAILED, PROCESSING, RECEIVED, Repository
from app.settings import Settings

PROJECT = "demo-cadmatch"


class NoCredentials(credentials.Base):
    def get_credential(self):
        return AnonymousCredentials()


@pytest.fixture(scope="module")
def settings(tmp_path_factory) -> Settings:
    bucket = f"{PROJECT}.firebasestorage.app"
    firebase_admin.initialize_app(NoCredentials(), {"projectId": PROJECT, "storageBucket": bucket})
    heartbeat = tmp_path_factory.mktemp("worker") / "alive"
    return Settings(PROJECT, bucket, "test-worker", poll_seconds=2, heartbeat_file=heartbeat)


@pytest.fixture
def db(settings):
    client = firestore.client()
    for name in ("scans", "stats"):
        for document in client.collection(name).list_documents():
            document.delete()
    return client


def add_scan(db, scan_id: str, step: bytes, scan: bytes, **fields) -> None:
    bucket = storage.bucket()
    bucket.blob(f"steps/{scan_id}-step.step").upload_from_string(step)
    # The upload trigger may be running too; without metadata it ignores the file.
    bucket.blob(f"scans/{scan_id}.ply").upload_from_string(scan)
    db.document(f"scans/{scan_id}").set(
        {
            "user": "u1", "step": f"{scan_id}-step", "name": "Part 7", "status": RECEIVED,
            "progress": 0, "timestamp": datetime.now(UTC), **fields,
        }
    )  # fmt: skip


def wait_for(db, scan_id: str, status: int, seconds: float = 60) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        scan = db.document(f"scans/{scan_id}").get().to_dict()
        if scan["status"] == status:
            return scan
        time.sleep(0.2)
    raise AssertionError(f"scan stuck at {scan}")


def test_worker_processes_the_queue(db, settings, step_file, make_scan):
    """Two scans in a row, the first one broken: the old queue stopped after one."""
    scan = make_scan("missing_hole").read_bytes()
    step = step_file.read_bytes()
    add_scan(db, "broken", b"not a STEP file", scan)
    add_scan(db, "real", step, scan, tolerance_mm=0.8, source="photogrammetry", units="m")

    stop, wake = threading.Event(), threading.Event()
    thread = threading.Thread(
        target=worker.run, args=(Repository(settings), settings, stop, wake), daemon=True
    )
    thread.start()
    try:
        failed = wait_for(db, "broken", FAILED)
        done = wait_for(db, "real", DONE)
        # Pushed by Firestore while the worker is idle, not found by polling.
        add_scan(db, "late", b"not a STEP file", scan)
        wait_for(db, "late", FAILED)
    finally:
        stop.set()
        wake.set()
        thread.join(timeout=30)
    assert "STEP" in failed["error"]
    assert (done["verdict"], done["progress"], done["attempts"]) == ("fail", 100, 1)

    stats = db.document("stats/real").get().to_dict()
    assert stats["user"] == "u1" and stats["tolerance"] == 0.8
    assert any(f["status"] == "missing" for f in stats["features"])
    names = {blob.name for blob in storage.bucket().list_blobs(prefix="comparisons/real")}
    assert names == {
        "comparisons/real.ply", "comparisons/real.cad.ply", "comparisons/real.report.html",
    }  # fmt: skip
    assert settings.heartbeat_file.exists()


def test_a_scan_is_claimed_once(db, settings):
    add_scan(db, "only", b"", b"")
    first, second = Repository(settings), Repository(settings)
    assert first.claim_next().scan_id == "only"
    assert second.claim_next() is None


def test_the_scan_of_a_dead_worker_is_taken_over(db, settings):
    past = datetime.now(UTC) - timedelta(minutes=5)
    add_scan(db, "orphan", b"", b"", status=PROCESSING, lease_until=past, attempts=1)
    job = Repository(settings).claim_next()
    assert job is not None and job.scan_id == "orphan"
    assert db.document("scans/orphan").get().to_dict()["attempts"] == 2


def test_a_scan_that_keeps_crashing_is_given_up(db, settings):
    past = datetime.now(UTC) - timedelta(minutes=5)
    add_scan(db, "poison", b"", b"", status=PROCESSING, lease_until=past, attempts=3)
    assert Repository(settings).claim_next() is None
    scan = db.document("scans/poison").get().to_dict()
    assert scan["status"] == FAILED and "several times" in scan["error"]


ANY_AGE = (timedelta(0), timedelta(days=1))


def upload(name: str, **metadata: str) -> None:
    blob = storage.bucket().blob(name)
    blob.metadata = metadata
    blob.upload_from_string(b"ply")


def wait_until_registered(db, scan_id: str) -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if scan := db.document(f"scans/{scan_id}").get().to_dict():
            return scan
        time.sleep(0.2)
    raise AssertionError("the upload trigger did not run")


def test_an_upload_lost_by_the_trigger_is_recovered(db, settings):
    """The recovered document must be the one the Cloud Function would have written."""
    db.document("steps/lost-step").set({"name": "Bracket", "tolerance_mm": 0.8})
    repository = Repository(settings)
    fields = {"user": "u1", "source": "photogrammetry", "units": "m"}
    for scan_id, step in (("lost", "lost-step"), ("lost-orphan", "no-such-step")):
        upload(f"scans/{scan_id}.ply", step=step, scan_name="Part 7", **fields)
        registered = wait_until_registered(db, scan_id)
        assert repository.recover_uploads(ANY_AGE) == []

        db.document(f"scans/{scan_id}").delete()
        assert repository.recover_uploads(ANY_AGE) == [scan_id]
        assert db.document(f"scans/{scan_id}").get().to_dict() == registered


def test_recovery_leaves_other_uploads_alone(db, settings):
    upload("scans/nobody.ply")
    upload("scans/recent.ply", user="u1")
    wait_until_registered(db, "recent")
    db.document("scans/recent").delete()
    # Too young: its trigger may still be running.
    assert Repository(settings).recover_uploads() == []
    assert not db.document("scans/nobody").get().exists
