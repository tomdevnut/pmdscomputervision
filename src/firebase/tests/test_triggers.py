"""Functions that react to files and documents."""

import time

from firebase_admin import firestore, storage

from conftest import wait_until


def upload(path: str, **metadata: str) -> None:
    blob = storage.bucket().blob(path)
    blob.metadata = metadata
    blob.upload_from_string(b"content")


def document(path: str) -> dict | None:
    return firestore.client().document(path).get().to_dict()


def test_uploaded_step_is_registered():
    upload("steps/s1.step", user="u", step_name="Bracket", description="", tolerance_mm="0.5")
    step = wait_until(lambda: document("steps/s1"))
    assert step == {"name": "Bracket", "user": "u", "description": "", "tolerance_mm": 0.5}


def test_step_uploaded_by_the_old_web_app_is_registered():
    upload("steps/s2.step", user="u", name="Old bracket", description="d", tolerance_mm="lots")
    step = wait_until(lambda: document("steps/s2"))
    assert step == {"name": "Old bracket", "user": "u", "description": "d"}


def test_uploaded_scan_is_queued_with_its_tolerance():
    firestore.client().document("steps/s1").set({"name": "Bracket", "tolerance_mm": 0.5})
    upload("scans/a1.ply", user="u", step="s1", scan_name="Part 7", source="lidar", units="m")
    scan = wait_until(lambda: document("scans/a1"))
    scan.pop("timestamp")
    assert scan == {
        "user": "u",
        "step": "s1",
        "name": "Part 7",
        "progress": 0,
        "status": 0,
        "tolerance_mm": 0.5,
        "source": "lidar",
        "units": "m",
    }


def test_scan_without_its_step_fails_with_an_explanation():
    upload("scans/a2.ply", user="u", step="gone", scan_name="Part 8")
    scan = wait_until(lambda: document("scans/a2"))
    assert scan["status"] == -1
    assert "CAD model" in scan["error"]


def test_a_repeated_event_does_not_restart_a_finished_scan():
    db = firestore.client()
    db.document("scans/a3").set({"user": "u", "status": 2})
    db.document("steps/s1").set({"name": "Bracket"})
    upload("scans/a3.ply", user="u", step="s1", scan_name="Part 9")
    # A second scan proves that the trigger has had the time to run.
    upload("scans/a4.ply", user="u", step="s1", scan_name="Part 10")
    wait_until(lambda: document("scans/a4"))
    time.sleep(1)
    assert document("scans/a3") == {"user": "u", "status": 2}


def test_deleting_a_scan_cleans_up_its_results():
    db, bucket = firestore.client(), storage.bucket()
    db.document("scans/b1").set({"user": "u", "status": 2})
    db.document("stats/b1").set({"user": "u"})
    for path in ("scans/b1.ply", "comparisons/b1.ply", "comparisons/b1.cad.ply"):
        bucket.blob(path).upload_from_string("x")
    bucket.blob("scans/b1.ply").delete()
    wait_until(lambda: document("scans/b1") is None and document("stats/b1") is None)
    wait_until(lambda: not list(bucket.list_blobs(prefix="comparisons/")))


def test_deleting_a_step_keeps_its_scans():
    db, bucket = firestore.client(), storage.bucket()
    db.document("steps/c1").set({"name": "Bracket"})
    db.document("scans/c2").set({"user": "u", "status": 2, "step": "c1"})
    bucket.blob("steps/c1.step").upload_from_string("x")
    bucket.blob("steps/c1.step").delete()
    wait_until(lambda: document("steps/c1") is None)
    wait_until(lambda: document("scans/c2")["step"] is None)
