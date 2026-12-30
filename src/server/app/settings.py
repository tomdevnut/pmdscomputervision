"""Worker configuration, read once from the environment."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    project_id: str
    bucket: str
    worker_name: str
    # A worker that stops renewing its lease is considered dead after this long.
    lease_seconds: int = 180
    # Changes arrive by push; polling only covers a lost connection.
    poll_seconds: int = 60
    # How often to look for uploads that never became a scan.
    recovery_seconds: int = 300
    # A file that crashes the process must not come back forever.
    max_attempts: int = 3
    heartbeat_file: Path = Path("/tmp/cadmatch-worker-alive")

    def __post_init__(self) -> None:
        if not self.project_id or not self.bucket:
            raise ValueError("GCP_PROJECT_ID and FIREBASE_STORAGE_BUCKET must be set")
        if self.lease_seconds < 30 or self.poll_seconds < 1 or self.max_attempts < 1:
            raise ValueError("lease, poll and attempts settings are too small")

    @classmethod
    def from_environment(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        project = env.get("GCP_PROJECT_ID", "")
        return cls(
            project_id=project,
            bucket=env.get("FIREBASE_STORAGE_BUCKET", "")
            or (f"{project}.firebasestorage.app" if project else ""),
            worker_name=env.get("WORKER_NAME", "") or os.uname().nodename,
        )
