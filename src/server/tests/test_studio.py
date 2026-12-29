"""The local web app, from upload to verdict."""

import io
import json
from pathlib import Path

import pytest

from cadmatch.studio.server import create_app
from cadmatch.studio.store import Store
from cadmatch.studio.trend import part_trend


@pytest.fixture
def studio(tmp_path):
    app = create_app(tmp_path / "data", port=8321, lan=True)
    return app.test_client(), app.extensions["cadmatch"]


def upload(client, step: Path, scan: Path, **form):
    files = {
        "step": (io.BytesIO(step.read_bytes()), step.name),
        "files": (scan.open("rb"), scan.name),
    }
    return client.post("/api/inspections", data={**files, **form})


def test_upload_to_verdict(studio, step_file, make_scan):
    client, internals = studio
    answer = upload(client, step_file, make_scan("burr"), title="S/N 42", source="photogrammetry")
    assert answer.status_code == 201, answer.text
    internals["runner"].wait_until_idle()

    inspection = client.get(f"/api/inspections/{answer.json['id']}").json
    assert (inspection["status"], inspection["verdict"]) == ("done", "fail"), inspection["error"]
    assert inspection["title"] == "S/N 42"
    assert set(inspection["files"]) == {
        "cad_heatmap.ply", "report.html", "scan_heatmap.ply", "summary.json",
    }  # fmt: skip
    base = f"/api/inspections/{inspection['id']}"
    assert client.get(f"{base}/files/report.html").status_code == 200
    assert client.get(f"{base}/files/inspection.json").status_code == 404
    assert client.get(f"{base}/files/..%2F..%2Fsecret").status_code == 404
    assert client.delete(base).status_code == 204
    assert client.get("/api/inspections").json == []


def test_an_unreadable_file_is_explained(studio, step_file, tmp_path):
    client, internals = studio
    broken = tmp_path / "broken.step"
    broken.write_text("this is not a STEP file")
    scan = tmp_path / "scan.xyz"
    scan.write_text("0 0 0\n")
    answer = upload(client, broken, scan)
    internals["runner"].wait_until_idle()
    inspection = client.get(f"/api/inspections/{answer.json['id']}").json
    assert inspection["status"] == "error"
    assert "STEP" in inspection["error"]


@pytest.mark.parametrize(
    ("name", "form", "message"),
    [
        ("scan.docx", {}, "Choose either one scan file"),
        ("scan.xyz", {"tolerance_mm": "-1"}, "tolerance_mm must be positive"),
        ("scan.xyz", {"tolerance_mm": "tight"}, "not valid"),
    ],
)
def test_bad_requests_are_refused(studio, step_file, tmp_path, name, form, message):
    client, internals = studio
    scan = tmp_path / name
    scan.write_text("0 0 0\n")
    answer = upload(client, step_file, scan, **form)
    assert answer.status_code == 400
    assert message in answer.json["error"]
    assert internals["store"].all() == []


def test_only_this_computer_and_invited_phones_get_in(studio):
    client, internals = studio
    phone = {"REMOTE_ADDR": "192.168.1.50"}
    assert client.get("/api/inspections").status_code == 200
    assert client.get("/api/inspections", environ_base=phone).status_code == 403
    assert client.get("/api/inspections?key=wrong", environ_base=phone).status_code == 403
    invited = f"/api/inspections?key={internals['key']}"
    assert client.get(invited, environ_base=phone).status_code == 200
    # The key is then remembered in a cookie.
    assert client.get("/api/inspections", environ_base=phone).status_code == 200


def test_other_websites_are_kept_out(studio):
    client, _ = studio
    foreign = {"Origin": "https://evil.example"}
    assert client.post("/api/demo/good", headers=foreign).status_code == 403
    rebound = {"Host": "evil.example:8321"}
    assert client.get("/api/inspections", headers=rebound).status_code == 403


def test_trend_finds_the_drifting_dimension(tmp_path):
    store = Store(tmp_path)
    for index in range(6):
        inspection = store.create(
            title=f"Part {index}", part_name="Bracket", part_id="p", source="unknown",
            settings={}, status="done", verdict="pass",
        )  # fmt: skip
        measurements = [
            {"label": "Diameter", "nominal": 12.0, "deviation": 0.01 * (-1) ** index},
            {"label": "Position", "nominal": 0.0, "deviation": 0.15 * index},
        ]
        summary = {
            "settings": {"tolerance_mm": 1.0},
            "features": [
                {
                    "name": "Hole 1",
                    "measurements": [{**m, "unit": "mm", "uncertainty": 0.1} for m in measurements],
                }
            ],
        }
        (store.folder(inspection.id) / "summary.json").write_text(json.dumps(summary))
    trend = part_trend(store, "p")
    assert trend["inspected"] == 6
    worst, best = trend["dimensions"]
    assert worst["name"] == "Hole 1 – position" and not worst["capable"]
    assert [round(s["deviation"], 2) for s in worst["samples"]] == [0, 0.15, 0.3, 0.45, 0.6, 0.75]
    assert best["capable"] and best["cpk"] == 10


def test_one_failure_does_not_stop_the_queue(studio, step_file, make_scan, monkeypatch):
    client, internals = studio
    runner, store = internals["runner"], internals["store"]
    real, calls = store.update, []

    def full_disk_once(inspection_id, **changes):
        calls.append(changes)
        if changes.get("status") == "running" and len(calls) < 4:
            raise OSError("No space left on device")
        return real(inspection_id, **changes)

    monkeypatch.setattr(store, "update", full_disk_once)
    upload(client, step_file, make_scan("good"))
    runner.wait_until_idle()
    second = upload(client, step_file, make_scan("good"), source="photogrammetry").json["id"]
    runner.wait_until_idle()
    assert store.get(second).status == "done"
