"""
Provider-agnostic LLM client.

Generation is pluggable via LLM_PROVIDER (groq | openai | gemini). Embeddings are
always Gemini: Groq serves no embedding model, and mixing embedding providers would be
worse than pinning one — vectors from different models occupy different spaces,
so a knowledge base embedded by one provider is unreadable by another. Splitting
generation from embeddings this way also means a generation-side outage or quota
cap never invalidates the indexed corpus.

Callers never see provider types. Every path returns an LLMResponse exposing
.text and .function_calls, so the phase packages stay provider-neutral and a
provider swap is a config change rather than a code change.
"""
import json
import logging
import os
import re
import threading
import time

logger = logging.getLogger(__name__)

PROVIDER = os.getenv("LLM_PROVIDER", "groq").strip().lower()

GROQ_CHAT_MODEL = os.getenv("GROQ_CHAT_MODEL", "openai/gpt-oss-120b")
# Optional free allowance, used first. When it runs out, replies move to
# LLM_PROVIDER (the paid one) without the customer noticing.
FREE_PROVIDER = os.getenv("LLM_FREE_PROVIDER", "").strip().lower()
FREE_TIMEOUT_SECONDS = 15
# How long to stay on the paid provider after the free one fails, when it does
# not say how long to wait.
FREE_RETRY_SECONDS = 60

MAX_RETRY_WAIT_SECONDS = 20

GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")

OPENAI_CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

GEMINI_CHAT_MODEL = os.getenv("GEMINI_CHAT_MODEL", "gemini-3.5-flash-lite")

# Providers that speak the OpenAI chat-completions dialect share one code path;
# they differ only in endpoint, key, and default model.
#   provider -> (base_url, api_key_env, default_model)
OPENAI_COMPATIBLE = {
    "groq": (GROQ_BASE_URL, "GROQ_API_KEY", GROQ_CHAT_MODEL),
    "openai": (OPENAI_BASE_URL, "OPENAI_API_KEY", OPENAI_CHAT_MODEL),
}

# Embeddings (Gemini only, regardless of PROVIDER)
EMBEDDING_MODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
# gemini-embedding-001 supports Matryoshka truncation (768 / 1536 / 3072).
# Must match the Atlas vector index's numDimensions.
EMBEDDING_DIMENSIONS = int(os.getenv("GEMINI_EMBEDDING_DIMENSIONS", "1536"))

CHAT_MODEL = (
    OPENAI_COMPATIBLE[PROVIDER][2] if PROVIDER in OPENAI_COMPATIBLE else GEMINI_CHAT_MODEL
)

if FREE_PROVIDER and (FREE_PROVIDER not in OPENAI_COMPATIBLE or FREE_PROVIDER == PROVIDER):
    # Gemini is refused on purpose: Google's free tier lets people read what is
    # sent to it and says not to submit personal or confidential information.
    raise RuntimeError(
        f"LLM_FREE_PROVIDER={FREE_PROVIDER!r} is not usable. Set it to groq, with a different LLM_PROVIDER."
    )

_free_resumes_at = 0.0

_gemini_client = None
_gemini_lock = threading.Lock()
_http_session_obj = None


class LLMError(Exception):
    """
    Raised when a generation or embedding call fails after retries.
    `retry_after` is set when the provider said how many seconds to wait.
    """

    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class FunctionCall:
    """A tool call, normalized across providers."""

    def __init__(self, name, args):
        self.name = name
        self.args = args or {}

    def __repr__(self):
        return f"FunctionCall(name={self.name!r}, args={self.args!r})"


class LLMResponse:
    """
    Normalized generation result.

    .text            assistant text ("" when the model only called tools)
    .function_calls  list[FunctionCall], empty when no tool was called
    """

    def __init__(self, text, function_calls=None):
        self.text = text or ""
        self.function_calls = function_calls or []


def _gemini():
    global _gemini_client
    # Two threads creating it at once would leave one with a closed client.
    with _gemini_lock:
        if _gemini_client is None:
            from google import genai
            api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
            if not api_key:
                raise LLMError("GEMINI_API_KEY not set (required for embeddings)")
            _gemini_client = genai.Client(api_key=api_key)
    return _gemini_client


