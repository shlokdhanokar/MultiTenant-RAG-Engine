"""
The owner's private dashboard: every client in one place.

The page itself holds no data. It asks for the admin key, keeps it for the
browser tab only, and sends it with each request; the routes below check it
like every other admin route. Served under /admin/ so an existing nginx setup
passes it through unchanged.
"""
import os
from datetime import datetime, timezone

from flask import Blueprint, abort, jsonify, request, send_from_directory

from auth import admin_key_required, owned_project
from database import db
from rate_limit import limiter

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/admin")

_UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard_ui")
_LIMIT = "120 per minute"


def _page(name):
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
    return _page("index.html")


@dashboard_bp.route("/dashboard/<path:name>", methods=["GET"])
@limiter.limit(_LIMIT)
def asset(name):
    return _page(name)


def _iso(value):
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
            view[field] = _iso(view.get(field))
        view.update({
            "repliesThisMonth": replies_used(p["projectId"]),
            "waitingQuestions": waiting.get(p["projectId"], 0),
            "documentCount": documents.get(p["projectId"], 0),
        })
        clients.append(view)
    return jsonify({"clients": clients, "now": _iso(datetime.now(timezone.utc))})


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
    """The 50 most recent customer chats, newest first, without test chats."""
    owned_project(admin_doc, project_id)
    sessions = db["chathistories"].find(
        {"projectId": project_id, "isTest": {"$ne": True}, "messages.0": {"$exists": True}},
        {"customer": 1, "updatedAt": 1, "messages": {"$slice": -40}},
    ).sort("updatedAt", -1).limit(50)
    return jsonify({"chats": [{
        "customer": s.get("customer"),
        "updatedAt": _iso(s["updatedAt"]),
        "messages": [{"from": "customer" if m["sender"] == "user" else "assistant",
                      "text": m["content"], "at": _iso(m["createdAt"])} for m in s["messages"]],
    } for s in sessions]})


@dashboard_bp.route("/project/<project_id>/ask", methods=["POST"])
@limiter.limit("20 per minute")
@admin_key_required
def ask(admin_doc, project_id):
    """
    A test question. Works before the trial starts and after it ends, uses none
    of the client's replies, and alerts nobody.
    """
    from server import answer_message
    project = owned_project(admin_doc, project_id)
    data = request.json or {}
    question = str(data.get("question") or "").strip()
    chat_id = str(data.get("chatId") or "")
    if not question or not chat_id:
        abort(400, description="question and chatId are required")

    session_id = f"test:{project_id}:{chat_id[:64]}"
    try:
        result = answer_message(
            {"query": question, "session_id": session_id}, admin_doc, project_id, project)
    except Exception as e:
        abort(502, description=f"The AI service could not answer: {e}")
    finally:
        db["chathistories"].update_one({"sessionId": session_id}, {"$set": {"isTest": True}})
    return jsonify({"answer": result["text"], "answered": result["answered"]})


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
    """Admin routes explain errors as JSON; the rest of the app is unchanged."""
    if request.path.startswith("/admin/"):
        return jsonify({"error": error.description}), error.code
    return error
