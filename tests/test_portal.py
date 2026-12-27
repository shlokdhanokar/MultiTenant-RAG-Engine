import io
from datetime import datetime, timedelta, timezone

import docx
import pytest

import portal_accounts
import server
from database import db

OURS = {"X-Requested-With": "pagereply"}
PASSWORD = "blue mango 42"
_numbers = iter(range(9000000001, 9000009999))


class Person:
    """Someone from a business, with their own browser."""

    def __init__(self, shop, phone=None):
        self.shop, self.phone = shop, phone or str(next(_numbers))
        self.browser = server.app.test_client()
        r = shop.api.post(f"/admin/project/{shop.project_id}/logins",
                          json={"phone": self.phone, "name": "Asha"}, headers=shop.admin)
        assert r.status_code == 201, r.get_data(as_text=True)
        self.token = r.get_json()["token"]

    def post(self, path, json=None, headers=OURS, **kwargs):
        return self.browser.post("/portal/api" + path, json=json, headers=headers, **kwargs)

    def get(self, path):
        return self.browser.get("/portal/api" + path)

    def set_up(self):
        assert self.post("/setup", {"token": self.token, "password": PASSWORD}).status_code == 200
        return self


def test_link_sets_a_password_once(business):
    person = Person(business(projectName="Nila Salon"))
    assert person.get("/me").status_code == 401
    assert person.post("/login", {"phone": person.phone, "password": ""}).status_code == 401
    assert person.post("/setup", {"token": person.token, "password": "short"}).status_code == 400
    person.set_up()
    assert person.get("/me").get_json()["business"]["projectName"] == "Nila Salon"
    assert person.post("/setup", {"token": person.token, "password": "another one"}).status_code == 400

    person.post("/logout")
    assert person.get("/me").status_code == 401
    assert person.post("/login", {"phone": person.phone, "password": "wrong"}).status_code == 401
    assert person.post("/login", {"phone": f"+91 {person.phone}", "password": PASSWORD}).status_code == 200
    assert person.get("/me").status_code == 200


