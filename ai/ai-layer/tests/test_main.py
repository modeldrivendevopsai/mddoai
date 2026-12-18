"""
FastAPI endpoint tests. No real API calls — router.chat is mocked.

Tests verify:
  1. /health reports ok.
  2. /providers lists every configured model (MODELS), not just the currently-usable ones
     (AVAILABLE), each with an available flag reflecting whether it has a real key.
  3. /chat returns content+model on success.
  4. /chat passes an unrecognized model on; chat() runs the whole chain for it.
  5. /chat accepts "auto" and passes it straight through.
  6. /chat converts a downstream exception into a 500.
  7. /chat forwards tools/tool_choice to chat() only when provided, and serializes any
     tool_calls on the response message into plain dicts (the shape orchestrator's HTTP
     client — the sole consumer of this contract — expects back).

Orchestrator's endpoints (/start, /rerun/{stage_id}, /judge, /review/{stage_id}) now live
in the standalone orchestrator service — see orchestrator/tests/test_main.py.
"""
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from conftest import reload_router_modules

# conftest.py sets fake provider keys at import time. Force a fresh import here too,
# in case another test module already reloaded router.config under different env vars.
reload_router_modules()

import main  # noqa: E402

client = TestClient(main.app)


def ok_response(model):
    r = MagicMock()
    r.model = model
    # tool_calls=None explicitly — MagicMock() would otherwise auto-vivify a truthy
    # mock attribute, which chat_endpoint's `if message.tool_calls:` would wrongly
    # treat as "the model called a tool".
    r.choices = [MagicMock(message=MagicMock(content="hello", tool_calls=None))]
    return r


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_providers_lists_every_chain_entry_in_order():
    response = client.get("/providers")
    assert response.status_code == 200
    assert [p["name"] for p in response.json()] == [e["id"] for e in main.store.list_chain()]


def test_providers_were_imported_from_env_keys_on_first_start():
    # conftest.py fakes GOOGLE/MISTRAL/CEREBRAS/GROQ/ANTHROPIC_API_KEY, so the
    # first start imports an entry for each of their models, all switched on.
    # The Claude subscription is not asserted: it depends on the machine's ~/.claude.
    by_provider = {}
    for p in client.get("/providers").json():
        by_provider.setdefault(p["tier"], []).append(p["available"])
    for provider in ("gemini", "mistral", "cerebras", "groq"):
        assert by_provider.get(provider) and all(by_provider[provider]), provider
    assert any(p["label"].startswith("claude (imported") for p in client.get("/providers").json())


def test_second_gemini_model_is_tried_right_after_the_first():
    # Each Gemini model has its own per-minute budget, so the import places the
    # second one before any other provider, and both share one key.
    chain = main.store.list_chain()
    assert [e["model"].split("/")[0] for e in chain[:2]] == ["gemini", "gemini"]
    assert chain[0]["key_id"] == chain[1]["key_id"]


def test_switched_off_entry_is_listed_unavailable_and_chat_runs_the_whole_chain():
    entry = main.store.list_chain()[0]
    main.store.update_entry(entry["id"], enabled=False)
    main.reload_chain()
    try:
        by_name = {p["name"]: p["available"] for p in client.get("/providers").json()}
        assert by_name[entry["id"]] is False
        assert entry["id"] not in main.chain_names()
        with patch.object(main, "chat", return_value=ok_response("gemini/gemini-2.5-flash")) as mock_chat:
            response = client.post(
                "/chat", json={"messages": [{"role": "user", "content": "hi"}], "model": entry["id"]}
            )
        assert response.status_code == 200
        mock_chat.assert_called_once_with([{"role": "user", "content": "hi"}], model=entry["id"])
    finally:
        main.store.update_entry(entry["id"], enabled=True)
        main.reload_chain()


def test_reorder_takes_effect_without_restart():
    ids = [e["id"] for e in main.store.list_chain()]
    main.store.reorder(ids[::-1])
    main.reload_chain()
    try:
        assert main.chain_names()[0] == ids[-1]
    finally:
        main.store.reorder(ids)
        main.reload_chain()