def _http_session():
    """
    A module-level Session so the TLS connection is reused across calls.
    A fresh `requests.post` renegotiates TLS every time, which on a
    high-latency link costs more than the generation itself.
    """
    global _http_session_obj
    if _http_session_obj is None:
        import requests
        _http_session_obj = requests.Session()
    return _http_session_obj


def prewarm():
    """
    Establish provider connections at startup rather than on the first user
    request. Cold start costs ~13s (TLS handshake plus client construction),
    and the request that pays it is the first one a visitor makes — the worst
    possible one to be slow. Safe to call more than once; failures are logged
    and swallowed so a provider being briefly unreachable can't stop boot.
    """
    try:
        t = time.perf_counter()
        embed("warmup", task_type="RETRIEVAL_QUERY", operation="Prewarm Embedding")
        logger.info(f"  [PREWARM] embeddings ready in {(time.perf_counter() - t) * 1000:.0f}ms")
    except Exception as e:
        logger.warning(f"  [PREWARM] embedding warmup failed (non-fatal): {e}")

    if PROVIDER in OPENAI_COMPATIBLE:
        base_url, key_env, _ = OPENAI_COMPATIBLE[PROVIDER]
        try:
            t = time.perf_counter()
            api_key = os.getenv(key_env)
            if api_key:
                _http_session().get(
                    f"{base_url}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                    timeout=30,
                )
                logger.info(
                    f"  [PREWARM] {PROVIDER} ready in {(time.perf_counter() - t) * 1000:.0f}ms"
                )
        except Exception as e:
            logger.warning(f"  [PREWARM] {PROVIDER} warmup failed (non-fatal): {e}")


def _usage(model, input_tokens, output_tokens, total_tokens=None):
    from token_logger import estimate_cost
    return {
        "model": model,
        "input_tokens": input_tokens or 0,
        "output_tokens": output_tokens or 0,
        "total_tokens": total_tokens if total_tokens is not None else (input_tokens or 0) + (output_tokens or 0),
        "cost_usd": estimate_cost(model, input_tokens or 0, output_tokens or 0),
    }


# ------------------------------------------------- OpenAI-compatible (Groq, OpenAI)

def _openai_compatible_call(
    provider, system_instruction, contents, temperature, max_output_tokens, json_mode, tools, model,
    timeout=120,
):
    """
    Shared path for every provider speaking the OpenAI chat-completions dialect
    (Groq, OpenAI). Called over plain HTTP rather than through an SDK — the
    surface used here (messages, JSON mode, tools) is small and stable, and
    `requests` is already a dependency.
    """
    base_url, key_env, default_model = OPENAI_COMPATIBLE[provider]

    api_key = os.getenv(key_env)
    if not api_key:
        raise LLMError(f"{key_env} not set")

    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.extend(_to_openai_messages(contents))

    payload = {
        "model": model or default_model,
        "messages": messages,
        "temperature": temperature,
    }
    if max_output_tokens:
        payload["max_tokens"] = max_output_tokens
    if "gpt-oss" in payload["model"]:
        # These models think before answering, and the thinking counts against
        # max_tokens; the tasks here are too simple to need much of it.
        payload["reasoning_effort"] = "low"
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if tools:
        payload["tools"] = [
            {"type": "function", "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("parameters") or {"type": "object", "properties": {}},
            }}
            for t in tools
        ]
        payload["tool_choice"] = "auto"

    resp = _http_session().post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    if not resp.ok:
        try:
            retry_after = float(resp.headers.get("retry-after", ""))
        except ValueError:
            retry_after = None
        raise LLMError(f"{provider} {resp.status_code}: {resp.text[:300]}", retry_after)

    body = resp.json()
    choice = body["choices"][0]["message"]

    calls = []
    for tc in choice.get("tool_calls") or []:
        raw = tc.get("function", {}).get("arguments") or "{}"
        try:
            args = json.loads(raw)
        except json.JSONDecodeError:
            # A malformed argument blob is a failed tool call, not a failed
            # request — drop it so the caller falls through to its non-tool path.
            logger.error(f"{provider} returned unparseable tool arguments: {raw[:200]}")
            continue
        calls.append(FunctionCall(tc["function"]["name"], args))

    u = body.get("usage") or {}
    return (
        LLMResponse(choice.get("content"), calls),
        _usage(payload["model"], u.get("prompt_tokens"), u.get("completion_tokens"), u.get("total_tokens")),
    )


