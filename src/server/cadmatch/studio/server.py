"""Local web app: drop a STEP file and a scan, get a verdict in the browser."""

import hashlib
import ipaddress
import secrets
import shutil
import socket
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import cadquery as cq
import cv2
from flask import Flask, Response, abort, jsonify, request, send_from_directory
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from cadmatch import demo, simulate
from cadmatch.config import InspectionConfig
from cadmatch.photos import mat
from cadmatch.photos.reconstruct import PHOTO_SUFFIXES, VIDEO_SUFFIXES, unavailable_reason
from cadmatch.scan_io import SCAN_SUFFIXES
from cadmatch.studio.jobs import STEP_NAME, JobRunner
from cadmatch.studio.store import Inspection, Store
from cadmatch.studio.trend import part_trend

STATIC = Path(__file__).parent / "static"
KEY_COOKIE = "cadmatch_key"
DOWNLOADS = {
    "scan_heatmap.ply", "cad_heatmap.ply", "summary.json", "report.html", "model.ply", "splat.ply",
}  # fmt: skip


def create_app(root: Path, port: int, lan: bool = False) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
    store = Store(root)
    runner = JobRunner(store)
    # Other devices on the network must know this key; this computer does not.
    key = secrets.token_urlsafe(9)
    app.extensions["cadmatch"] = {"store": store, "runner": runner, "key": key}

    @app.before_request
    def guard() -> None:
        origin = request.headers.get("Origin")
        # A web page open in the same browser must not be able to send us files.
        if origin and urlsplit(origin).netloc != request.host:
            abort(403, "Cross-site requests are not allowed.")
        if ipaddress.ip_address(request.remote_addr or "0.0.0.0").is_loopback:
            # A foreign name that resolves here is a DNS rebinding attack.
            if urlsplit(f"//{request.host}").hostname not in ("localhost", "127.0.0.1", "::1"):
                abort(403, "Open this page as localhost.")
            return
        offered = request.args.get("key") or request.cookies.get(KEY_COOKIE) or ""
        if not lan or not secrets.compare_digest(offered.encode(), key.encode()):
            abort(403, "Scan the QR code shown on the computer again.")

    @app.after_request
    def remember_key(response: Response) -> Response:
        if request.args.get("key") == key:
            response.set_cookie(KEY_COOKIE, key, httponly=True, samesite="Strict")
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.errorhandler(HTTPException)
    def explain(error: HTTPException) -> tuple[Response, int]:
        return jsonify(error=error.description), error.code or 500

    @app.get("/")
    def home() -> Response:
        return send_from_directory(STATIC, "index.html")

    @app.get("/api/info")
    def info() -> Response:
        return jsonify(
            lan=lan,
            photos_unavailable=unavailable_reason(),
            scan_types=sorted(SCAN_SUFFIXES),
            photo_types=sorted(PHOTO_SUFFIXES | VIDEO_SUFFIXES),
            demos=[
                {"key": p.key, "title": p.title, "description": p.description}
                for p in demo.DEMO_PARTS
            ],
        )

    @app.get("/api/inspections")
    def list_inspections() -> Response:
        return jsonify([asdict(inspection) for inspection in store.all()])

    @app.post("/api/inspections")
    def create_inspection() -> tuple[Response, int]:
        step = request.files.get("step")
        if step is None or Path(step.filename or "").suffix.lower() not in (".step", ".stp"):
            abort(400, "Choose the CAD model as a .step or .stp file.")
        settings = _read_settings()
        uploads = [file for file in request.files.getlist("files") if file.filename]
        from_phone = request.form.get("from_phone") == "true"
        if from_phone and not lan:
            abort(400, "Start the studio with --lan to use a phone.")
        if not uploads and not from_phone:
            abort(400, "Choose a scan, or photos and videos of the part.")
        names = [] if from_phone else _check_uploads(uploads)
        content = step.read()
        inspection = store.create(
            title=request.form.get("title", "").strip() or Path(step.filename or "").stem,
            part_name=Path(step.filename or "").stem,
            part_id=hashlib.sha256(content).hexdigest()[:16],
            source=settings["source"],
            settings=settings,
            status="waiting" if from_phone else "queued",
            stage="Waiting for the phone" if from_phone else "Uploading",
            inputs=names,
        )
        folder = store.folder(inspection.id) / "input"
        (folder / STEP_NAME).write_bytes(content)
        if not from_phone:
            _save(uploads, names, folder)
            runner.submit(inspection.id)
        return jsonify(asdict(store.get(inspection.id))), 201

    @app.post("/api/demo/<key>")
    def create_demo(key: str) -> tuple[Response, int]:
        try:
            part = demo.demo_part(key)
        except KeyError:
            abort(404, "There is no such demo part.")
        return jsonify(asdict(_start_demo(store, runner, part, seed=0))), 201

    @app.get("/api/inspections/<inspection_id>")
    def read_inspection(inspection_id: str) -> Response:
        inspection = _find(store, inspection_id)
        folder = store.folder(inspection_id)
        return jsonify(
            **asdict(inspection),
            summary=store.summary(inspection_id) if inspection.status == "done" else None,
            files=sorted(name for name in DOWNLOADS if (folder / name).is_file()),
        )

    @app.delete("/api/inspections/<inspection_id>")
    def delete_inspection(inspection_id: str) -> tuple[str, int]:
        if _find(store, inspection_id).status == "running":
            abort(409, "Wait for the inspection to finish before deleting it.")
        shutil.rmtree(store.folder(inspection_id))
        return "", 204

    @app.get("/api/inspections/<inspection_id>/files/<name>")
    def read_file(inspection_id: str, name: str) -> Response:
        _find(store, inspection_id)
        if name not in DOWNLOADS:
            abort(404, "There is no such file.")
        return send_from_directory(store.folder(inspection_id).resolve(), name)

    @app.get("/api/parts/<part_id>/trend")
    def read_trend(part_id: str) -> Response:
        return jsonify(part_trend(store, part_id))

    @app.get("/api/inspections/<inspection_id>/qr.svg")
    def phone_qr(inspection_id: str) -> Response:
        _find(store, inspection_id)
        url = f"http://{_lan_address()}:{port}/phone/{inspection_id}?key={key}"
        return Response(_qr_svg(url), mimetype="image/svg+xml")

    @app.get("/phone/<inspection_id>")
    def phone_page(inspection_id: str) -> Response:
        _find(store, inspection_id)
        return send_from_directory(STATIC, "phone.html")

    @app.post("/api/inspections/<inspection_id>/photos")
    def add_photos(inspection_id: str) -> tuple[Response, int]:
        inspection = _find(store, inspection_id)
        if inspection.status != "waiting":
            abort(409, "This inspection already has its pictures.")
        uploads = [file for file in request.files.getlist("files") if file.filename]
        if uploads:
            names = _check_uploads(uploads, photos_only=True, already=len(inspection.inputs))
            _save(uploads, names, store.folder(inspection_id) / "input")
            inspection = store.update(inspection_id, inputs=[*inspection.inputs, *names])
        # Phones send pictures a few at a time, then say when they are done.
        if request.form.get("finished") == "true":
            if not inspection.inputs:
                abort(400, "Take a video or some photos first.")
            runner.submit(inspection_id)
        return jsonify(received=len(inspection.inputs)), 200

    @app.get("/mat.pdf")
    def scale_mat() -> Response:
        size = request.args.get("size", "a4")
        if size not in mat.MATS:
            abort(404, "The mat exists in a4 and a3.")
        return Response(mat.mat_pdf(mat.MATS[size]), mimetype="application/pdf")

    return app