def test_chat_is_503_when_chain_is_empty():
    with patch.object(main, "chat", side_effect=main.NoChainConfigured("No LLM keys are in the chain.")):
        response = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert response.status_code == 503


def test_chat_returns_content_and_model_on_success():
    with patch.object(main, "chat", return_value=ok_response("gemini/gemini-2.5-flash")) as mock_chat:
        response = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    assert response.status_code == 200
    assert response.json() == {"content": "hello", "model": "gemini/gemini-2.5-flash", "tool_calls": None}
    mock_chat.assert_called_once_with([{"role": "user", "content": "hi"}], model=None)


def test_chat_passes_an_unknown_model_on_for_the_whole_chain():
    # chat() runs the whole chain for a model not in it (test_router covers that),
    # so a run pinned to a removed entry, or to a pre-chain model name, goes on.
    with patch.object(main, "chat", return_value=ok_response("gemini/gemini-2.5-flash")) as mock_chat:
        response = client.post(
            "/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "model": "gemini-flash"},
        )

    assert response.status_code == 200
    mock_chat.assert_called_once_with([{"role": "user", "content": "hi"}], model="gemini-flash")


def test_chat_accepts_auto():
    with patch.object(main, "chat", return_value=ok_response("gemini/gemini-2.5-flash")) as mock_chat:
        response = client.post(
            "/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "model": "auto"},
        )

    assert response.status_code == 200
    mock_chat.assert_called_once_with([{"role": "user", "content": "hi"}], model="auto")


def test_chat_returns_500_on_downstream_error():
    with patch.object(main, "chat", side_effect=RuntimeError("all providers exhausted")):
        response = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    assert response.status_code == 500
    assert response.json()["detail"] == "all providers exhausted"


def test_chat_passes_tools_and_tool_choice_through_to_router_chat():
    tools = [{"type": "function", "function": {"name": "foo", "parameters": {}}}]
    with patch.object(main, "chat", return_value=ok_response("gemini/gemini-2.5-flash")) as mock_chat:
        response = client.post(
            "/chat",
            json={
                "messages": [{"role": "user", "content": "hi"}],
                "tools": tools,
                "tool_choice": "auto",
            },
        )

    assert response.status_code == 200
    mock_chat.assert_called_once_with(
        [{"role": "user", "content": "hi"}], model=None, tools=tools, tool_choice="auto"
    )


def test_chat_omits_tools_and_tool_choice_kwargs_when_not_provided():
    with patch.object(main, "chat", return_value=ok_response("gemini/gemini-2.5-flash")) as mock_chat:
        client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]})

    mock_chat.assert_called_once_with([{"role": "user", "content": "hi"}], model=None)


def test_chat_passes_temperature_through_to_router_chat():
    with patch.object(main, "chat", return_value=ok_response("gemini/gemini-2.5-flash")) as mock_chat:
        response = client.post(
            "/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "temperature": 0},
        )

    assert response.status_code == 200
    mock_chat.assert_called_once_with([{"role": "user", "content": "hi"}], model=None, temperature=0)


def test_chat_serializes_tool_calls_in_response():
    response_with_tool_call = MagicMock()
    response_with_tool_call.model = "gemini/gemini-2.5-flash"
    tool_call = MagicMock()
    tool_call.function.name = "rerun_stage"
    tool_call.function.arguments = "{}"
    response_with_tool_call.choices = [MagicMock(message=MagicMock(content=None, tool_calls=[tool_call]))]

    with patch.object(main, "chat", return_value=response_with_tool_call):
        response = client.post(
            "/chat",
            json={
                "messages": [{"role": "user", "content": "hi"}],
                "tools": [{"type": "function", "function": {"name": "rerun_stage", "parameters": {}}}],
                "tool_choice": "auto",
            },
        )

    assert response.status_code == 200
    assert response.json() == {
        "content": None,
        "model": "gemini/gemini-2.5-flash",
        "tool_calls": [{"function": {"name": "rerun_stage", "arguments": "{}"}}],
    }
