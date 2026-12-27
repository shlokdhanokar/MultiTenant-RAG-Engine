"""
The page a business signs in to, to look after its own assistant.

No route takes a project id. The project always comes from the signed-in
person's login, so there is no id to change to reach another business.
"""
from functools import wraps

from flask import Blueprint, abort, jsonify, request

import portal_accounts as accounts
from dashboard import iso, recent_chats, test_answer, ui_file
from database import db
from rate_limit import limiter

portal_bp = Blueprint("portal", __name__, url_prefix="/portal")

_COOKIE = "pagereply_session"
_LIMIT = "120 per minute"
_FILES = {"portal.js", "common.js", "style.css", "icon.png"}


@portal_bp.route("/", methods=["GET"])
@limiter.limit(_LIMIT)
def page():
    return ui_file("portal.html")


@portal_bp.route("/<name>", methods=["GET"])
@limiter.limit(_LIMIT)
def asset(name):
    if name not in _FILES:
        abort(404, description="Not found")
    return ui_file(name)


@portal_bp.before_request
def only_from_our_page():
    """Another website cannot add this header, so it cannot act as a signed-in person."""
    if request.method not in ("GET", "HEAD") and request.headers.get("X-Requested-With") != "pagereply":
        abort(403, description="Open the PageReply page to do this")


def signed_in(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = accounts.session_user(request.cookies.get(_COOKIE))
        project = user and db["adminprojects"].find_one({"projectId": user["projectId"]})
        if not project:
            abort(401, description="Please sign in")
        request.project_id = project["projectId"]
        return f(user, project, *args, **kwargs)
    return decorated


def _by_project():
    return f"portal:{request.project_id}"


def _by_phone():
    digits = "".join(c for c in str((request.get_json(silent=True) or {}).get("phone", "")) if c.isdigit())
    return f"portal-login:{digits[-10:]}"


def _with_session(phone):
    response = jsonify({"status": "signed in"})
    local = request.host.split(":")[0] in ("localhost", "127.0.0.1")
    response.set_cookie(_COOKIE, accounts.start_session(phone), max_age=accounts.SESSION_DAYS * 86400,
                        path="/portal", httponly=True, secure=not local, samesite="Strict")
    return response


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


# ----------------------------------------------------------------- signing in

@portal_bp.route("/api/login", methods=["POST"])
@limiter.limit("30 per 15 minutes")
@limiter.limit("10 per 15 minutes", key_func=_by_phone, deduct_when=lambda r: r.status_code == 401)
def login():
    phone = accounts.check_password(_body().get("phone", ""), _body().get("password", ""))
    if not phone:
        abort(401, description="That phone number and password do not match")
    return _with_session(phone)


@portal_bp.route("/api/setup", methods=["POST"])
@limiter.limit("20 per 15 minutes")
def setup():
    try:
        phone = accounts.use_link(_body().get("token", ""), _body().get("password"))
    except ValueError as e:
        abort(400, description=str(e))
    if not phone:
        abort(400, description="This link has expired or was already used. Ask PageReply for a new one.")
    return _with_session(phone)


@portal_bp.route("/api/logout", methods=["POST"])
@limiter.limit(_LIMIT)
def logout():
    accounts.end_session(request.cookies.get(_COOKIE, ""))
    response = jsonify({"status": "signed out"})
    response.delete_cookie(_COOKIE, path="/portal")
    return response


@portal_bp.route("/api/password", methods=["POST"])
@limiter.limit("10 per 15 minutes")
@signed_in
def password(user, project):
    try:
        changed = accounts.change_password(
            user["_id"], _body().get("old", ""), _body().get("new"), request.cookies[_COOKIE])
    except ValueError as e:
        abort(400, description=str(e))
    if not changed:
        abort(400, description="The current password is not right")
    return jsonify({"status": "changed"})


# --------------------------------------------------------------- the business

@portal_bp.route("/api/me", methods=["GET"])
@limiter.limit(_LIMIT)
@signed_in
def me(user, project):
    """Only what the business may see: no notes, prices, AI settings or tokens."""
    from documents import list_documents
    from plan_limits import replies_used
    alert = project.get("staffAlert") or {}
    return jsonify({"name": user.get("name", ""), "phone": user["_id"], "business": {
        "projectName": project["projectName"],
        "projectStatus": project.get("projectStatus", "active"),
        "trialEndsAt": iso(project.get("trialEndsAt")),
        "nextPaymentDue": (project.get("crm") or {}).get("nextPaymentDue"),
        "replyLimit": project.get("replyLimit"),
        "repliesThisMonth": replies_used(project["projectId"]),
        "whatsapp": bool(project.get("whatsapp")),
        "staffPhone": alert.get("phone"),
        "waitingQuestions": db["handoffs"].count_documents({"projectId": project["projectId"], "status": "open"}),
        "documentCount": len(list_documents(project["projectId"])),
    }})


@portal_bp.route("/api/staff", methods=["POST"])
@limiter.limit(_LIMIT)
@signed_in
def staff(user, project):
    """Changes who gets the alerts, keeping the template the owner set."""
    from project_settings import parse_settings
    phone = _body().get("phone")
    alert = {**(project.get("staffAlert") or {}), "phone": phone} if phone else None
    try:
        changes = parse_settings({"staffAlert": alert}, project["projectId"])
    except ValueError as e:
        abort(400, description=str(e))
    db["adminprojects"].update_one({"projectId": project["projectId"]}, {"$set": changes})
    return jsonify({"status": "saved"})


@portal_bp.route("/api/questions", methods=["GET"])
@limiter.limit(_LIMIT)
@signed_in
def questions(user, project):
    from handoffs import list_handoffs
    return jsonify({"handoffs": list_handoffs(project["projectId"])})


@portal_bp.route("/api/questions/<handoff_id>/close", methods=["POST"])
@limiter.limit(_LIMIT)
@signed_in
def close_question(user, project, handoff_id):
    from handoffs import close_handoff
    if not close_handoff(project["projectId"], handoff_id):
        abort(404, description="That question was not found")
    return jsonify({"status": "closed"})


@portal_bp.route("/api/chats", methods=["GET"])
@limiter.limit(_LIMIT)
@signed_in
def chats(user, project):
    return jsonify({"chats": recent_chats(project["projectId"])})


@portal_bp.route("/api/documents", methods=["GET"])
@limiter.limit(_LIMIT)
@signed_in
def documents(user, project):
    from documents import list_documents
    return jsonify({"documents": list_documents(project["projectId"])})


@portal_bp.route("/api/documents", methods=["POST"])
@signed_in
@limiter.limit("20 per day", key_func=_by_project)
def upload(user, project):
    from server import ingest_upload
    return ingest_upload(project["projectId"], project["adminId"])


@portal_bp.route("/api/documents/<document_id>", methods=["DELETE"])
@limiter.limit(_LIMIT)
@signed_in
def remove_document(user, project, document_id):
    from documents import delete_document
    if not delete_document(project["projectId"], document_id):
        abort(404, description="Document not found")
    return jsonify({"status": "deleted"})


@portal_bp.route("/api/ask", methods=["POST"])
@signed_in
# Test questions are not counted in the plan but do use the AI's daily allowance.
@limiter.limit("10 per day", key_func=_by_project)
def ask(user, project):
    return jsonify(test_answer(project, _body()))
