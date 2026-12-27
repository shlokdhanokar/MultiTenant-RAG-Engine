"""
WhatsApp Cloud API: receives customer messages from Meta and sends the replies.

Meta expects a fast 200 and re-sends a webhook it thinks failed, so the webhook
only stores each message (keyed by Meta's message id, which makes a re-send a
no-op) and answers on a background thread. A message whose worker died before
replying is picked up again when the next webhook arrives.
"""
import hashlib
import hmac
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests
from flask import Blueprint, Response, abort, jsonify, request
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from database import db
from rate_limit import limiter

logger = logging.getLogger(__name__)

whatsapp_bp = Blueprint("whatsapp", __name__)

GRAPH_VERSION = os.getenv("WHATSAPP_GRAPH_VERSION", "v27.0")
MAX_TEXT = 4096
# A person does not send this many messages in an hour; another bot does, and
# two bots answering each other would burn through a client's plan.
MAX_MESSAGES_PER_SENDER_PER_HOUR = 30
STUCK_AFTER = timedelta(minutes=6)
RECOVER_WITHIN = timedelta(hours=1)
MAX_ATTEMPTS = 3

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="whatsapp")

_NOTICES = {
    "text_only": {
        "English": "Sorry, I can only read text messages for now. Please type your question.",
        "Hinglish": "Sorry, abhi main sirf text messages padh sakta hoon. Apna sawaal type karke bhejiye.",
        "Hindi": "माफ़ कीजिए, अभी मैं सिर्फ़ टेक्स्ट मैसेज पढ़ सकता हूँ। कृपया अपना सवाल लिखकर भेजिए।",
    },
    "team_will_reply": {
        "English": "Thanks for your message. Our team will get back to you soon.",
        "Hinglish": "Aapke message ke liye dhanyavaad. Hamari team jaldi aapse baat karegi.",
        "Telugu": "మీ సందేశానికి ధన్యవాదాలు. మా సిబ్బంది త్వరలో మీకు సమాధానం ఇస్తారు.",
        "Tenglish": "Mee message ki thanks andi. Maa staff meeku tvaralo reply istaru.",
        "Hindi": "आपके मैसेज के लिए धन्यवाद। हमारी टीम जल्द ही आपसे संपर्क करेगी।",
    },
}


def _notice(key, language="English"):
    return _NOTICES[key].get(language) or _NOTICES[key]["English"]


# ------------------------------------------------------------------ sending

def _access_token(project):
    encrypted = (project.get("whatsapp") or {}).get("accessTokenEncrypted")
    if encrypted:
        from phase4_integrations.crypto import decrypt_credential
        return decrypt_credential(encrypted)
    token = os.getenv("WHATSAPP_ACCESS_TOKEN")
    if not token:
        raise RuntimeError("No WhatsApp access token for this project")
    return token


def _recipient(sender):
    """
    Phone numbers go in `to`. People who hide their number behind a username
    arrive with a business-scoped id (like IN.123...), which goes in `recipient`.
    """
    return {"to": sender} if sender.isdigit() else {"recipient": sender}


def _send(project, sender, content):
    number_id = project["whatsapp"]["phoneNumberId"]
    resp = requests.post(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{number_id}/messages",
        headers={"Authorization": f"Bearer {_access_token(project)}"},
        json={"messaging_product": "whatsapp", "recipient_type": "individual",
              **_recipient(sender), **content},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"WhatsApp API {resp.status_code}: {resp.text[:300]}")
    return resp.json()["messages"][0]["id"]


def to_whatsapp_text(text):
    """WhatsApp bolds with single asterisks and has no headings."""
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    text = re.sub(r"^#{1,6}\s*(.+)$", r"*\1*", text, flags=re.MULTILINE)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def send_text(project, sender, text):
    return _send(project, sender, {"type": "text", "text": {"body": to_whatsapp_text(text)}})


def send_image(project, sender, url):
    return _send(project, sender, {"type": "image", "image": {"link": url}})


