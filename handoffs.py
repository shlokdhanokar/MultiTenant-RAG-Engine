"""
Questions the assistant could not answer, passed to the business's staff.

Every handoff is stored first, so a question is never lost when the WhatsApp
alert itself cannot be delivered.
"""
import logging
from datetime import datetime, timezone

from bson import ObjectId

from database import db

logger = logging.getLogger(__name__)

REASONS = {
    "unanswered": "Not in the documents",
    "error": "The assistant had a technical problem",
    "trial_ended": "The trial has ended",
    "limit_reached": "The monthly reply limit is used up",
}


def create_handoff(project, question, reason, customer=None, customer_name=None):
    doc = {
        "projectId": project["projectId"],
        "customer": customer,
        "customerName": customer_name,
        "question": question,
        "reason": reason,
        "status": "open",
        "alertStatus": "not_configured",
        "createdAt": datetime.now(timezone.utc),
    }
    db["handoffs"].insert_one(doc)

    if (project.get("staffAlert") or {}).get("phone"):
        from whatsapp import send_staff_alert
        update = {}
        try:
            update = {"alertStatus": "sent", "alertMessageId": send_staff_alert(project, doc)}
        except Exception as e:
            logger.error(f"  [HANDOFF] Staff alert failed: {e}")
            update = {"alertStatus": "failed", "alertError": str(e)[:300]}
        db["handoffs"].update_one({"_id": doc["_id"]}, {"$set": update})
    return doc["_id"]


def record_alert_failure(message_id, error):
    """Meta accepts a message first and reports a failed delivery later."""
    db["handoffs"].update_one(
        {"alertMessageId": message_id},
        {"$set": {"alertStatus": "failed", "alertError": error[:300]}},
    )


def list_handoffs(project_id, status="open", limit=100):
    rows = db["handoffs"].find(
        {"projectId": project_id, "status": status}
    ).sort("createdAt", -1).limit(limit)
    result = []
    for r in rows:
        r["handoffId"] = str(r.pop("_id"))
        # Stored as UTC; without the offset a browser would read it as local time.
        r["createdAt"] = r["createdAt"].replace(tzinfo=timezone.utc).isoformat()
        result.append(r)
    return result


def close_handoff(project_id, handoff_id):
    if not ObjectId.is_valid(handoff_id):
        return False
    return db["handoffs"].update_one(
        {"_id": ObjectId(handoff_id), "projectId": project_id},
        {"$set": {"status": "closed"}},
    ).matched_count > 0