def _to_openai_messages(contents):
    """
    Normalize the caller's `contents` into OpenAI-style messages.

    Accepts a bare string, or the Gemini-shaped list the phase packages already
    build ({"role": "user"|"model", "parts": [{"text": ...}]}), so callers don't
    need provider-specific branches.
    """
    if contents is None:
        return []
    if isinstance(contents, str):
        return [{"role": "user", "content": contents}]

    out = []
    for item in contents:
        if isinstance(item, str):
            out.append({"role": "user", "content": item})
            continue
        role = item.get("role", "user")
        parts = item.get("parts") or []
        text = " ".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
        if not text:
            text = item.get("content", "") or ""
        out.append({"role": "assistant" if role == "model" else role, "content": text})
    return out


# ---------------------------------------------------------------- Gemini

def _gemini_retry_after(error):
    """Seconds Google asks to wait after a 429, or None."""
    if getattr(error, "code", None) != 429:
        return None
    match = re.search(r"retryDelay\W+([\d.]+)s", str(error))
    return float(match.group(1)) if match else None


def _gemini_call(system_instruction, contents, temperature, max_output_tokens,
                 json_mode, tools, model, thinking_budget):
    from google.genai import types

    model = model or GEMINI_CHAT_MODEL
    # Gemini 3.5 and later ignore temperature, and will reject it in future.
    older = model.startswith(("gemini-2", "gemini-3.1", "gemini-3-"))
    cfg = {"temperature": temperature} if older else {}
    if system_instruction:
        cfg["system_instruction"] = system_instruction
    if max_output_tokens:
        cfg["max_output_tokens"] = max_output_tokens
    if json_mode:
        cfg["response_mime_type"] = "application/json"
    if tools:
        cfg["tools"] = [types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name=t["name"],
                description=t.get("description", ""),
                parameters=t.get("parameters") or None,
            )
            for t in tools
        ])]
    if thinking_budget is not None:
        # Gemini spends thinking tokens against max_output_tokens, so an
        # unbounded budget on a tightly-capped call can consume the entire
        # allowance and return empty text. Every task here is shallow enough
        # not to need it.
        # Newer models take a level in place of a budget, and reject a budget of 0.
        cfg["thinking_config"] = (
            types.ThinkingConfig(thinking_budget=thinking_budget) if model.startswith("gemini-2")
            else types.ThinkingConfig(thinking_level="minimal" if thinking_budget == 0 else "medium")
        )

    raw = _gemini().models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(**cfg),
    )

    calls = [FunctionCall(c.name, dict(c.args) if c.args else {}) for c in (raw.function_calls or [])]
    meta = getattr(raw, "usage_metadata", None)
    return (
        LLMResponse(raw.text if not calls else (raw.text or ""), calls),
        _usage(
            model,
            getattr(meta, "prompt_token_count", 0),
            getattr(meta, "candidates_token_count", 0),
            getattr(meta, "total_token_count", None),
        ),
    )


# ---------------------------------------------------------------- free allowance

def _try_free(operation, call_args):
    """
    One attempt on the free provider. Returns None when it is used up or
    failing, and then leaves it alone until it is worth asking again, so a
    spent allowance costs one failed call rather than one per message.
    """
    global _free_resumes_at
    if not FREE_PROVIDER or time.time() < _free_resumes_at:
        return None
    try:
        response, token_info = _openai_compatible_call(
            FREE_PROVIDER, *call_args, model=None, timeout=FREE_TIMEOUT_SECONDS)
        if not response.text and not response.function_calls:
            raise LLMError("empty reply")
        return response, token_info
    except Exception as e:
        wait = getattr(e, "retry_after", None) or FREE_RETRY_SECONDS
        _free_resumes_at = time.time() + wait
        logger.warning(f"{operation}: free {FREE_PROVIDER} unavailable, using {PROVIDER} for {wait:.0f}s: {e}")
        return None


