"""
Per-project plan enforcement: active/inactive, trial end, and monthly replies.

A project with none of these fields set is unlimited, so projects created
before this module existed behave as they did.
"""
from datetime import datetime, timedelta, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from database import db

# Plans are sold by the Indian calendar month.
_IST = timezone(timedelta(hours=5, minutes=30))


class PlanBlocked(Exception):
    """The project may not reply. `reason`: inactive | trial_ended | limit_reached."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _counter_id(project_id, now):
    return f"{project_id}:{now.astimezone(_IST):%Y-%m}"


def reserve_reply(project, now=None):
    """
    Counts one reply against the plan and returns a token for release_reply().
    Counting before generating keeps simultaneous messages from slipping past
    the limit together.
    """
    now = now or datetime.now(timezone.utc)

    if project.get("projectStatus", "active") != "active":
        raise PlanBlocked("inactive")

    ends_at = project.get("trialEndsAt")
    if ends_at:
        if ends_at.tzinfo is None:
            ends_at = ends_at.replace(tzinfo=timezone.utc)
        if now >= ends_at:
            raise PlanBlocked("trial_ended")

    counter_id = _counter_id(project["projectId"], now)
    limit = project.get("replyLimit")
    query = {"_id": counter_id}
    if limit is not None:
        if limit <= 0:
            raise PlanBlocked("limit_reached")
        query["count"] = {"$lt": limit}

    update = {"$inc": {"count": 1}, "$setOnInsert": {"projectId": project["projectId"]}}
    for attempt in range(2):
        try:
            db["reply_counters"].find_one_and_update(
                query, update, upsert=True, return_document=ReturnDocument.AFTER
            )
            return counter_id
        except DuplicateKeyError:
            # Either the counter is at its limit (the filter missed, so the
            # upsert collided) or two first messages raced. Only the race
            # succeeds on a second try.
            if attempt == 1:
                raise PlanBlocked("limit_reached")


def release_reply(counter_id):
    """Gives back a reservation when no answer was produced."""
    db["reply_counters"].update_one({"_id": counter_id}, {"$inc": {"count": -1}})


def replies_used(project_id, now=None):
    now = now or datetime.now(timezone.utc)
    doc = db["reply_counters"].find_one({"_id": _counter_id(project_id, now)})
    return doc["count"] if doc else 0
