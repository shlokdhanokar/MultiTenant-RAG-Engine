"""
A practice copy of the CRM and the client portal on your own computer.

    pip install -r scripts/requirements-local.txt
    python scripts/run_local.py

It keeps everything in memory and ignores .env, so it cannot reach the live
database, and it starts again from the sample data every time. WhatsApp is not
connected. The assistant gives real answers only if GROQ_API_KEY is set in the
terminal first.
"""
import hashlib
import io
import os
import secrets
import sys
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PORT = int(os.getenv("PORT", "8000"))
ADMIN_KEY = "practice"
PHONE, PASSWORD = "9000000001", "practice123"

groq_key = os.getenv("GROQ_API_KEY", "")

import dotenv  # noqa: E402

# server.py reads .env, which may hold the live database's address.
dotenv.load_dotenv = lambda *args, **kwargs: False

os.environ.update({
    "MONGODB_URI": "mongodb://in-memory", "MONGODB_DB_NAME": "practice",
    "RATELIMIT_STORAGE_URI": "memory://", "IMAGE_URL_SIGNING_SECRET": secrets.token_hex(32),
    "GEMINI_API_KEY": "not-used", "GROQ_API_KEY": groq_key or "not-set", "LLM_PROVIDER": "groq",
    "LLM_FREE_PROVIDER": "", "ADMIN_REGISTRATION_TOKEN": "", "WHATSAPP_ACCESS_TOKEN": "",
    "MAX_API_KEYS_LIMIT": "50",
})

import mongomock  # noqa: E402
import pymongo  # noqa: E402
from mongomock.gridfs import enable_gridfs_integration  # noqa: E402

enable_gridfs_integration()
_memory = mongomock.MongoClient()
pymongo.MongoClient = lambda *args, **kwargs: _memory

import llm_client  # noqa: E402

# Clients on the free AI are searched by keyword, so the stored numbers are never read.
llm_client.embed = lambda *args, **kwargs: [0.0] * llm_client.EMBEDDING_DIMENSIONS
llm_client.prewarm = lambda: None
if not groq_key:
    def _no_ai(**kwargs):
        text = "[UNANSWERED] This practice copy has no AI key, so it cannot answer."
        return llm_client.LLMResponse(text), {
            "model": "none", "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cost_usd": 0}
    llm_client.generate_text = _no_ai

import portal_accounts  # noqa: E402
import server  # noqa: E402
from database import db  # noqa: E402


def _day(offset):
    return (date.today() + timedelta(days=offset)).isoformat()


def add_sample_data():
    """Made-up businesses, added through the same routes the pages use."""
    web = server.app.test_client()
    admin = web.post("/admin/register", json={"companyName": "PageReply", "companyPersona": "Owner"}).get_json()
    db["admindetails"].update_one({"adminId": admin["adminId"]}, {
        "$set": {"masterKeyHash": hashlib.sha256(ADMIN_KEY.encode()).hexdigest()}})
    headers = {"apikey": ADMIN_KEY}

    def send(path, method="POST", **json):
        r = web.open("/admin" + path, method=method, json=json, headers=headers)
        if r.status_code >= 400:
            raise RuntimeError(f"{path}: {r.get_data(as_text=True)}")
        return r.get_json()

    def client(name, about, **settings):
        return send("/project", projectName=name, buttons=[], aiMode="free",
                    projectInstruction=f"You are the WhatsApp assistant of {name}. {about}",
                    projectGuardrails="Never offer discounts. Never say that a booking is confirmed.", **settings)["projectId"]

    salon = client("Nila Salon (sample)", "A salon in Kukatpally.", replyLimit=1000, trialDays=3,
                   whatsapp={"phoneNumberId": "1"}, staffAlert={"phone": "9000000009"})
    clinic = client("City Dental (sample)", "A dental clinic in Miyapur.", replyLimit=3000,
                    whatsapp={"phoneNumberId": "2"})
    with open(os.path.join(ROOT, "eval", "salon.docx"), "rb") as f:
        r = web.post(f"/admin/project/{salon}/documents", headers=headers,
                     data={"file": (io.BytesIO(f.read()), "salon-information.docx")})
    if r.status_code != 201:
        raise RuntimeError(r.get_data(as_text=True))

    send(f"/project/{salon}/account", "PATCH", contactName="Asha", contactPhone=PHONE, area="Kukatpally",
         businessType="Salon")
    send(f"/project/{clinic}/account", "PATCH", contactName="Dr. Meera", contactPhone="9000000002",
         area="Miyapur", businessType="Dental clinic", notes="Prefers calls after 6 pm.")
    send(f"/project/{clinic}/payments", amount=2999, paidOn=_day(-29), aiMode="free")

    now = datetime.now(timezone.utc)
    talk = [("user", "Ladies haircut kitne ka hai?"), ("ai", "Women's haircut ka price Rs 600 hai."),
            ("user", "Is parking available?"), ("ai", "I don't have this information right now. I have forwarded "
                                                       "your message to our staff, and they will reply to you.")]
    db["chathistories"].insert_one({
        "sessionId": "sample", "projectId": salon, "customer": "919000000021", "createdAt": now, "updatedAt": now,
        "messages": [{"sender": s, "content": t, "createdAt": now} for s, t in talk]})
    db["handoffs"].insert_one({
        "projectId": salon, "customer": "919000000021", "customerName": "Rakesh", "question": "Is parking available?",
        "reason": "unanswered", "status": "open", "alertStatus": "sent", "createdAt": now})

    for lead in (
        {"business": "Lakshmi Motors (sample)", "businessType": "Pump dealer", "area": "Ranigunj", "phone": "90000 00011",
         "stage": "Interested", "agreed": True, "nextDate": _day(0), "message": "Hello. I am sharing a short video about PageReply."},
        {"business": "Cool Point (sample)", "businessType": "AC repair", "area": "KPHB", "phone": "90000 00014"},
    ):
        send("/leads", **lead)

    portal_accounts.use_link(send(f"/project/{salon}/logins", phone=PHONE, name="Asha")["token"], PASSWORD)


if __name__ == "__main__":
    add_sample_data()
    print(f"""
PageReply practice copy is running. Everything in it is made up and is
forgotten when you stop it with Ctrl+C.

  Your CRM       http://localhost:{PORT}/admin/dashboard
                 Admin key: {ADMIN_KEY}

  Client login   http://localhost:{PORT}/portal/
                 Phone: {PHONE}   Password: {PASSWORD}

  AI answers     {"on (Groq)" if groq_key else "off: GROQ_API_KEY is not set"}
""", flush=True)
    # Only this computer can open it.
    server.app.run(host="127.0.0.1", port=PORT, threaded=True)