# ---------------------------------------------------------------- public API

def generate_text(
    system_instruction=None,
    contents=None,
    temperature=0.3,
    max_output_tokens=None,
    json_mode=False,
    tools=None,
    model=None,
    operation="LLM Call",
    thinking_budget=0,
    provider=None,
):
    """
    Single entry point for generation. Returns (LLMResponse, token_info).

    `tools` is a list of provider-neutral dicts:
        {"name": str, "description": str, "parameters": <JSON Schema object>}

    Uses the free provider while it has allowance (see LLM_FREE_PROVIDER), unless
    the caller asked for a specific provider or model. Otherwise retries once on
    failure, then raises LLMError.
    """
    if provider is None and model is None:
        free = _try_free(operation, (
            system_instruction, contents, temperature, max_output_tokens, json_mode, tools))
        if free:
            _log_usage(operation, free[1]["model"], free[1])
            return free

    active = (provider or PROVIDER).lower()
    last_error = None

    for attempt in range(3):
        try:
            if active in OPENAI_COMPATIBLE:
                response, token_info = _openai_compatible_call(
                    active, system_instruction, contents, temperature,
                    max_output_tokens, json_mode, tools, model,
                )
            else:
                response, token_info = _gemini_call(
                    system_instruction, contents, temperature,
                    max_output_tokens, json_mode, tools, model, thinking_budget,
                )
            _log_usage(operation, token_info["model"], token_info)
            return response, token_info
        except Exception as e:
            last_error = e
            logger.error(f"{operation} failed on {active} (attempt {attempt + 1}): {e}")
            # A per-minute limit clears in seconds, so it is worth the wait, and
            # a second one, because requests and tokens are limited separately.
            # A daily limit is not, and the caller should hear about it now.
            retry_after = getattr(e, "retry_after", None) or _gemini_retry_after(e)
            if (retry_after or 0) > MAX_RETRY_WAIT_SECONDS or attempt == (1 if retry_after is None else 2):
                break
            time.sleep(retry_after or 1)

    raise LLMError(f"{operation} failed after retries: {last_error}")


def embed(text, task_type="RETRIEVAL_DOCUMENT", operation="Text Embedding"):
    """
    Embed text via Gemini, regardless of the configured generation provider.

    task_type must be RETRIEVAL_DOCUMENT when indexing content and
    RETRIEVAL_QUERY when embedding a user question — Gemini trains these as a
    matched pair, and mixing them up degrades retrieval silently rather than
    raising.

    Raises rather than returning a zero vector, which would rank as "nothing
    relevant found" instead of surfacing the outage.
    """
    from google.genai import types

    last_error = None
    for attempt in range(2):
        try:
            response = _gemini().models.embed_content(
                model=EMBEDDING_MODEL,
                contents=text,
                config=types.EmbedContentConfig(
                    task_type=task_type,
                    output_dimensionality=EMBEDDING_DIMENSIONS,
                ),
            )
            values = response.embeddings[0].values

            # Truncated MRL vectors are no longer unit-length; Atlas cosine
            # similarity assumes normalized input, so renormalize here.
            if EMBEDDING_DIMENSIONS != 3072:
                norm = sum(v * v for v in values) ** 0.5
                if norm > 0:
                    values = [v / norm for v in values]
            return values
        except Exception as e:
            last_error = e
            logger.error(f"Embedding failed (attempt {attempt + 1}/2): {e}")
            if attempt == 0:
                time.sleep(1)

    raise LLMError(f"Embedding failed after retries: {last_error}")


def _log_usage(operation, model, token_info):
    try:
        from token_logger import log_openai_expenditure
        log_openai_expenditure(
            operation, model,
            token_info["input_tokens"], token_info["output_tokens"], token_info["total_tokens"],
        )
    except Exception as e:
        logger.error(f"Failed to log token usage: {e}")
