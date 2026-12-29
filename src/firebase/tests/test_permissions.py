"""Who may do what: the checks that keep users out of each other's data."""

import pytest
import requests
from firebase_admin import auth, firestore, storage

from conftest import BASE_URL


def post(function: str, client, **body) -> requests.Response:
    return requests.post(f"{BASE_URL}/{function}", json=body, headers=client.headers)


NEW_USER = {"password": "password", "name": "A", "surname": "B"}


def test_admin_cannot_create_users(sign_in):
    """Level 1 used to be able to create superusers by uploading a CSV file."""
    admin = sign_in("admin", 1)
    assert post("new_user", admin, email="x@test.com", level=0, **NEW_USER).status_code == 403
    files = {"file": ("u.csv", "email,password,level,name,surname\nx@test.com,password,2,A,B\n")}
    url = f"{BASE_URL}/bulk_create_users"
    assert requests.post(url, files=files, headers=admin.headers).status_code == 403


def test_nobody_can_create_superusers(sign_in):
    root = sign_in("root", 2)
    for level in (2, 7, -1, True, "1"):
        answer = post("new_user", root, email="x@test.com", level=level, **NEW_USER)
        assert answer.status_code == 400, level
    assert post("new_user", root, email="x@test.com", level=0, **NEW_USER).status_code == 200


def test_same_email_twice_is_a_conflict(sign_in):
    root = sign_in("root", 2)
    assert post("new_user", root, email="x@test.com", level=0, **NEW_USER).status_code == 200
    assert post("new_user", root, email="x@test.com", level=0, **NEW_USER).status_code == 409


def test_superusers_are_protected(sign_in):
    root = sign_in("root", 2)
    sign_in("other_root", 2)
    assert post("disable_user", root, uid="other_root").status_code == 403
    assert post("delete_user", root, uid="other_root").status_code == 403
    changed = post("change_password", root, uid="other_root", new_password="taken-over")
    assert changed.status_code == 403
    assert post("delete_user", root, uid="root").status_code == 403


def test_disabled_user_loses_access_at_once(sign_in):
    """Their token stays valid for up to an hour, so the profile must be checked."""
    root, user = sign_in("root", 2), sign_in("user", 1)
    firestore.client().collection("steps").document("s").set({"name": "Step"})
    assert user.read_document("steps/s") == 200
    assert post("disable_user", root, uid="user").status_code == 200
    assert user.read_document("steps/s") == 403
    assert post("save_fcm_token", user, fcm_token="t").status_code == 403


def test_push_tokens_are_private(sign_in):
    user, other = sign_in("user", 0), sign_in("other", 2)
    assert post("save_fcm_token", user, fcm_token="secret").status_code == 200
    db = firestore.client()
    assert db.collection("fcm_tokens").document("user").get().to_dict() == {"token": "secret"}
    assert "fcm_token" not in db.collection("users").document("user").get().to_dict()
    assert other.read_document("fcm_tokens/user") == 403


def test_scans_are_visible_to_owner_and_admins(sign_in):
    owner, other, admin = sign_in("owner", 0), sign_in("other", 0), sign_in("admin", 1)
    db = firestore.client()
    db.collection("scans").document("scan-1").set({"user": "owner", "status": 2})
    db.collection("stats").document("scan-1").set({"user": "owner"})
    for path in ("scans/scan-1", "stats/scan-1"):
        assert [c.read_document(path) for c in (owner, other, admin)] == [200, 403, 200]
    assert owner.list_scans(owner="owner") == 200
    assert owner.list_scans() == 403
    assert admin.list_scans() == 200


def test_result_files_follow_the_scan(sign_in):
    owner, other, admin = sign_in("owner", 0), sign_in("other", 0), sign_in("admin", 1)
    firestore.client().collection("scans").document("scan-1").set({"user": "owner", "status": 2})
    for name in ("scan-1.ply", "scan-1.cad.ply", "scan-1.report.html"):
        storage.bucket().blob(f"comparisons/{name}").upload_from_string("x")
        path = f"comparisons/{name}"
        assert [c.read_file(path) for c in (owner, other, admin)] == [200, 403, 200], name
    assert owner.upload("comparisons/scan-1.ply", {"user": "owner"}) == 403


def test_scan_upload_rules(sign_in):
    owner, other = sign_in("owner", 0), sign_in("other", 0)
    assert other.upload("scans/scan-1.ply", {"user": "owner"}) == 403
    assert owner.upload("scans/malware.exe", {"user": "owner"}) == 403
    assert owner.upload("scans/scan-1.ply", {"user": "owner"}) == 200
    assert owner.upload("scans/scan-1.ply", {"user": "owner"}) == 403


@pytest.mark.parametrize(("status", "expected"), [(0, 403), (1, 403), (2, 204), (-1, 204)])
def test_scan_can_be_deleted_only_when_finished(sign_in, status, expected):
    owner, other = sign_in("owner", 0), sign_in("other", 0)
    blob = storage.bucket().blob("scans/scan-1.ply")
    blob.metadata = {"user": "owner"}
    blob.upload_from_string("x")
    firestore.client().collection("scans").document("scan-1").set(
        {"user": "owner", "status": status}
    )
    assert other.delete_file("scans/scan-1.ply") == 403
    assert owner.delete_file("scans/scan-1.ply") == expected


def test_only_admins_manage_cad_models(sign_in):
    user, admin = sign_in("user", 0), sign_in("admin", 1)
    assert user.upload("steps/part.step", {"user": "user"}) == 403
    assert admin.upload("steps/part.step", {"user": "admin", "step_name": "Part"}) == 200
    assert user.read_file("steps/part.step") == 200
    assert user.delete_file("steps/part.step") == 403
    assert admin.delete_file("steps/part.step") == 204


def test_deleting_a_user_leaves_nothing_behind(sign_in):
    root = sign_in("root", 2)
    sign_in("user", 1)
    db, bucket = firestore.client(), storage.bucket()
    db.collection("scans").document("scan-1").set({"user": "user", "status": 2})
    db.collection("stats").document("scan-1").set({"user": "user"})
    db.collection("steps").document("step-1").set({"user": "user", "name": "Part"})
    for path in ("scans/scan-1.ply", "comparisons/scan-1.report.html", "steps/step-1.step"):
        bucket.blob(path).upload_from_string("x")
    # Another scan whose id starts in the same way must survive.
    bucket.blob("comparisons/scan-10.ply").upload_from_string("x")

    answer = post("delete_user", root, uid="user")
    assert answer.status_code == 200, answer.text
    assert answer.json()["data"] == {"deleted_scans_count": 1, "deleted_steps_count": 1}
    for path in ("scans/scan-1", "stats/scan-1", "steps/step-1", "users/user"):
        assert not db.document(path).get().exists, path
    assert [blob.name for blob in bucket.list_blobs()] == ["comparisons/scan-10.ply"]
    with pytest.raises(auth.UserNotFoundError):
        auth.get_user("user")
