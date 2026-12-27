"""
The owner's CRM: leads, and each client's contact, payments, notes and logins.

Payments are recorded by hand when the money arrives. Nothing here charges
anyone or switches a client off by itself.
"""
import calendar
import io
import uuid
from datetime import date, datetime, timezone

from flask import Blueprint, abort, jsonify, request

import portal_accounts as accounts
from auth import admin_key_required, owned_project
from dashboard import IST, iso
from database import db
from rate_limit import limiter

crm_bp = Blueprint("crm", __name__, url_prefix="/admin")

_LIMIT = "120 per minute"
# The same names as the "Status" column of the lead sheet.
STAGES = ("Not contacted", "Spoke once", "Interested", "Details sent", "Trial", "Won", "Not now")
LEAD_FIELDS = ("business", "businessType", "area", "phone", "priority", "plan", "helps", "message", "notes")
_MAX_LEADS = 2000

# Column names in a lead sheet, lower case, and where they go.
_COLUMNS = {
    "business": "business", "business name": "business", "business type": "businessType", "area": "area",
    "phone": "phone", "priority": "priority", "plan to offer": "plan", "how pagereply helps them": "helps",
    "message, after they agree": "message", "message": "message", "notes": "notes", "status": "stage",
    "next date": "nextDate", "agreed to whatsapp?": "agreed",
}


def _body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, description="Send the details as JSON")
    return data


def _day(value, name):
    """'2026-12-27' or None. Dates are kept as text: they are days, not moments."""
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        abort(400, description=f"{name} is not a date")


def next_month(day):
    """The same day next month, or that month's last day."""
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


# --------------------------------------------------------------------- leads

def _lead_changes(data):
    changes = {f: str(data[f] or "").strip()[:2000] for f in LEAD_FIELDS if f in data}
    if "business" in changes and not changes["business"]:
        abort(400, description="The business needs a name")
    if "stage" in data:
        if data["stage"] not in STAGES:
            abort(400, description="That stage is not known")
        changes["stage"] = data["stage"]
    if "nextDate" in data:
        changes["nextDate"] = _day(data["nextDate"], "Next date")
    if "agreed" in data:
        changes["agreed"] = bool(data["agreed"])
    return changes


def _new_lead(admin_id, changes):
    now = datetime.now(timezone.utc)
    return {**{f: "" for f in LEAD_FIELDS}, "stage": STAGES[0], "nextDate": None, "agreed": False, **changes,
            "_id": str(uuid.uuid4()), "adminId": admin_id, "createdAt": now, "updatedAt": now}


def _lead_view(lead):
    return {"leadId": lead["_id"], **{f: lead.get(f) for f in (*LEAD_FIELDS, "stage", "nextDate", "agreed")},
            "updatedAt": iso(lead["updatedAt"])}


@crm_bp.route("/leads", methods=["GET"])
@limiter.limit(_LIMIT)
@admin_key_required
def leads(admin_doc):
    rows = db["crm_leads"].find({"adminId": admin_doc["adminId"]}).sort([("createdAt", 1), ("row", 1)])
    return jsonify({"leads": [_lead_view(r) for r in rows], "stages": STAGES})


@crm_bp.route("/leads", methods=["POST"])
@limiter.limit(_LIMIT)
@admin_key_required
def add_lead(admin_doc):
    lead = _new_lead(admin_doc["adminId"], _lead_changes({"business": "", **_body()}))
    db["crm_leads"].insert_one(lead)
    return jsonify({"lead": _lead_view(lead)}), 201


@crm_bp.route("/leads/<lead_id>", methods=["PATCH", "DELETE"])
@limiter.limit(_LIMIT)
@admin_key_required
def change_lead(admin_doc, lead_id):
    mine = {"_id": lead_id, "adminId": admin_doc["adminId"]}
    if request.method == "DELETE":
        if not db["crm_leads"].delete_one(mine).deleted_count:
            abort(404, description="Lead not found")
        return jsonify({"status": "deleted"})
    changes = {**_lead_changes(_body()), "updatedAt": datetime.now(timezone.utc)}
    if not db["crm_leads"].update_one(mine, {"$set": changes}).matched_count:
        abort(404, description="Lead not found")
    return jsonify({"lead": _lead_view(db["crm_leads"].find_one(mine))})


@crm_bp.route("/leads/import", methods=["POST"])
@limiter.limit("20 per hour")
@admin_key_required
def import_leads(admin_doc):
    """Adds the rows of an Excel sheet. A business already in the list is left as it is."""
    from openpyxl import load_workbook
    if "file" not in request.files:
        abort(400, description="Choose an Excel file")
    try:
        sheet = load_workbook(io.BytesIO(request.files["file"].read()), read_only=True, data_only=True).worksheets[0]
        rows = sheet.iter_rows(values_only=True, max_row=_MAX_LEADS + 1)
        header = [_COLUMNS.get(str(c or "").strip().lower()) for c in next(rows, ())]
        rows = [{h: v for h, v in zip(header, row) if h} for row in rows]
    except Exception:
        abort(422, description="That file could not be read. Save it as .xlsx and try again.")
    if "business" not in header:
        abort(422, description="The first row needs a column called Business")

    known = {(l["business"].lower(), l["phone"]) for l in
             db["crm_leads"].find({"adminId": admin_doc["adminId"]}, {"business": 1, "phone": 1})}
    added, now = [], datetime.now(timezone.utc)
    for row in rows:
        if not str(row.get("business") or "").strip():
            continue
        stage = str(row.get("stage") or "").strip().lower()
        row["stage"] = next((s for s in STAGES if s.lower() == stage), STAGES[0])
        row["agreed"] = str(row.get("agreed") or "").strip().lower() == "yes"
        if not isinstance(row.get("nextDate"), (date, datetime)):
            row["nextDate"] = None
        lead = _new_lead(admin_doc["adminId"], _lead_changes(row))
        name = (lead["business"].lower(), lead["phone"])
        if name not in known:
            known.add(name)
            # Imported together, so their times are the same: keep the sheet's order.
            added.append({**lead, "createdAt": now, "row": len(added)})
    if added:
        db["crm_leads"].insert_many(added)
    return jsonify({"added": len(added)}), 201