def send_staff_alert(project, handoff):
    """
    Free-form messages only reach staff who messaged the business number in the
    last 24 hours. An approved template with three body variables (customer,
    question, reason) works at any time, so it is used when configured.
    """
    from handoffs import REASONS
    alert = project["staffAlert"]
    customer = handoff.get("customer") or "unknown"
    name = handoff.get("customerName")
    who = f"{name} ({customer})" if name else customer
    question = (handoff.get("question") or "")[:500]
    reason = REASONS.get(handoff["reason"], handoff["reason"])

    if alert.get("templateName"):
        # Template variables may not contain line breaks or runs of spaces.
        values = [re.sub(r"\s+", " ", v).strip() or "-" for v in (who, question, reason)]
        return _send(project, alert["phone"], {"type": "template", "template": {
            "name": alert["templateName"],
            "language": {"code": alert.get("templateLanguage", "en")},
            "components": [{"type": "body", "parameters": [
                {"type": "text", "text": v} for v in values
            ]}],
        }})

    lines = ["*A customer needs a reply*", f"From: {who}", f"Question: {question}", f"Reason: {reason}"]
    if customer.isdigit():
        lines.append(f"Reply here: https://wa.me/{customer}")
    return send_text(project, alert["phone"], "\n".join(lines))


# ---------------------------------------------------------------- receiving

def _valid_signature(raw_body, header):
    secret = os.getenv("WHATSAPP_APP_SECRET")
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), header.encode())


@whatsapp_bp.route("/webhooks/whatsapp", methods=["GET"])
@limiter.exempt
def verify_webhook():
    expected = os.getenv("WHATSAPP_VERIFY_TOKEN")
    given = request.args.get("hub.verify_token", "")
    if (request.args.get("hub.mode") == "subscribe" and expected
            and hmac.compare_digest(expected.encode(), given.encode())):
        return Response(request.args.get("hub.challenge", ""), mimetype="text/plain")
    abort(403)


@whatsapp_bp.route("/webhooks/whatsapp", methods=["POST"])
@limiter.exempt  # every customer of every client arrives from Meta's addresses
def receive_webhook():
    if not _valid_signature(request.get_data(), request.headers.get("X-Hub-Signature-256")):
        abort(403)

    body = request.get_json(silent=True) or {}
    for entry in body.get("entry") or []:
        for change in entry.get("changes") or []:
            if change.get("field") == "messages":
                _accept(change.get("value") or {})
    _recover_stuck()
    return jsonify({"status": "ok"})


def _message_text(message):
    kind = message.get("type")
    if kind == "text":
        return (message.get("text") or {}).get("body", "").strip()
    if kind == "button":
        return (message.get("button") or {}).get("text", "").strip()
    if kind == "interactive":
        reply = message.get("interactive") or {}
        chosen = reply.get("button_reply") or reply.get("list_reply") or {}
        return chosen.get("title", "").strip()
    return ""


def _accept(value):
    """Stores each new message and queues it. Raising here makes Meta retry."""
    from handoffs import record_alert_failure
    for status in value.get("statuses") or []:
        if status.get("status") == "failed":
            errors = status.get("errors") or [{}]
            logger.error(f"  [WHATSAPP] Delivery failed: {errors[0]}")
            record_alert_failure(status.get("id"), str(errors[0].get("title") or errors[0]))

    number_id = (value.get("metadata") or {}).get("phone_number_id")
    contacts = value.get("contacts") or []
    for message in value.get("messages") or []:
        # Reactions and system notices need no answer.
        if message.get("type") in ("reaction", "system"):
            continue
        sender = message.get("from") or message.get("from_user_id")
        if not sender or not message.get("id"):
            continue
        name = next((c.get("profile", {}).get("name") for c in contacts
                     if sender in (c.get("wa_id"), c.get("user_id"))), None)
        now = datetime.now(timezone.utc)
        try:
            db["whatsapp_events"].insert_one({
                "_id": message["id"], "phoneNumberId": number_id, "sender": sender,
                "senderName": name, "text": _message_text(message),
                "status": "queued", "attempts": 0, "createdAt": now, "updatedAt": now,
            })
        except DuplicateKeyError:
            continue
        _pool.submit(process_event, message["id"])


