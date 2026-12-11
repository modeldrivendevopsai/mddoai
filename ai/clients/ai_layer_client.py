"""HTTP client for ai-layer: chat completions and provider listings. No
fallback on failure, the call's result is the deliverable, so errors
propagate as real httpx.HTTPStatusErrors (status code + URL included),
matching retrieval's own top-level call pattern, not caught here."""
import httpx

from clients.required_env import required_env

AI_LAYER_URL = required_env("AI_LAYER_URL")
# 15 minutes: real free-tier LLM latency (rate-limit backoff, a long prompt, a
# slow provider) is unpredictable enough that a tighter default just trades a
# slow-but-real answer for a false failure. Every caller in this repo shares
# this one default rather than tuning a different number per call site.
LLM_CHAT_TIMEOUT = 900.0


def _chat_payload(
    messages: list[dict],
    model: str | None,
    tools: list[dict] | None,
    tool_choice: str | None,
    temperature: float | None = None,
) -> dict:
    payload = {"messages": messages, "model": model}
    if tools is not None:
        payload["tools"] = tools
    if tool_choice is not None:
        payload["tool_choice"] = tool_choice
    if temperature is not None:
        payload["temperature"] = temperature
    return payload


def chat(
    messages: list[dict],
    model: str | None = None,
    tools: list[dict] | None = None,
    tool_choice: str | None = None,
    temperature: float | None = None,
    timeout: float = LLM_CHAT_TIMEOUT,
) -> dict:
    """POST to ai-layer's /chat endpoint, returns its parsed JSON response
    directly: {"model": ..., "content": str | None, "tool_calls": [{"function":
    {"name": ..., "arguments": "..."}}] | None}. content is None when the
    model responded with only tool calls. `temperature` is omitted (letting
    the provider's own default apply) when not given."""
    payload = _chat_payload(messages, model, tools, tool_choice, temperature)
    response = httpx.post(f"{AI_LAYER_URL}/chat", json=payload, timeout=timeout)
    response.raise_for_status()
    return response.json()


async def achat(
    client: httpx.AsyncClient,
    messages: list[dict],
    model: str | None = None,
    tools: list[dict] | None = None,
    tool_choice: str | None = None,
) -> dict:
    """Async counterpart to chat(), for a caller already running inside an
    event loop with its own httpx.AsyncClient — retrieval.py's whole crawl
    is one such caller, and needs to be: a plain synchronous chat() call
    from inside async code would block that event loop for the call's full
    duration, stalling every other concurrent fetch/cleanup it's running,
    not just this one. Takes the client as a parameter rather than opening
    its own, same reason: the caller may be pooling one client across many
    concurrent calls (see retrieval.py's clean_page_content()), which a
    fresh client per call would lose. No timeout override here either, the
    caller's own client already carries the timeout it was built with."""
    payload = _chat_payload(messages, model, tools, tool_choice)
    response = await client.post(f"{AI_LAYER_URL}/chat", json=payload)
    response.raise_for_status()
    return response.json()


def list_providers() -> list[dict]:
    """Proxies ai-layer's real GET /providers. The frontend never calls
    ai-layer directly (see ai/ui-host/CLAUDE.md), orchestrator is the one
    place that does, on its behalf, so the model picker can show real,
    current provider/tier options rather than a hardcoded list that could
    drift."""
    response = httpx.get(f"{AI_LAYER_URL}/providers", timeout=10.0)
    response.raise_for_status()
    return response.json()


# Above the 30s one-token check ai-layer makes before it adds a chain entry.
SETTINGS_TIMEOUT = 60.0


def settings_request(method: str, path: str, body: dict | None = None) -> tuple[int, object]:
    """Passes one keys-or-chain request through to ai-layer, for the Settings
    screen (path like "keys", "chain/order", "chain/c_1a2b/test"). Unlike the
    calls above, ai-layer's own error answers (404 unknown id, 422 a failed
    check or a bad order) are returned, not raised: they are the answer the
    screen shows. Only a failure to reach ai-layer at all raises."""
    response = httpx.request(method, f"{AI_LAYER_URL}/{path}", json=body, timeout=SETTINGS_TIMEOUT)
    return response.status_code, (response.json() if response.content else None)