# ------------------------------------------------------------ client account

@crm_bp.route("/project/<project_id>/account", methods=["GET", "PATCH"])
@limiter.limit(_LIMIT)
@admin_key_required
def account(admin_doc, project_id):
    project = owned_project(admin_doc, project_id)
    crm = project.get("crm") or {}
    if request.method == "PATCH":
        data = _body()
        for field in ("contactName", "contactPhone", "businessType", "area", "notes"):
            if field in data:
                crm[field] = str(data[field] or "").strip()[:4000]
        if "nextPaymentDue" in data:
            crm["nextPaymentDue"] = _day(data["nextPaymentDue"], "Next payment")
        db["adminprojects"].update_one({"projectId": project_id}, {"$set": {"crm": crm}})
    payments = db["crm_payments"].find({"projectId": project_id}).sort([("paidOn", -1), ("createdAt", -1)])
    return jsonify({
        "account": crm,
        "payments": [{"paymentId": p["_id"], **{k: p[k] for k in ("amount", "paidOn", "method")}} for p in payments],
        "logins": [{**l, "lastLoginAt": iso(l["lastLoginAt"])} for l in accounts.list_logins(project_id)],
    })


@crm_bp.route("/project/<project_id>/payments", methods=["POST"])
@limiter.limit(_LIMIT)
@admin_key_required
def add_payment(admin_doc, project_id):
    """
    Records a month's payment: ends the trial, moves the next due date on by a
    month, and sets the AI to use from now on.
    """
    from project_settings import parse_settings
    project, data = owned_project(admin_doc, project_id), _body()
    amount = data.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < amount <= 10_000_000:
        abort(400, description="The amount must be a whole number of rupees")
    paid_on = date.fromisoformat(_day(data.get("paidOn"), "Payment date") or datetime.now(IST).date().isoformat())
    try:
        settings = parse_settings({"trialDays": None, "aiMode": data.get("aiMode", project.get("aiMode", "standard"))})
    except ValueError as e:
        abort(400, description=str(e))

    # Paying early must not cost the client days, so count from the due date.
    due = (project.get("crm") or {}).get("nextPaymentDue")
    start = max(paid_on, date.fromisoformat(due)) if due else paid_on
    payment = {"_id": str(uuid.uuid4()), "projectId": project_id, "adminId": admin_doc["adminId"], "amount": amount,
               "paidOn": paid_on.isoformat(), "method": str(data.get("method") or "UPI")[:40],
               "previousDue": due, "createdAt": datetime.now(timezone.utc)}
    db["crm_payments"].insert_one(payment)
    db["adminprojects"].update_one({"projectId": project_id}, {"$set": {
        **settings, "crm.nextPaymentDue": next_month(start).isoformat()}})
    return jsonify({"paymentId": payment["_id"], "nextPaymentDue": next_month(start).isoformat()}), 201


@crm_bp.route("/project/<project_id>/payments/<payment_id>", methods=["DELETE"])
@limiter.limit(_LIMIT)
@admin_key_required
def remove_payment(admin_doc, project_id, payment_id):
    """For a payment entered by mistake. Puts the due date back to what it was."""
    owned_project(admin_doc, project_id)
    payment = db["crm_payments"].find_one_and_delete({"_id": payment_id, "projectId": project_id})
    if not payment:
        abort(404, description="Payment not found")
    db["adminprojects"].update_one(
        {"projectId": project_id}, {"$set": {"crm.nextPaymentDue": payment["previousDue"]}})
    return jsonify({"status": "deleted"})


@crm_bp.route("/project/<project_id>/logins", methods=["POST"])
@limiter.limit(_LIMIT)
@admin_key_required
def add_login(admin_doc, project_id):
    """Returns the one-time token. The dashboard turns it into a link to send."""
    owned_project(admin_doc, project_id)
    data = _body()
    try:
        token = accounts.create_login(project_id, data.get("phone", ""), data.get("name", ""))
    except ValueError as e:
        abort(400, description=str(e))
    return jsonify({"token": token, "days": accounts.LINK_DAYS}), 201


@crm_bp.route("/project/<project_id>/logins/<phone>", methods=["DELETE"])
@limiter.limit(_LIMIT)
@admin_key_required
def remove_login(admin_doc, project_id, phone):
    owned_project(admin_doc, project_id)
    if not accounts.delete_login(project_id, phone):
        abort(404, description="Login not found")
    return jsonify({"status": "deleted"})
