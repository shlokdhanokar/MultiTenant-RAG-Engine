import pytest

import llm_client
from llm_client import LLMError, LLMResponse


@pytest.fixture
def providers(monkeypatch):
    """Which provider was called, in order. `free` is what the free one does."""
    calls = []
    state = {"free": "free answer", "calls": calls}
    usage = {"model": "m", "input_tokens": 1, "output_tokens": 1, "total_tokens": 2, "cost_usd": 0}

    def free(provider, *args, **kwargs):
        calls.append(provider)
        if isinstance(state["free"], Exception):
            raise state["free"]
        return LLMResponse(state["free"]), usage

    def paid(*args, **kwargs):
        calls.append("paid")
        return LLMResponse("paid answer"), usage

    monkeypatch.setattr(llm_client, "FREE_PROVIDER", "groq")
    monkeypatch.setattr(llm_client, "_free_resumes_at", 0.0)
    monkeypatch.setattr(llm_client, "_openai_compatible_call", free)
    monkeypatch.setattr(llm_client, "_gemini_call", paid)
    monkeypatch.setattr(llm_client, "_log_usage", lambda *a: None)
    return state


def ask():
    return llm_client.generate_text(contents="hi")[0].text


def test_free_is_used_while_it_lasts(providers):
    assert [ask(), ask()] == ["free answer"] * 2
    assert providers["calls"] == ["groq", "groq"]


def test_exhausted_free_moves_to_paid_and_comes_back(providers, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(llm_client.time, "time", lambda: now[0])
    providers["free"] = LLMError("groq 429: limit", retry_after=300)

    assert [ask(), ask()] == ["paid answer"] * 2
    # The second message did not wait on the exhausted provider again.
    assert providers["calls"] == ["groq", "paid", "paid"]

    now[0] += 301
    providers["free"] = "free answer"
    assert ask() == "free answer"


@pytest.mark.parametrize("problem", [TimeoutError("slow"), ""])
def test_any_free_failure_still_gets_an_answer(providers, problem):
    providers["free"] = problem
    assert ask() == "paid answer"


def test_off_by_default(providers, monkeypatch):
    monkeypatch.setattr(llm_client, "FREE_PROVIDER", "")
    assert ask() == "paid answer" and providers["calls"] == ["paid"]


def test_retry_after_is_read_from_the_response(monkeypatch):
    class Response:
        ok, status_code, text, headers = False, 429, "limit", {"retry-after": "42"}
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setattr(llm_client, "_http_session", lambda: type("S", (), {"post": lambda *a, **k: Response})())
    with pytest.raises(LLMError) as e:
        llm_client._openai_compatible_call("groq", None, "hi", 0, 10, False, None, None)
    assert e.value.retry_after == 42


def test_usage_is_priced_by_the_model_that_answered():
    from database import db, get_usage_summary
    from token_logger import PRICING
    message = {"promptTokens": 1_000_000, "completionTokens": 0, "totalTokens": 1_000_000}
    db["chathistories"].insert_one({"sessionId": "u", "adminId": "usage", "projectId": "p", "messages": [
        {**message, "model": "openai/gpt-oss-120b"}, {**message, "model": "gemini-2.5-flash"}, message]})
    [project] = get_usage_summary("usage")
    assert project["messageCount"] == 3
    assert project["estimatedCostUsd"] == pytest.approx(2 * PRICING["gemini-2.5-flash"]["input"])
