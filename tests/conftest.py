"""
Runs the real app against a local MongoDB with vector search:

    docker run -d -p 27017:27017 mongodb/mongodb-atlas-local:8.0
    pip install -r requirements.txt pytest
    pytest

The AI model and Meta are replaced with fakes, so these tests cover the
plumbing. Answer quality is measured separately by eval/run_answers.py.
"""
import hashlib
import math
import os
import re
import sys
import time
import uuid

import pytest

DB_NAME = f"rag_test_{uuid.uuid4().hex[:8]}"
os.environ.update({
    "MONGODB_URI": os.getenv("TEST_MONGODB_URI", "mongodb://localhost:27017/?directConnection=true"),
    "MONGODB_DB_NAME": DB_NAME,
    "GEMINI_API_KEY": "test",
    "LLM_PROVIDER": "gemini",
    "IMAGE_URL_SIGNING_SECRET": "test-signing",
    "CREDENTIAL_ENCRYPTION_KEY": "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=",
    "RATELIMIT_STORAGE_URI": "memory://",
    "WHATSAPP_VERIFY_TOKEN": "verify-me",
    "WHATSAPP_APP_SECRET": "app-secret",
    "WHATSAPP_ACCESS_TOKEN": "token",
    "APP_BASE_URL": "https://example.test",
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import llm_client  # noqa: E402

_WORD = re.compile(r"[a-z0-9]+")


def fake_embed(text, task_type=None, operation=None):
    """Hashed bag of words: texts that share words end up close together."""
    vector = [0.0] * 1536
    for word in _WORD.findall(text.lower()):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 1536] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm if v else 1e-6 for v in vector]


llm_client.embed = fake_embed
llm_client.prewarm = lambda: None

import server  # noqa: E402
import whatsapp  # noqa: E402
from database import client as mongo, db  # noqa: E402

server.limiter.enabled = False


class FakeLLM:
    """Records calls. `reply` is a string, an exception, or a function of the call."""

    def __init__(self):
        self.calls = []
        self.reply = "OK"

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.reply(kwargs) if callable(self.reply) else self.reply
        if isinstance(reply, Exception):
            raise reply
        usage = {"model": "fake", "input_tokens": 1, "output_tokens": 1, "total_tokens": 2, "cost_usd": 0}
        return llm_client.LLMResponse(reply), usage

    def operations(self):
        return [c["operation"] for c in self.calls]


@pytest.fixture(scope="session", autouse=True)
def database():
    db.create_collection("chunks")
    db["chunks"].create_search_index({"name": "vector_index", "type": "vectorSearch", "definition": {"fields": [
        {"type": "vector", "path": "embedding", "numDimensions": 1536, "similarity": "cosine"},
        {"type": "filter", "path": "knowledge_base_id"},
    ]}})
    for _ in range(120):
        if any(i.get("queryable") for i in db["chunks"].list_search_indexes("vector_index")):
            break
        time.sleep(1)
    else:
        pytest.fail("the vector index never became ready")
    yield
    mongo.drop_database(DB_NAME)


@pytest.fixture
def llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(llm_client, "generate_text", fake)
    return fake


@pytest.fixture
def api():
    return server.app.test_client()


@pytest.fixture
def sent(monkeypatch):
    """Messages the app tried to send through Meta, in order."""
    messages = []

    class Response:
        ok = True

        def json(self):
            return {"messages": [{"id": f"wamid.{uuid.uuid4().hex}"}]}

    def post(url, headers=None, json=None, timeout=None):
        messages.append({"url": url, **json})
        return Response()

    monkeypatch.setattr(whatsapp.requests, "post", post)
    # Run background work inline so tests can look at the result straight away.
    monkeypatch.setattr(whatsapp._pool, "submit", lambda fn, *a, **k: fn(*a, **k))
    return messages


class Business:
    def __init__(self, api, admin=None, **settings):
        self.api = api
        if admin is None:
            r = api.post("/admin/register", json={"companyName": "T", "companyPersona": "P"}).get_json()
            admin = {"apikey": r["apiKey"]}
        self.admin = admin
        body = {"projectName": "P", "projectInstruction": "Help.", "projectGuardrails": "Be polite.",
                "buttons": [], **settings}
        r = api.post("/admin/project", json=body, headers=self.admin)
        assert r.status_code == 201, r.get_data(as_text=True)
        r = r.get_json()
        self.project_id, self.key = r["projectId"], {"x-apikey": r["x-apikey"]}

    def upload(self, name, *lines, **form):
        import io
        import docx
        document = docx.Document()
        for line in lines:
            document.add_paragraph(line)
        buffer = io.BytesIO()
        document.save(buffer)
        buffer.seek(0)
        return self.api.post("/upload/document", data={"file": (buffer, name), **form}, headers=self.key)

    def chat(self, query, **extra):
        return self.api.post("/chat/v2", json={"query": query, **extra}, headers=self.key)

    def patch(self, **settings):
        return self.api.patch(f"/admin/project/{self.project_id}", json=settings, headers=self.admin)

    def wait_until_searchable(self, text):
        """The vector index trails writes by a moment."""
        from database import perform_semantic_retrieval
        for _ in range(60):
            found = perform_semantic_retrieval(fake_embed(text), self.project_id)
            if any(text in c["text"] for c in found):
                return
            time.sleep(0.5)
        raise AssertionError(f"{text!r} never became searchable")


@pytest.fixture
def business(api):
    return lambda **settings: Business(api, **settings)
