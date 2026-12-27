import hashlib
import hmac
import itertools
import json
from datetime import datetime, timedelta, timezone

import pytest

import whatsapp
from database import db

_ids = itertools.count(1)
CUSTOMER, STAFF = "919811111111", "919822222222"


def deliver(api, number_id, message=None, statuses=None, contacts=None, signature=None):
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": number_id}}
    if message:
        value["messages"] = [message]
        value["contacts"] = contacts or [{"profile": {"name": "Rakesh"}, "wa_id": message.get("from")}]
    if statuses:
        value["statuses"] = statuses
    raw = json.dumps({"object": "whatsapp_business_account",
                      "entry": [{"id": "1", "changes": [{"field": "messages", "value": value}]}]}).encode()
    signature = signature or "sha256=" + hmac.new(b"app-secret", raw, hashlib.sha256).hexdigest()
    return api.post("/webhooks/whatsapp", data=raw, content_type="application/json",
                    headers={"X-Hub-Signature-256": signature})


def text_message(body, sender=CUSTOMER):
    return {"from": sender, "id": f"wamid.in{next(_ids)}", "timestamp": "1", "type": "text", "text": {"body": body}}


@pytest.fixture
def shop(business, llm):
    number_id = f"5550{next(_ids)}"
    b = business(whatsapp={"phoneNumberId": number_id}, staffAlert={"phone": "+91 98222 22222"})
    b.number_id = number_id
    b.upload("info.docx", "The shop opens at ten every morning")
    b.wait_until_searchable("shop opens at ten")
    llm.reply = "We open at **ten**."
    return b


