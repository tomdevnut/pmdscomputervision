from firebase_admin import firestore
from firebase_functions import firestore_fn

from _user_utils import notify

MESSAGES = {
    "pass": ("Part within tolerance", "{name} matches its CAD model."),
    "fail": ("Part out of tolerance", "{name}: {reason}"),
    "inconclusive": ("Scan not conclusive", "{name}: {reason}"),
}


@firestore_fn.on_document_created(document="stats/{scan_id}")
def new_stats(event: firestore_fn.Event[firestore_fn.DocumentSnapshot | None]) -> None:
    """Tell the person who scanned a part how it went."""
    stats = event.data.to_dict() if event.data else None
    if not stats or not stats.get("user"):
        print(f"Result {event.params['scan_id']} has no owner.")
        return
    db = firestore.client()
    scan_id = event.params["scan_id"]
    scan = db.collection("scans").document(scan_id).get().to_dict() or {}
    title, body = MESSAGES.get(stats.get("verdict"), ("Scan analysed", "{name} is ready."))
    text = body.format(
        name=scan.get("name", "Your scan"), reason=next(iter(stats.get("reasons") or []), "")
    )
    notify(db, stats["user"], title, text, {"scan_id": scan_id})
