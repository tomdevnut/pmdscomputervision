"""Constants shared by every function."""

import os

# Set in functions/.env.<project id>; names starting with FIREBASE_ are reserved there.
BUCKET_NAME: str = os.getenv("STORAGE_BUCKET", "pmds-project.firebasestorage.app")

# User levels: 0 scans parts, 1 also manages CAD models, 2 also manages users and data.
SUPERUSER_LEVEL: int = 2
# Superusers are only created by hand in the Firebase console.
ASSIGNABLE_LEVELS: tuple[int, ...] = (0, 1)

# scans/{id}.status, shared with the backend worker and the apps.
STATUS_RECEIVED: int = 0
STATUS_FAILED: int = -1
