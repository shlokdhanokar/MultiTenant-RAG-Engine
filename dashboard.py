"""
The owner's private dashboard: every client in one place.

The page itself holds no data. It asks for the admin key, keeps it for the
browser tab only, and sends it with each request; the routes below check it
like every other admin route. Served under /admin/ so an existing nginx setup
passes it through unchanged.
"""
import logging
import os
from datetime import datetime, timedelta, timezone

from flask import Blueprint, abort, jsonify, request, send_from_directory

from auth import admin_key_required, owned_project
from database import db
from rate_limit import limiter

logger = logging.getLogger(__name__)

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/admin")

_UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard_ui")
_LIMIT = "120 per minute"
IST = timezone(timedelta(hours=5, minutes=30))


def ui_file(name):
    response = send_from_directory(_UI, name)
    # Customers' messages are shown here, so only this page's own files may run.
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-cache"
    return response


@dashboard_bp.route("/dashboard", methods=["GET"])
@limiter.limit(_LIMIT)
def page():
    return ui_file("index.html")


@dashboard_bp.route("/dashboard/<path:name>", methods=["GET"])
@limiter.limit(_LIMIT)
def asset(name):
    return ui_file(name)


def iso(value):
    """MongoDB returns UTC times without saying so; browsers need to be told."""
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _counts(collection, project_ids, field="projectId", **match):
    rows = db[collection].aggregate([
        {"$match": {field: {"$in": project_ids}, **match}},
        {"$group": {"_id": f"${field}", "n": {"$sum": 1}}},
    ])
    return {r["_id"]: r["n"] for r in rows}


def recent_chats(project_id):
    """The 50 most recent customer chats, newest first, without test chats."""
    sessions = db["chathistories"].find(
        {"projectId": project_id, "isTest": {"$ne": True}, "messages.0": {"$exists": True}},
        {"customer": 1, "updatedAt": 1, "messages": {"$slice": -40}},
    ).sort("updatedAt", -1).limit(50)
    return [{
        "customer": s.get("customer"),
        "updatedAt": iso(s["updatedAt"]),
        "messages": [{"from": "customer" if m["sender"] == "user" else "assistant",
                      "text": m["content"], "at": iso(m["createdAt"])} for m in s["messages"]],
    } for s in sessions]


def test_answer(project, data):
    """
    Answers a test question. Works before the trial starts and after it ends,
    uses none of the client's replies, and alerts nobody.
    """
    from server import answer_message
    question = str(data.get("question") or "").strip()[:1000]
    chat_id = str(data.get("chatId") or "")
    if not question or not chat_id:
        abort(400, description="question and chatId are required")

    project_id = project["projectId"]
    session_id = f"test:{project_id}:{chat_id[:64]}"
    try:
        result = answer_message(
            {"query": question, "session_id": session_id}, {"adminId": project["adminId"]}, project_id, project)
    except Exception:
        logger.exception("  [DASHBOARD] Test question failed")
        abort(502, description="The AI service could not answer. Its free limit for today may be used up.")
    finally:
        db["chathistories"].update_one({"sessionId": session_id}, {"$set": {"isTest": True}})
    return {"answer": result["text"], "answered": result["answered"]}


@dashboard_bp.route("/overview", methods=["GET"])
@limiter.limit(_LIMIT)
@admin_key_required
def overview(admin_doc):
    """All of this admin's clients with what needs attention."""
    from plan_limits import replies_used
    from project_settings import public_view

    projects = list(db["adminprojects"].find({"adminId": admin_doc["adminId"]}).sort("createdAt", -1))
    ids = [p["projectId"] for p in projects]
    waiting = _counts("handoffs", ids, status="open")
    logins = _counts("portal_users", ids)
    documents = {}
    for row in db["chunks"].aggregate([
        {"$match": {"knowledge_base_id": {"$in": ids}}},
        {"$group": {"_id": {"p": "$knowledge_base_id", "f": "$source_file_id"}}},
        {"$group": {"_id": "$_id.p", "n": {"$sum": 1}}},
    ]):
        documents[row["_id"]] = row["n"]

    clients = []
    for p in projects:
        view = public_view(p)
        for field in ("trialEndsAt", "createdAt", "updatedAt"):
            view[field] = iso(view.get(field))
        view.update({
            "repliesThisMonth": replies_used(p["projectId"]),
            "waitingQuestions": waiting.get(p["projectId"], 0),
            "documentCount": documents.get(p["projectId"], 0),
            "loginCount": logins.get(p["projectId"], 0),
        })
        clients.append(view)
    month = datetime.now(IST).strftime("%Y-%m")
    paid = db["crm_payments"].find({"adminId": admin_doc["adminId"], "paidOn": {"$regex": f"^{month}"}})
    return jsonify({"clients": clients, "receivedThisMonth": sum(p["amount"] for p in paid)})


@dashboard_bp.route("/project/<project_id>/documents", methods=["GET", "POST"])
@limiter.limit(_LIMIT)
@admin_key_required
def documents(admin_doc, project_id):
    owned_project(admin_doc, project_id)
    if request.method == "POST":
        from server import ingest_upload
        return ingest_upload(project_id, admin_doc["adminId"])
    from documents import list_documents
    return jsonify({"documents": list_documents(project_id)})


@dashboard_bp.route("/project/<project_id>/documents/<document_id>", methods=["DELETE"])
@limiter.limit(_LIMIT)
@admin_key_required
def remove_document(admin_doc, project_id, document_id):
    from documents import delete_document
    owned_project(admin_doc, project_id)
    if not delete_document(project_id, document_id):
        abort(404, description="Document not found")
    return jsonify({"status": "deleted"})


@dashboard_bp.route("/project/<project_id>/chats", methods=["GET"])
@limiter.limit(_LIMIT)
@admin_key_required
def chats(admin_doc, project_id):
    owned_project(admin_doc, project_id)
    return jsonify({"chats": recent_chats(project_id)})


@dashboard_bp.route("/project/<project_id>/ask", methods=["POST"])
@limiter.limit("20 per minute")
@admin_key_required
def ask(admin_doc, project_id):
    return jsonify(test_answer(owned_project(admin_doc, project_id), request.get_json(silent=True) or {}))


@dashboard_bp.app_errorhandler(400)
@dashboard_bp.app_errorhandler(401)
@dashboard_bp.app_errorhandler(403)
@dashboard_bp.app_errorhandler(404)
@dashboard_bp.app_errorhandler(413)
@dashboard_bp.app_errorhandler(415)
@dashboard_bp.app_errorhandler(422)
@dashboard_bp.app_errorhandler(429)
@dashboard_bp.app_errorhandler(502)
def readable_error(error):
    """Admin and portal routes explain errors as JSON; the rest of the app is unchanged."""
    if request.path.startswith(("/admin/", "/portal/")):
        return jsonify({"error": error.description}), error.code
    return error