def test_meta_can_verify_the_webhook(api):
    ok = {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"}
    r = api.get("/webhooks/whatsapp", query_string=ok)
    assert (r.status_code, r.get_data(as_text=True)) == (200, "42")
    assert api.get("/webhooks/whatsapp", query_string={**ok, "hub.verify_token": "no"}).status_code == 403


def test_customer_gets_an_answer(api, shop, sent):
    assert deliver(api, shop.number_id, text_message("When does the shop open?")).status_code == 200
    assert len(sent) == 1
    assert sent[0]["to"] == CUSTOMER and sent[0]["text"]["body"] == "We open at *ten*."
    assert f"/{shop.number_id}/messages" in sent[0]["url"]


def test_unsigned_or_wrongly_signed_messages_are_refused(api, shop, sent, monkeypatch):
    message = text_message("When does the shop open?")
    assert deliver(api, shop.number_id, message, signature="sha256=bad").status_code == 403
    monkeypatch.delenv("WHATSAPP_APP_SECRET")
    assert deliver(api, shop.number_id, message).status_code == 403
    assert sent == []


def test_a_message_meta_sends_twice_is_answered_once(api, shop, sent):
    message = text_message("When does the shop open?")
    deliver(api, shop.number_id, message)
    deliver(api, shop.number_id, message)
    assert len(sent) == 1


def test_unanswered_question_alerts_staff_and_is_stored(api, shop, sent, llm):
    llm.reply = "[UNANSWERED] I've passed this to the team."
    deliver(api, shop.number_id, text_message("Do you sell cars?"))

    alert, reply = sent
    assert alert["to"] == STAFF
    assert "Do you sell cars?" in alert["text"]["body"] and f"wa.me/{CUSTOMER}" in alert["text"]["body"]
    assert reply["to"] == CUSTOMER and "[" not in reply["text"]["body"]

    url = f"/admin/project/{shop.project_id}/handoffs"
    [handoff] = api.get(url, headers=shop.admin).get_json()["handoffs"]
    assert (handoff["customerName"], handoff["alertStatus"]) == ("Rakesh", "sent")
    assert api.post(f"{url}/{handoff['handoffId']}/close", headers=shop.admin).status_code == 200
    assert api.get(url, headers=shop.admin).get_json()["handoffs"] == []


def test_alert_that_meta_could_not_deliver_is_marked(api, shop, sent, llm):
    llm.reply = "[UNANSWERED] No."
    deliver(api, shop.number_id, text_message("Do you sell cars?"))
    alert_id = db["handoffs"].find_one({"projectId": shop.project_id})["alertMessageId"]
    deliver(api, shop.number_id, statuses=[
        {"id": alert_id, "status": "failed", "errors": [{"code": 131047, "title": "Re-engagement message"}]}])
    assert db["handoffs"].find_one({"projectId": shop.project_id})["alertStatus"] == "failed"


def test_alert_uses_the_approved_template_when_set(api, shop, sent, llm):
    shop.patch(staffAlert={"phone": STAFF, "templateName": "staff_alert"})
    llm.reply = "[UNANSWERED] No."
    deliver(api, shop.number_id, text_message("Do you\nsell cars?"))
    parameters = sent[0]["template"]["components"][0]["parameters"]
    assert [p["text"] for p in parameters] == [f"Rakesh ({CUSTOMER})", "Do you sell cars?", "Not in the documents"]


def test_customer_who_hides_their_number_still_gets_a_reply(api, shop, sent):
    message = text_message("When does the shop open?")
    del message["from"]
    message["from_user_id"] = "IN.12345"
    deliver(api, shop.number_id, message, contacts=[{"profile": {"name": "R"}, "user_id": "IN.12345"}])
    assert sent[0]["recipient"] == "IN.12345" and "to" not in sent[0]


def test_voice_notes_get_a_polite_reply_without_using_the_model(api, shop, sent, llm):
    llm.calls.clear()
    deliver(api, shop.number_id, {"from": CUSTOMER, "id": f"wamid.in{next(_ids)}", "type": "audio", "audio": {}})
    assert "type your question" in sent[0]["text"]["body"] and llm.calls == []


def test_ended_trial_sends_one_notice_a_day_and_tells_staff(api, shop, sent, llm):
    db["adminprojects"].update_one({"projectId": shop.project_id},
                                   {"$set": {"trialEndsAt": datetime.now(timezone.utc) - timedelta(1)}})
    llm.calls.clear()
    for _ in range(3):
        deliver(api, shop.number_id, text_message("Aap kab khulte hain?"))
    assert [m["to"] for m in sent] == [STAFF, CUSTOMER]
    assert "Hamari team" in sent[1]["text"]["body"] and llm.calls == []


def test_inactive_project_stays_silent(api, shop, sent):
    shop.patch(projectStatus="inactive")
    deliver(api, shop.number_id, text_message("When does the shop open?"))
    assert sent == []


def test_model_outage_reaches_the_team_instead_of_silence(api, shop, sent, llm):
    llm.reply = RuntimeError("down")
    deliver(api, shop.number_id, text_message("When does the shop open?"))
    assert [m["to"] for m in sent] == [STAFF, CUSTOMER]
    assert "team will get back" in sent[1]["text"]["body"]


def test_another_bot_cannot_run_up_the_plan(api, shop, sent, monkeypatch):
    monkeypatch.setattr(whatsapp, "MAX_MESSAGES_PER_SENDER_PER_HOUR", 3)
    for _ in range(6):
        deliver(api, shop.number_id, text_message("When does the shop open?", sender="919833333333"))
    assert len(sent) == 3


def test_message_left_behind_by_a_dead_worker_is_answered_later(api, shop, sent):
    old = datetime.now(timezone.utc) - timedelta(minutes=10)
    db["whatsapp_events"].insert_one({
        "_id": "wamid.stuck", "phoneNumberId": shop.number_id, "sender": CUSTOMER, "senderName": None,
        "text": "When does the shop open?", "status": "processing", "attempts": 1,
        "createdAt": old, "updatedAt": old})
    deliver(api, shop.number_id, statuses=[{"id": "x", "status": "delivered"}])
    assert len(sent) == 1
    event = db["whatsapp_events"].find_one({"_id": "wamid.stuck"})
    assert event["status"] == "done" and "text" not in event


def test_two_projects_cannot_share_a_number(business, shop):
    assert business().patch(whatsapp={"phoneNumberId": shop.number_id}).status_code == 400


def test_messages_are_not_copied_into_the_request_log(api, shop, sent):
    deliver(api, shop.number_id, text_message("When does the shop open? code word papaya"))
    assert "papaya" not in str(list(db["api_logs"].find()))


@pytest.mark.parametrize("url,kept", [
    ("https://api.groq.com/openai/v1/chat/completions", False),
    ("https://graph.facebook.com/v27.0/1/messages", False),
    ("https://slack.com/api/chat.postMessage", True),
])
def test_prompts_and_replies_stay_out_of_the_outgoing_log(url, kept):
    from server import _outgoing_payload
    assert (_outgoing_payload(url, {"text": "private"}) is not None) == kept
