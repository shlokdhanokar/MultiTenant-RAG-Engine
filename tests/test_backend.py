from datetime import datetime, timedelta, timezone

import pytest

from database import db


def _system_prompt(llm):
    return next(c for c in llm.calls if c["operation"] == "RAG Response")["system_instruction"]


def _context(llm):
    return next(c for c in reversed(llm.calls) if c["operation"] == "RAG Response")["contents"][-1]["parts"][0]["text"]


def test_same_customer_has_separate_chats_with_two_businesses(business, llm):
    a, b = business(), business()
    for shop in (a, b):
        shop.upload("info.docx", "The shop opens at ten every morning")
        shop.wait_until_searchable("shop opens at ten")

    first = a.chat("When does the shop open? My secret is apple", phone="919800000001")
    second = b.chat("When does the shop open?", phone="919800000001")

    assert first.get_json()["session_id"] != second.get_json()["session_id"]
    assert "apple" not in str(llm.calls[-1]["contents"])


def test_a_session_id_from_another_business_is_refused(business, llm):
    a, b = business(), business()
    a.upload("info.docx", "The shop opens at ten every morning")
    a.wait_until_searchable("shop opens at ten")
    session = a.chat("When does the shop open?").get_json()["session_id"]

    assert b.chat("What did I ask?", session_id=session).status_code == 400


def test_uploading_the_same_file_name_replaces_the_old_prices(business, llm):
    shop = business()
    shop.upload("prices.docx", "Pump installation costs 850 rupees")
    shop.wait_until_searchable("850 rupees")
    old_files = db["fs.files"].count_documents({"filename": "prices.docx"})

    r = shop.upload("prices.docx", "Pump installation costs 990 rupees")
    assert r.get_json()["documents_replaced"] == 1
    shop.wait_until_searchable("990 rupees")

    shop.chat("What does pump installation cost?")
    assert "990" in _context(llm) and "850" not in _context(llm)
    assert db["fs.files"].count_documents({"filename": "prices.docx"}) == old_files


def test_replacing_a_document_that_had_another_name(business):
    shop = business()
    old = shop.upload("jan.docx", "Service visit costs 300 rupees").get_json()["raw_fileid"]
    shop.upload("terms.docx", "Warranty lasts one year")

    assert shop.upload("feb.docx", "Service visit costs 350 rupees", replaces=old).status_code == 201
    listed = shop.api.get("/upload/documents", headers=shop.key).get_json()["documents"]
    assert [d["fileName"] for d in listed] == ["feb.docx", "terms.docx"]


def test_a_failed_upload_keeps_the_old_document(business, monkeypatch):
    import server
    from phase2_retrieval.rag_logic import EmbeddingGenerationError
    shop = business()
    shop.upload("prices.docx", "Pump installation costs 850 rupees")

    def fail(*args, **kwargs):
        raise EmbeddingGenerationError("down")
    monkeypatch.setattr(server, "generate_text_embedding", fail)

    assert shop.upload("prices.docx", "Pump installation costs 990 rupees").status_code == 502
    assert len(shop.api.get("/upload/documents", headers=shop.key).get_json()["documents"]) == 1


def test_a_business_cannot_delete_or_replace_anothers_document(business):
    a, b = business(), business()
    theirs = a.upload("prices.docx", "Pump installation costs 850 rupees").get_json()["raw_fileid"]

    assert b.api.delete(f"/upload/documents/{theirs}", headers=b.key).status_code == 404
    assert b.upload("x.docx", "Anything at all", replaces=theirs).status_code == 404
    assert len(a.api.get("/upload/documents", headers=a.key).get_json()["documents"]) == 1


def test_inactive_and_ended_trials_do_not_reply_or_call_the_model(business, llm):
    shop = business(trialDays=3)
    db["adminprojects"].update_one(
        {"projectId": shop.project_id},
        {"$set": {"trialEndsAt": datetime.now(timezone.utc) - timedelta(minutes=1)}},
    )
    r = shop.chat("Hello")
    assert (r.status_code, r.get_json()["reason"]) == (403, "trial_ended")

    shop.patch(trialDays=None, projectStatus="inactive")
    assert shop.chat("Hello").get_json()["reason"] == "inactive"
    assert llm.calls == []


def test_reply_limit_counts_only_real_replies(business, llm):
    from llm_client import LLMError
    shop = business(replyLimit=2)
    shop.upload("info.docx", "The shop opens at ten every morning")
    shop.wait_until_searchable("shop opens at ten")

    llm.reply = LLMError("down")
    assert shop.chat("When does the shop open?").status_code == 500
    llm.reply = "Ten."
    assert [shop.chat("When does the shop open?").status_code for _ in range(3)] == [200, 200, 403]
    r = shop.api.get(f"/admin/project/{shop.project_id}", headers=shop.admin)
    assert r.get_json()["repliesThisMonth"] == 2


def test_simultaneous_messages_cannot_pass_the_limit():
    from concurrent.futures import ThreadPoolExecutor
    from plan_limits import PlanBlocked, reserve_reply

    def attempt(_):
        try:
            return bool(reserve_reply({"projectId": "race", "replyLimit": 5}))
        except PlanBlocked:
            return False
    with ThreadPoolExecutor(16) as pool:
        assert sum(pool.map(attempt, range(40))) == 5