def _find(store: Store, inspection_id: str) -> Inspection:
    try:
        return store.get(inspection_id)
    except KeyError:
        abort(404, "This inspection does not exist any more.")


def _read_settings() -> dict[str, Any]:
    form = request.form
    try:
        settings: dict[str, Any] = {
            "tolerance_mm": float(form.get("tolerance_mm") or 1.0),
            "source": form.get("source") or "unknown",
            "scan_units": form.get("scan_units") or "auto",
        }
        if form.get("sensor_accuracy_mm"):
            settings["sensor_accuracy_mm"] = float(form["sensor_accuracy_mm"])
        InspectionConfig.from_mapping(settings)
    except ValueError as error:
        abort(400, f"One of the settings is not valid: {error}.")
    return settings


def _check_uploads(
    uploads: list[FileStorage], photos_only: bool = False, already: int = 0
) -> list[str]:
    """Return safe, unique names, or explain what is wrong with the files."""
    suffixes = [Path(file.filename or "").suffix.lower() for file in uploads]
    photos = all(suffix in PHOTO_SUFFIXES | VIDEO_SUFFIXES for suffix in suffixes)
    if photos:
        reason = unavailable_reason()
        if reason:
            abort(400, reason)
    elif photos_only or len(uploads) != 1 or suffixes[0] not in SCAN_SUFFIXES:
        abort(400, "Choose either one scan file, or only photos and videos.")
    return [
        f"{already + index:04d}_{secure_filename(Path(file.filename or '').stem)[:40]}{suffix}"
        for index, (file, suffix) in enumerate(zip(uploads, suffixes, strict=True))
    ]


def _save(uploads: list[FileStorage], names: list[str], folder: Path) -> None:
    for file, name in zip(uploads, names, strict=True):
        file.save(folder / name)


def _start_demo(store: Store, runner: JobRunner, part: demo.DemoPart, seed: int) -> Inspection:
    settings = {"tolerance_mm": 1.0, "source": "photogrammetry", "scan_units": "auto"}
    inspection = store.create(
        title=part.title, part_name="Demo bracket", part_id="demo-bracket",
        source="photogrammetry", settings=settings, stage="Scanning a virtual part",
        inputs=["scan.ply"],
    )  # fmt: skip
    folder = store.folder(inspection.id) / "input"
    cq.exporters.export(cq.Workplane(obj=demo.bracket()), str(folder / STEP_NAME))
    frames = simulate.simulate_frames(part.build(), simulate.PHONE_PHOTOS, seed=seed)
    points, normals = simulate.frames_to_cloud(frames)
    simulate.write_scan_ply(str(folder / "scan.ply"), points, normals)
    runner.submit(inspection.id)
    return store.get(inspection.id)


def _lan_address() -> str:
    """Address of this computer as seen from the local network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # Connecting a UDP socket sends nothing: it only picks the interface.
            probe.connect(("192.0.2.1", 9))
            return str(probe.getsockname()[0])
        except OSError:
            return "127.0.0.1"


def _qr_svg(text: str) -> str:
    modules = cv2.QRCodeEncoder.create().encode(text)  # 0 = dark
    size = modules.shape[0]
    path = "".join(f"M{x} {y}h1v1h-1z" for y, x in zip(*(modules == 0).nonzero(), strict=True))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-2 -2 {size + 4} {size + 4}" '
        f'shape-rendering="crispEdges"><path fill="#fff" d="M-2-2h{size + 4}v{size + 4}h-{size + 4}'
        f'z"/><path d="{path}"/></svg>'
    )