def test_session_cookie_is_locked_down(business):
    person = Person(business())
    r = person.browser.post("/portal/api/setup", json={"token": person.token, "password": PASSWORD},
                            headers=OURS, base_url="https://example.test")
    cookie = r.headers["Set-Cookie"]
    assert all(part in cookie for part in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/portal"))
    assert db["portal_sessions"].find_one({"_id": cookie.split("=")[1].split(";")[0]}) is None


def test_expired_link_and_session_do_not_work(business):
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    person = Person(business())
    db["portal_users"].update_one({"_id": "91" + person.phone}, {"$set": {"linkExpiresAt": past}})
    assert person.post("/setup", {"token": person.token, "password": PASSWORD}).status_code == 400
    other = Person(business()).set_up()
    db["portal_sessions"].update_many({"phone": "91" + other.phone}, {"$set": {"expiresAt": past}})
    assert other.get("/me").status_code == 401


def test_a_business_reaches_only_its_own_data(business, llm):
    a, b = business(projectName="Shop A", staffAlert=None), business(projectName="Shop B")
    a_file = a.upload("a.docx", "Papaya costs 40 rupees").get_json()["raw_fileid"]
    llm.reply = "[UNANSWERED] No."
    a.chat("Secret papaya question", phone="919800000001")
    question = a.api.get(f"/admin/project/{a.project_id}/handoffs", headers=a.admin).get_json()["handoffs"][0]
    person = Person(b).set_up()

    seen = "".join(person.get(p).get_data(as_text=True) for p in ("/me", "/questions", "/chats", "/documents"))
    assert "Shop B" in seen
    assert not any(s in seen for s in ("Shop A", "papaya", "a.docx", a.project_id))
    assert person.browser.delete(f"/portal/api/documents/{a_file}", headers=OURS).status_code == 404
    assert person.post(f"/questions/{question['handoffId']}/close").status_code == 404
    # A project id sent by hand changes nothing.
    person.post("/staff", {"phone": "9811111111", "projectId": a.project_id})
    assert db["adminprojects"].find_one({"projectId": a.project_id}).get("staffAlert") is None
    # The portal's sign-in is worth nothing on the owner's routes.
    assert person.browser.get("/admin/overview").status_code == 401


def test_the_client_never_sees_the_owners_notes(business):
    shop = business(aiMode="standard")
    shop.api.patch(f"/admin/project/{shop.project_id}/account", json={"notes": "Pays late"}, headers=shop.admin)
    body = Person(shop).set_up().get("/me").get_data(as_text=True)
    assert not any(s in body for s in ("Pays late", "notes", "aiMode", "projectInstruction", "adminId"))


def test_the_client_can_run_their_own_page(business, llm):
    shop = business(staffAlert={"phone": "919811111111", "templateName": "staff_alert"})
    person = Person(shop).set_up()
    document, buffer = docx.Document(), io.BytesIO()
    document.add_paragraph("The shop opens at ten every morning")
    document.save(buffer)
    buffer.seek(0)
    r = person.browser.post("/portal/api/documents", data={"file": (buffer, "info.docx")}, headers=OURS)
    assert r.status_code == 201
    shop.wait_until_searchable("shop opens at ten")

    llm.reply = "[UNANSWERED] No."
    assert person.post("/ask", {"question": "Do you sell cars?", "chatId": "1"}).get_json()["answered"] is False
    assert person.get("/questions").get_json()["handoffs"] == []
    shop.chat("Do you sell cars?", phone="919800000002")
    [question] = person.get("/questions").get_json()["handoffs"]
    assert person.post(f"/questions/{question['handoffId']}/close").status_code == 200
    assert len(person.get("/chats").get_json()["chats"]) == 1

    assert person.post("/staff", {"phone": "98222 22222"}).status_code == 200
    assert db["adminprojects"].find_one({"projectId": shop.project_id})["staffAlert"] == {
        "phone": "919822222222", "templateName": "staff_alert", "templateLanguage": "en"}
    [d] = person.get("/documents").get_json()["documents"]
    assert person.browser.delete(f"/portal/api/documents/{d['documentId']}", headers=OURS).status_code == 200


def test_another_website_cannot_act_for_a_signed_in_person(business):
    person = Person(business()).set_up()
    assert person.post("/staff", {"phone": "9811111111"}, headers={}).status_code == 403


def test_changing_the_password_signs_out_other_devices(business):
    person = Person(business()).set_up()
    phone = server.app.test_client()
    phone.post("/portal/api/login", json={"phone": person.phone, "password": PASSWORD}, headers=OURS)
    assert person.post("/password", {"old": "wrong", "new": "green guava 7"}).status_code == 400
    assert person.post("/password", {"old": PASSWORD, "new": "green guava 7"}).status_code == 200
    assert person.get("/me").status_code == 200
    assert phone.get("/portal/api/me").status_code == 401


def test_owner_can_remove_a_login(business):
    shop = business()
    person = Person(shop).set_up()
    base = f"/admin/project/{shop.project_id}/logins"
    assert business().api.delete(f"{base}/91{person.phone}", headers=business().admin).status_code == 404
    assert shop.api.delete(f"{base}/91{person.phone}", headers=shop.admin).status_code == 200
    assert person.get("/me").status_code == 401
    assert person.post("/login", {"phone": person.phone, "password": PASSWORD}).status_code == 401


def test_one_phone_cannot_open_two_businesses(business):
    person = Person(business())
    other = business()
    r = other.api.post(f"/admin/project/{other.project_id}/logins", json={"phone": person.phone}, headers=other.admin)
    assert r.status_code == 400


def test_passwords_and_links_are_not_stored_or_logged(business):
    person = Person(business()).set_up()
    stored = str(list(db["portal_users"].find())) + str(list(db["portal_sessions"].find())) + str(list(db["api_logs"].find()))
    assert PASSWORD not in stored and person.token not in stored


def test_portal_serves_only_its_own_files(api):
    assert api.get("/portal/").status_code == 200
    assert api.get("/portal/common.js").status_code == 200
    assert api.get("/portal/admin.js").status_code == 404
    assert api.get("/portal").status_code in (301, 308)


def test_repeated_wrong_passwords_are_stopped(business):
    person = Person(business()).set_up()
    server.limiter.enabled = True
    try:
        codes = [person.post("/login", {"phone": person.phone, "password": "wrong"}).status_code for _ in range(12)]
        assert codes[:10] == [401] * 10 and codes[10:] == [429] * 2
    finally:
        server.limiter.enabled = False
        server.limiter.reset()


@pytest.mark.parametrize("typed,stored", [("98765 43210", "919876543210"), ("098765 43210", "919876543210"),
                                          ("+91 98765-43210", "919876543210"), ("+1 415 555 0100", "14155550100")])
def test_phone_numbers_are_stored_one_way(typed, stored):
    assert portal_accounts.parse_phone(typed) == stored
