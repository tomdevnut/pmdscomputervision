"""Inspections kept as plain folders, so they can be browsed, copied or deleted by hand."""

import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

Status = Literal["waiting", "queued", "running", "done", "error"]
_ID = re.compile(r"[0-9a-f]{12}")


@dataclass(frozen=True)
class Inspection:
    id: str
    title: str
    part_name: str
    # Hash of the STEP file: inspections of the same part form a series.
    part_id: str
    source: str
    settings: dict[str, Any]
    created: float
    status: Status = "queued"
    progress: int = 0
    stage: str = ""
    error: str | None = None
    verdict: str | None = None
    # Files under input/: one scan, or any number of photos and videos.
    inputs: list[str] = field(default_factory=list)


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()
        root.mkdir(parents=True, exist_ok=True)

    def folder(self, inspection_id: str) -> Path:
        # The id comes from a URL and becomes a path.
        if not _ID.fullmatch(inspection_id):
            raise KeyError(inspection_id)
        return self.root / inspection_id

    def create(self, **values: Any) -> Inspection:
        inspection = Inspection(id=uuid.uuid4().hex[:12], created=time.time(), **values)
        (self.folder(inspection.id) / "input").mkdir(parents=True)
        self._write(inspection)
        return inspection

    def get(self, inspection_id: str) -> Inspection:
        path = self.folder(inspection_id) / "inspection.json"
        if not path.is_file():
            raise KeyError(inspection_id)
        return Inspection(**json.loads(path.read_text(encoding="utf-8")))

    def update(self, inspection_id: str, **changes: Any) -> Inspection:
        with self._lock:
            inspection = replace(self.get(inspection_id), **changes)
            self._write(inspection)
        return inspection

    def all(self) -> list[Inspection]:
        """Newest first."""
        found = []
        for path in self.root.glob("*/inspection.json"):
            try:
                found.append(self.get(path.parent.name))
            except (KeyError, TypeError, json.JSONDecodeError):
                continue  # Not one of ours, or from an incompatible version.
        return sorted(found, key=lambda i: -i.created)

    def summary(self, inspection_id: str) -> dict[str, Any] | None:
        path = self.folder(inspection_id) / "summary.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def _write(self, inspection: Inspection) -> None:
        path = self.folder(inspection.id) / "inspection.json"
        # Replace in one step: a reader must never see half a file.
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(inspection), indent=2), encoding="utf-8")
        temporary.replace(path)
