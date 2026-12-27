import uuid

import pytest

import llm_client
from phase2_retrieval.rag_logic import keyword_search, split_answer_tag
from test_whatsapp import CUSTOMER, STAFF, deliver, text_message


@pytest.fixture
def free_shop(business, llm, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    number_id = f"free-{uuid.uuid4()}"
    shop = business(aiMode="free", whatsapp={"phoneNumberId": number_id}, staffAlert={"phone": STAFF})
    shop.number_id = number_id
    shop.upload("info.docx", "The shop opens at ten every morning")

    def refuse(*args, **kwargs):
        raise AssertionError("a customer message was sent to Gemini")
    monkeypatch.setattr(llm_client, "embed", refuse)
    return shop


def test_no_customer_message_reaches_gemini(free_shop, llm, sent):
    llm.reply = "Ten."
    for text in ("When does the shop open?", "Dukaan kab khulti hai?", "aur Sunday?"):
        deliver(free_shop.api, free_shop.number_id, text_message(text))
    assert [m["to"] for m in sent] == [CUSTOMER] * 3
    assert {c["provider"] for c in llm.calls} == {"groq"}
    assert "opens at ten" in llm.calls[0]["contents"][-1]["parts"][0]["text"]


def test_integrations_and_formatting_stay_off_gemini_too(free_shop, llm, monkeypatch):
    from phase3_formatting import message_formatter
    from phase4_integrations import intent_router
    monkeypatch.setattr(message_formatter, "generate_text", llm)
    monkeypatch.setattr(intent_router, "get_connected_services", lambda project_id: pytest.fail("routed"))
    llm.reply = '{"chosen_type": "session_text", "text": "Ten."}'
    r = free_shop.api.post("/chat/v3", json={"query": "When does the shop open?"}, headers=free_shop.key)
    assert r.status_code == 200
    assert "WhatsApp Formatting Agent" in llm.operations()
    assert {c["provider"] for c in llm.calls} == {"groq"}


def test_used_up_free_limit_reaches_the_team(free_shop, llm, sent):
    llm.reply = llm_client.LLMError("groq 429", retry_after=9000)
    deliver(free_shop.api, free_shop.number_id, text_message("When does the shop open?"))
    assert [m["to"] for m in sent] == [STAFF, CUSTOMER]


def test_a_short_document_takes_one_request_per_reply(free_shop, llm):
    free_shop.chat("Dukaan kab khulti hai?")
    assert llm.operations() == ["RAG Response"]


def test_free_mode_reads_only_its_own_documents(free_shop, business, llm):
    other = business()
    other.upload("other.docx", "The shop opens at ten and the code is guava")
    free_shop.chat("When does the shop open? guava")
    assert "code is guava" not in str(llm.calls[-1]["contents"])


def test_paying_moves_the_client_to_the_standard_ai(business, llm, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    shop = business(aiMode="free")
    shop.upload("info.docx", "The shop opens at ten every morning")
    shop.wait_until_searchable("shop opens at ten")
    shop.patch(aiMode="standard", trialDays=None)
    shop.chat("When does the shop open?")
    assert llm.calls[-1]["provider"] is None


def test_free_mode_needs_a_groq_key(business, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert business().patch(aiMode="free").status_code == 400
    assert business().patch(aiMode="cheap").status_code == 400


def test_keyword_search_finds_the_right_part_of_a_long_document():
    chunks = [{"topic_name": f"Topic {i}", "text": f"General text about item {i} for sale"} for i in range(30)]
    chunks[17] = {"topic_name": "Warranty", "text": "Submersible pumps have an 18 month warranty"}
    chunks[23] = {"topic_name": "Service", "text": "Installation costs 850 rupees"}
    assert keyword_search("warranties on a submersible pump", chunks)[0] is chunks[17]
    assert keyword_search("installation cost", chunks)[0] is chunks[23]
    assert len(keyword_search("anything", chunks)) == 6


def test_reads_how_long_google_asks_to_wait():
    class Limited(Exception):
        code = 429
    assert llm_client._gemini_retry_after(Limited("{'retryDelay': '12.5s'}")) == 12.5
    assert llm_client._gemini_retry_after(Limited("quota")) is None
    assert llm_client._gemini_retry_after(ValueError("retryDelay: 5s")) is None


@pytest.mark.parametrize("raw,expected", [
    ("[ANSWERED] Rs 850.", ("Rs 850.", True)),
    ("[ANSWERED] Rs 850. [UNANSWERED] (No more details)", ("Rs 850.", True)),
    ("[UNANSWERED] I don't have that.", ("I don't have that.", False)),
    ("Rs 850. [UNANSWERED] I don't know about delivery.", ("Rs 850.  I don't know about delivery.", False)),
    ("Hello!", ("Hello!", True)),
])
def test_reads_whether_the_question_was_answered(raw, expected):
    assert split_answer_tag(raw) == expected


@pytest.mark.parametrize("retry_after,calls", [(5, 3), (9000, 1)])
def test_waits_for_a_short_limit_but_not_a_daily_one(monkeypatch, retry_after, calls):
    seen, slept = [], []

    def limited(*args, **kwargs):
        seen.append(1)
        raise llm_client.LLMError("429", retry_after=retry_after)
    monkeypatch.setattr(llm_client, "_openai_compatible_call", limited)
    monkeypatch.setattr(llm_client.time, "sleep", slept.append)
    with pytest.raises(llm_client.LLMError):
        llm_client.generate_text(contents="hi", provider="groq")
    assert len(seen) == calls and all(s == retry_after for s in slept)
