"""Operations on users shared by several functions."""

from typing import Any

from firebase_admin import auth, messaging

from _http import HttpError
from config import ASSIGNABLE_LEVELS, SUPERUSER_LEVEL


def create_user(db: Any, email: str, password: str, level: Any, name: str, surname: str) -> str:
    """Create the login and the profile. Raises ValueError when a value is not valid."""
    # bool is an int in Python, and JSON `true` would become level 1.
    if isinstance(level, bool) or level not in ASSIGNABLE_LEVELS:
        raise ValueError("The authorization level must be 0 or 1.")
    if not all(isinstance(v, str) and v.strip() for v in (email, password, name, surname)):
        raise ValueError("Email, password, name and surname are required.")
    user = auth.create_user(email=email.strip(), password=password, email_verified=True)
    try:
        db.collection("users").document(user.uid).set(
            {
                "name": name.strip(),
                "surname": surname.strip(),
                "email": email.strip(),
                "level": level,
                "enabled": True,
            }
        )
    except Exception:
        # A login without a profile could sign in but do nothing.
        auth.delete_user(user.uid)
        raise
    return user.uid


def managed_user_level(db: Any, uid: str) -> int:
    """Level of a user that an administrator may act on; superusers are protected."""
    profile = db.collection("users").document(uid).get().to_dict()
    if profile is None:
        raise HttpError(404, "Not Found: User not found.")
    level = profile.get("level", 0)
    if level >= SUPERUSER_LEVEL:
        raise HttpError(403, "Forbidden: Superusers cannot be modified.")
    return level


def notify(db: Any, uid: str, title: str, body: str, data: dict[str, str] | None = None) -> None:
    """Send a push notification, if the user has a device. Never raises."""
    reference = db.collection("fcm_tokens").document(uid)
    token = (reference.get().to_dict() or {}).get("token")
    if not token:
        print(f"User {uid} has no device to notify.")
        return
    try:
        messaging.send(
            messaging.Message(
                notification=messaging.Notification(title=title, body=body),
                data=data or {},
                token=token,
            )
        )
    except messaging.UnregisteredError:
        reference.delete()
    except Exception as error:
        print(f"Notification to {uid} not sent: {error}")


def delete_scan_data(db: Any, bucket: Any, scan_id: str) -> None:
    """Remove everything derived from a scan, but not the uploaded file itself."""
    # The dot keeps out scans whose id merely starts with this one.
    for blob in bucket.list_blobs(prefix=f"comparisons/{scan_id}."):
        blob.delete()
    db.collection("stats").document(scan_id).delete()
    db.collection("scans").document(scan_id).delete()
