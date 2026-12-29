"""Exit code 0 while the worker loop is alive. Used by the Docker health check."""

import sys
import time

from app.settings import Settings


def main() -> int:
    settings = Settings.from_environment()
    try:
        age = time.time() - settings.heartbeat_file.stat().st_mtime
    except FileNotFoundError:
        return 1
    return 0 if age < 2 * max(settings.poll_seconds, settings.lease_seconds) else 1


if __name__ == "__main__":
    sys.exit(main())
