from datetime import datetime, timedelta, timezone

from database import db


def _overview(shop):
    clients = shop.api.get("/admin/overview", headers=shop.admin).get_json()["clients"]
    return next(c for c in clients if c["projectId"] == shop.project_id)


def test_page_loads_without_a_key_but_holds_no_data(api):
    page = api.get("/admin/dashboard")
    assert page.status_code == 200 and "script-src 'self'" in page.headers["Content-Security-Policy"]
    assert api.get("/admin/dashboard/admin.js").status_code == 200
    assert api.get("/admin/dashboard/../server.py").status_code == 404
    r = api.get("/admin/overview")
    assert r.status_code == 401 and "error" in r.get_json()


def test_overview_shows_only_this_admins_clients(business):
    a, b = business(replyLimit=1000, trialDays=3), business()
    a.upload("one.docx", "Pumps cost 9000 rupees")
    a.upload("two.docx", "Service costs 400 rupees")
    client = _overview(a)
    assert (client["documentCount"], client["waitingQuestions"], client["replyLimit"]) == (2, 0, 1000)
    assert client["trialEndsAt"].endswith("+00:00")
    assert b.project_id not in a.api.get("/admin/overview", headers=a.admin).get_data(as_text=True)


def test_every_client_route_refuses_another_admin(business):
    a, b = business(), business()
    file_id = a.upload("one.docx", "Pumps cost 9000 rupees").get_json()["raw_fileid"]
    base = f"/admin/project/{a.project_id}"
    for method, path in (("GET", "/documents"), ("POST", "/documents"), ("DELETE", f"/documents/{file_id}"),
                         ("GET", "/chats"), ("POST", "/ask"), ("GET", "/handoffs")):
        r = b.api.open(base + path, method=method, headers=b.admin)
        assert r.status_code == 404, path
    assert _overview(a)["documentCount"] == 1


def test_owner_can_upload_and_delete_documents(business):
    import io
    import docx
    shop = business()
    document, buffer = docx.Document(), io.BytesIO()
    document.add_paragraph("Pumps cost 9000 rupees")
    document.save(buffer)
    buffer.seek(0)
    base = f"/admin/project/{shop.project_id}/documents"
    assert shop.api.post(base, data={"file": (buffer, "p.docx")}, headers=shop.admin).status_code == 201
    [d] = shop.api.get(base, headers=shop.admin).get_json()["documents"]
    assert shop.api.delete(f"{base}/{d['documentId']}", headers=shop.admin).status_code == 200
    assert _overview(shop)["documentCount"] == 0


def test_test_questions_cost_the_client_nothing_and_stay_out_of_chats(business, llm):
    shop = business(replyLimit=0)
    shop.upload("info.docx", "The shop opens at ten every morning")
    shop.wait_until_searchable("shop opens at ten")
    db["adminprojects"].update_one({"projectId": shop.project_id},
                                   {"$set": {"trialEndsAt": datetime.now(timezone.utc) - timedelta(1)}})
    llm.reply = "[UNANSWERED] No."
    base = f"/admin/project/{shop.project_id}"
    r = shop.api.post(f"{base}/ask", json={"question": "Do you sell cars?", "chatId": "1"}, headers=shop.admin)
    assert r.get_json() == {"answer": "No.", "answered": False}
    client = _overview(shop)
    assert (client["repliesThisMonth"], client["waitingQuestions"]) == (0, 0)
    assert shop.api.get(f"{base}/chats", headers=shop.admin).get_json()["chats"] == []


def test_customer_chats_are_listed(business, llm):
    shop = business()
    shop.upload("info.docx", "The shop opens at ten every morning")
    shop.wait_until_searchable("shop opens at ten")
    llm.reply = "Ten."
    shop.chat("When does the shop open?", phone="919800000009")
    [chat] = shop.api.get(f"/admin/project/{shop.project_id}/chats", headers=shop.admin).get_json()["chats"]
    assert chat["customer"] == "919800000009"
    assert [(m["from"], m["text"]) for m in chat["messages"]] == [
        ("customer", "When does the shop open?"), ("assistant", "Ten.")]


def test_saving_the_same_number_keeps_its_token(business):
    shop = business()
    shop.patch(whatsapp={"phoneNumberId": "888001", "accessToken": "EAA"})
    shop.patch(whatsapp={"phoneNumberId": "888001"})
    assert _overview(shop)["whatsapp"]["hasOwnAccessToken"] is True
    shop.patch(whatsapp={"phoneNumberId": "888002"})
    assert _overview(shop)["whatsapp"]["hasOwnAccessToken"] is False
