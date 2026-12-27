"""
Logins for the businesses that use PageReply.

A login belongs to one project and is made by the owner, who sends the person a
one-time link to choose their own password. Only hashes of passwords, links and
session tokens are stored, so a copy of the database lets nobody sign in.
"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from database import db
from project_settings import parse_phone

LINK_DAYS = 7
SESSION_DAYS = 30
MIN_PASSWORD = 8

# Checked when the phone is unknown, so both cases take the same time.
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc)


def _aware(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def create_login(project_id, phone, name=""):
    """
    Makes a login, or a new link for an existing one, and returns the one-time
    token. The old password keeps working until the new link is used.
    """
    phone = parse_phone(phone)
    existing = db["portal_users"].find_one({"_id": phone})
    if existing and existing["projectId"] != project_id:
        raise ValueError("That phone number already has a login for another business")
    token = secrets.token_urlsafe(32)
    db["portal_users"].update_one({"_id": phone}, {
        "$set": {"projectId": project_id, "name": str(name)[:100],
                 "linkHash": _hash(token), "linkExpiresAt": _now() + timedelta(days=LINK_DAYS)},
        "$setOnInsert": {"createdAt": _now(), "passwordHash": None, "lastLoginAt": None},
    }, upsert=True)
    return token


def list_logins(project_id):
    return [{"phone": u["_id"], "name": u.get("name", ""), "active": bool(u.get("passwordHash")),
             "lastLoginAt": u.get("lastLoginAt")}
            for u in db["portal_users"].find({"projectId": project_id}).sort("createdAt", 1)]


def delete_login(project_id, phone):
    deleted = db["portal_users"].delete_one({"_id": phone, "projectId": project_id}).deleted_count
    if deleted:
        db["portal_sessions"].delete_many({"phone": phone})
    return deleted > 0


def _check_new_password(password, phone):
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= 128:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters")
    if password.isdigit() and password in phone:
        raise ValueError("Do not use your phone number as the password")


def use_link(token, password):
    """Sets the password from a one-time link and returns the phone, or None if the link is no good."""
    user = db["portal_users"].find_one({"linkHash": _hash(str(token))})
    if not user or _aware(user["linkExpiresAt"]) < _now():
        return None
    _check_new_password(password, user["_id"])
    # Matching on the link again means two requests cannot both use it.
    changed = db["portal_users"].update_one(
        {"_id": user["_id"], "linkHash": user["linkHash"]},
        {"$set": {"passwordHash": generate_password_hash(password)}, "$unset": {"linkHash": "", "linkExpiresAt": ""}},
    ).modified_count
    if not changed:
        return None
    db["portal_sessions"].delete_many({"phone": user["_id"]})
    return user["_id"]


def check_password(phone, password):
    try:
        phone = parse_phone(phone)
    except ValueError:
        phone = None
    user = db["portal_users"].find_one({"_id": phone}) if phone else None
    stored = (user or {}).get("passwordHash")
    matches = check_password_hash(stored or _DUMMY_HASH, str(password)[:128])
    return phone if stored and matches else None


def change_password(phone, old, new, keep_token):
    if not check_password(phone, old):
        return False
    _check_new_password(new, phone)
    db["portal_users"].update_one({"_id": phone}, {"$set": {"passwordHash": generate_password_hash(new)}})
    db["portal_sessions"].delete_many({"phone": phone, "_id": {"$ne": _hash(keep_token)}})
    return True


def start_session(phone):
    token = secrets.token_urlsafe(32)
    db["portal_sessions"].delete_many({"expiresAt": {"$lt": _now()}})
    db["portal_sessions"].insert_one(
        {"_id": _hash(token), "phone": phone, "expiresAt": _now() + timedelta(days=SESSION_DAYS)})
    db["portal_users"].update_one({"_id": phone}, {"$set": {"lastLoginAt": _now()}})
    return token


def end_session(token):
    db["portal_sessions"].delete_one({"_id": _hash(token)})


def session_user(token):
    session = db["portal_sessions"].find_one({"_id": _hash(token)}) if token else None
    if not session or _aware(session["expiresAt"]) < _now():
        return None
    return db["portal_users"].find_one({"_id": session["phone"]})