def test_hinglish_question_is_searched_in_english_and_answered_in_hinglish(business, llm):
    shop = business()
    shop.upload("info.docx", "Scuba diving is offered at the resort every morning")
    shop.wait_until_searchable("Scuba diving")
    llm.reply = lambda call: ("Is scuba diving offered at the resort?"
                              if call["operation"] == "Search Query Rewrite" else "Haan ji.")

    assert shop.chat("Kya resort mein scuba diving hoti hai?").get_json()["answered"] is True
    assert llm.operations() == ["Search Query Rewrite", "RAG Response"]
    assert "Hinglish" in _system_prompt(llm)


def test_plain_english_question_costs_one_model_call(business, llm):
    shop = business()
    shop.upload("info.docx", "The shop opens at ten every morning")
    shop.wait_until_searchable("shop opens at ten")
    shop.chat("When does the shop open?")
    assert llm.operations() == ["RAG Response"]


def test_follow_up_question_is_completed_from_the_chat(business, llm):
    shop = business()
    shop.upload("info.docx", "The 2 HP pump costs 9000 rupees")
    shop.wait_until_searchable("2 HP pump")
    shop.chat("Do you sell the 2 HP pump?", phone="919800000002")
    llm.calls.clear()
    shop.chat("What is its price?", phone="919800000002")

    rewrite = llm.calls[0]
    assert rewrite["operation"] == "Search Query Rewrite" and "2 HP pump" in rewrite["contents"]


def test_unanswered_marker_is_hidden_and_reported(business, llm):
    shop = business()
    shop.upload("info.docx", "The shop opens at ten every morning")
    shop.wait_until_searchable("shop opens at ten")
    llm.reply = "[UNANSWERED] Sorry, I don't have that information."

    body = shop.chat("Do you sell cars?").get_json()
    assert body["answered"] is False
    assert body["reply"][0]["content"] == "Sorry, I don't have that information."

    # The customer is told that staff will reply, so staff must be able to see it.
    assert "forwarded your message to our staff" in llm.calls[-1]["system_instruction"]
    url = f"/admin/project/{shop.project_id}/handoffs"
    [handoff] = shop.api.get(url, headers=shop.admin).get_json()["handoffs"]
    assert (handoff["question"], handoff["reason"]) == ("Do you sell cars?", "unanswered")


def test_a_client_without_documents_forwards_every_question(business, llm):
    shop = business()
    assert "staff ko bhej diya" in shop.chat("Price kitna hai?").get_json()["reply"][0]["content"]
    handoffs = shop.api.get(f"/admin/project/{shop.project_id}/handoffs", headers=shop.admin).get_json()
    assert len(handoffs["handoffs"]) == 1


def test_made_up_image_ids_are_dropped(business, llm):
    shop = business()
    shop.upload("info.docx", "The shop opens at ten every morning")
    shop.wait_until_searchable("shop opens at ten")
    llm.reply = "Ten. [IMAGE: 69fb3f5129f312cd85c993ba]"
    assert shop.chat("When does the shop open?").get_json()["reply"] == [{"type": "text", "content": "Ten."}]


@pytest.mark.parametrize("bad", [
    {"trialDays": -1}, {"trialDays": "3"}, {"replyLimit": 1.5}, {"replyLimit": True},
    {"projectStatus": "off"}, {"staffAlert": {"phone": "123"}}, {"whatsapp": {}}, {},
])
def test_bad_settings_are_refused(business, bad):
    assert business().patch(**bad).status_code == 400


def test_settings_belong_to_their_own_admin(business):
    a, b = business(), business()
    r = b.api.patch(f"/admin/project/{a.project_id}", json={"replyLimit": 0}, headers=b.admin)
    assert r.status_code == 404
    r = b.api.post("/integrations/apikey/connect", headers=b.admin,
                   json={"serviceId": "x", "projectId": a.project_id, "apiKey": "k"})
    assert r.status_code == 404


def test_access_tokens_are_never_returned_or_logged(business):
    shop = business()
    r = shop.patch(whatsapp={"phoneNumberId": "777001", "accessToken": "EAA-secret"})
    listed = shop.api.get(f"/admin/projects/{db['adminprojects'].find_one({'projectId': shop.project_id})['adminId']}",
                          headers=shop.admin)
    stored = db["adminprojects"].find_one({"projectId": shop.project_id})["whatsapp"]
    for text in (r.get_data(as_text=True), listed.get_data(as_text=True)):
        assert "EAA-secret" not in text and stored["accessTokenEncrypted"] not in text
    assert "EAA-secret" not in str(list(db["api_logs"].find())) + str(stored)


def test_registration_can_be_locked(api, monkeypatch):
    monkeypatch.setenv("ADMIN_REGISTRATION_TOKEN", "letmein")
    body = {"companyName": "T", "companyPersona": "P"}
    assert api.post("/admin/register", json=body).status_code == 403
    assert api.post("/admin/register", json=body, headers={"X-Registration-Token": "letmein"}).status_code == 201
