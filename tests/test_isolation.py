"""
Every client's project sits under one admin account, so these tests put both
businesses there: the project alone has to keep them apart.
"""
import json
import uuid

import pytest

import server
from database import db
from test_whatsapp import deliver, text_message

SECRET = "mango"


@pytest.fixture
def two(business, llm):
    a = business(whatsapp={"phoneNumberId": f"iso-a-{uuid.uuid4()}"})
    b = business(admin=a.admin, whatsapp={"phoneNumberId": f"iso-b-{uuid.uuid4()}"})
    a.upload("a.docx", f"Pump price is 9000 rupees, internal code {SECRET}")
    b.upload("b.docx", "Pump price is 5000 rupees")
    a.wait_until_searchable(SECRET)
    b.wait_until_searchable("5000")
    llm.calls.clear()
    return a, b


def test_the_model_only_sees_the_asked_business(two, llm, sent):
    a, b = two
    b.chat(f"What is the pump price? internal code {SECRET}?")
    number = db["adminprojects"].find_one({"projectId": b.project_id})["whatsapp"]["phoneNumberId"]
    deliver(b.api, number, text_message("What is the pump price?"))
    contexts = [c["contents"][-1]["parts"][0]["text"].split("USER QUERY")[0]
                for c in llm.calls if c["operation"] == "RAG Response"]
    assert len(contexts) == 2
    assert all("5000" in c and SECRET not in c for c in contexts)


def test_one_business_key_shows_nothing_of_the_other(two):
    a, b = two
    file_id = a.api.get("/upload/documents", headers=a.key).get_json()["documents"][0]["documentId"]
    seen = b.api.get("/upload/documents", headers=b.key).get_json()["documents"]
    assert [d["fileName"] for d in seen] == ["b.docx"]
    assert b.api.delete(f"/upload/documents/{file_id}", headers=b.key).status_code == 404
    # A client's key is not an admin key.
    for path in (f"/admin/project/{a.project_id}", f"/admin/project/{a.project_id}/handoffs", "/admin/usage"):
        assert b.api.get(path, headers={"apikey": b.key["x-apikey"]}).status_code == 401


def test_the_public_demo_cannot_open_a_client(two):
    a, _ = two
    project = a.project_id
    assert project not in a.api.get("/api/demo/tenants").get_data(as_text=True)
    for path in ("chunks", "documents", "projection", "eval"):
        assert a.api.get(f"/api/demo/{path}/{project}").status_code == 404
    assert a.api.get(f"/api/demo/document/{project}/a.docx").status_code == 404
    for path in ("chat", "compare"):
        r = a.api.post(f"/api/demo/{path}", json={"query": "price", "projectId": project})
        assert r.status_code == 404


def test_images_need_a_valid_signed_link(api):
    image_id = str(server.fs.put(b"x", filename="a.png"))
    assert api.get(f"/image/{image_id}").status_code == 403
    signed = server.generate_image_url("", image_id)
    assert api.get(signed).status_code == 200
    other = str(server.fs.put(b"y", filename="b.png"))
    assert api.get(signed.replace(image_id, other)).status_code == 403


def test_every_route_is_public_on_purpose_or_needs_a_key(api):
    """A new route without a key check fails here until it is listed."""
    public = {"/health", "/image/<image_id>", "/admin/register", "/integrations/oauth/callback",
              "/webhooks/whatsapp", "/static/<path:filename>",
              "/admin/dashboard", "/admin/dashboard/<path:name>",
              # The portal's page, and signing in and out of it.
              "/portal/", "/portal/<name>", "/portal/api/login", "/portal/api/setup", "/portal/api/logout"}
    for rule in server.app.url_map.iter_rules():
        if rule.rule in public or rule.rule.startswith("/api/demo/"):
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            url = rule.rule
            for argument in rule.arguments:
                url = url.replace(f"<{argument}>", "x")
            r = api.open(url, method=method, data=json.dumps({}), content_type="application/json",
                         headers={"X-Requested-With": "pagereply"})
            assert r.status_code == 401, f"{method} {rule.rule}"