def _recover_stuck():
    now = datetime.now(timezone.utc)
    for event in db["whatsapp_events"].find({
        "status": {"$in": ["queued", "processing"]},
        "updatedAt": {"$lt": now - STUCK_AFTER},
        "createdAt": {"$gt": now - RECOVER_WITHIN},
        "attempts": {"$lt": MAX_ATTEMPTS},
    }, {"_id": 1}).limit(20):
        _pool.submit(process_event, event["_id"], recovering=True)


def _claim(event_id, recovering):
    """Atomic, so two workers never answer the same message."""
    now = datetime.now(timezone.utc)
    query = {"_id": event_id, "status": "queued"}
    if recovering:
        query = {"_id": event_id, "status": {"$in": ["queued", "processing"]},
                 "updatedAt": {"$lt": now - STUCK_AFTER}}
    return db["whatsapp_events"].find_one_and_update(
        query, {"$set": {"status": "processing", "updatedAt": now}, "$inc": {"attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )


def process_event(event_id, recovering=False):
    event = _claim(event_id, recovering)
    if not event:
        return
    try:
        status = _answer(event)
    except Exception:
        logger.exception(f"  [WHATSAPP] Could not process {event_id}")
        status = "failed"
    # The text is kept only until it is handled; the chat history has its own copy.
    db["whatsapp_events"].update_one(
        {"_id": event_id},
        {"$set": {"status": status, "updatedAt": datetime.now(timezone.utc)}, "$unset": {"text": ""}},
    )


def _notified_today(project_id, sender):
    """True if this customer already had the 'team will reply' notice today."""
    now = datetime.now(timezone.utc)
    key = {"projectId": project_id, "sender": sender}
    previous = db["whatsapp_notices"].find_one(key)
    if previous and now - previous["sentAt"].replace(tzinfo=timezone.utc) < timedelta(hours=24):
        return True
    db["whatsapp_notices"].update_one(key, {"$set": {"sentAt": now}}, upsert=True)
    return False


def _answer(event):
    from handoffs import create_handoff
    from phase2_retrieval.language import detect_message_language
    from plan_limits import PlanBlocked
    from server import core_chat_logic, generate_image_url

    project = db["adminprojects"].find_one({"whatsapp.phoneNumberId": event["phoneNumberId"]})
    if not project:
        logger.error(f"  [WHATSAPP] No project uses number id {event['phoneNumberId']}")
        return "ignored"
    if project.get("projectStatus", "active") != "active":
        return "ignored"

    sender, text = event["sender"], event["text"]
    recent = db["whatsapp_events"].count_documents({
        "phoneNumberId": event["phoneNumberId"], "sender": sender,
        "createdAt": {"$gt": datetime.now(timezone.utc) - timedelta(hours=1)},
    })
    if recent > MAX_MESSAGES_PER_SENDER_PER_HOUR:
        logger.warning("  [WHATSAPP] Sender is over the hourly message cap")
        return "ignored"

    if not text:
        send_text(project, sender, _notice("text_only"))
        return "done"

    language = detect_message_language(text)
    contact = {"customer": sender, "customer_name": event.get("senderName")}
    try:
        result = core_chat_logic(
            {"query": text, "phone": sender}, {"adminId": project["adminId"]}, project["projectId"]
        )
    except PlanBlocked as blocked:
        if not _notified_today(project["projectId"], sender):
            create_handoff(project, text, blocked.reason, **contact)
            send_text(project, sender, _notice("team_will_reply", language))
        return "blocked"
    except Exception:
        logger.exception("  [WHATSAPP] Answering failed")
        create_handoff(project, text, "error", **contact)
        send_text(project, sender, _notice("team_will_reply", language))
        return "failed"

    if not result["answered"]:
        create_handoff(project, text, "error" if result["failed"] else "unanswered", **contact)
    if result["failed"]:
        send_text(project, sender, _notice("team_will_reply", language))
        return "failed"
    send_text(project, sender, result["text"])

    base_url = os.getenv("APP_BASE_URL", "").rstrip("/")
    if base_url.startswith("https://"):
        for image_id in result["image_ids"][:2]:
            try:
                send_image(project, sender, generate_image_url(base_url, image_id))
            except Exception as e:
                logger.error(f"  [WHATSAPP] Image not sent: {e}")
    return "done"
