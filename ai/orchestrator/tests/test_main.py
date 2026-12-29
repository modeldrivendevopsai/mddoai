"""
FastAPI endpoint tests for the orchestrator service.

Real end-to-end test of the two-service split, not hand-mocked JSON shapes:
clients/cicd_platform_builder_client's httpx calls are routed to a REAL,
in-process cicd_platform_builder.main.app via httpx.ASGITransport, this
exercises cicd_platform_builder's actual FastAPI validation, busy guards, and
stage staleness checks too, the same ones a real deployed cicd_platform_builder
container would enforce, not orchestrator's own guesses about what they'd
say. clients/ai_layer_client's, clients/retrieval_client's, and
clients/validator_agent_client's httpx calls (the true external network
boundary) are still mocked directly, same as every other test in this
repo, the last of those three only matters once a test reaches pim/psm/atl
/acceleo, which now call validator_agent_client for their own real (mock)
content instead of ai_layer_client (see cicd_platform_builder/stages/pim/
agent.py etc.).

Narration is fully decoupled from the request/response cycle now (see
chat_log.py): recording a stage event on cicd_platform_builder never triggers
a chat() call by itself, narration only happens lazily, in the background,
the next time something polls GET /events. Most tests here never poll
/events, so they never see a narration call at all, only the stage agent's
own real chat()/retrieval call (mocked). Tests that DO poll /events (and
therefore want to assert on the resulting narration) wait for chat_log's
own background thread explicitly (_wait_for_narration()), separately from
cicd_platform_builder's own stage-run thread (cicd_platform_builder.runs.wait_for_idle()).

Tests verify:
  1. POST /start starts the docs stage running in the background and
     returns 202 immediately; a downstream failure surfaces as a
     call_failed event via GET /events, not a 500; 409 if a stage is still
     running (cicd_platform_builder's own busy guard, not orchestrator's).
  2. POST /review/{stage_id} records the review; approving starts the next
     stage running (202) or returns {"status": "complete"} on the last
     stage; rejecting returns {"status": "rerun", ...} without starting
     anything; 400 on stage mismatch or missing correction, 409 if busy.
  3. POST /rerun/{stage_id} starts the current stage running again (202);
     accepts overrides only for the docs stage; 400 for overrides on any
     other stage, or stage mismatch; 409 if busy.
  4. GET /events returns the merged (mirrored + narrated) event log,
     current_stage, and busy, sourced from cicd_platform_builder over HTTP.
  5. POST /message dispatches whatever tool call(s) the (mocked) LLM
     response returns; returns a clarification directly when no tool is
     called; converts a downstream error into a 500.
  6. POST /reset replaces the current run with a fresh, blank one; 409 if busy.
  7. POST /resume/{run_id} makes a past run current again; 404 for an
     unknown run_id; 409 if busy.
"""
import asyncio
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

import chat_log
import cicd_platform_builder.main
import main
from clients import (
    acceleo_agent_client,
    ai_layer_client,
    atl_agent_client,
    execution_agent_client,
    cicd_platform_builder_client,
    psm_agent_client,
    retrieval_client,
    serialization_agent_client,
    validator_agent_client,
)
from cicd_platform_builder import runs as ir_runs
from cicd_platform_builder.pipeline import IntegrationRun

client = TestClient(main.app)

# Routes cicd_platform_builder_client's httpx calls to a REAL, in-process
# cicd_platform_builder.main.app instead of a real network connection,
# httpx.ASGITransport runs the actual ASGI app in-process, no real socket.
# ASGITransport only implements the async transport interface (there is no
# sync equivalent), but cicd_platform_builder_client itself is synchronous
# (matching every other client in this repo), so each call gets its own
# fresh httpx.AsyncClient + asyncio.run() rather than sharing one client
# across event loops, which httpx's async client doesn't support safely.
def _routed_to_cicd_platform_builder(method, url, **kwargs):
    path = url[len(cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL):]

    async def _do_request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=cicd_platform_builder.main.app), base_url="http://ir-test"
        ) as ac:
            return await ac.request(method, path, **kwargs)

    return asyncio.run(_do_request())


@pytest.fixture(autouse=True)
def real_cicd_platform_builder():
    """Each test drives a real cicd_platform_builder.main.app through HTTP, so
    isolate them from each other by resetting its own run registry between
    tests (reaching into cicd_platform_builder.runs directly, the same state
    cicd_platform_builder's own tests reset, orchestrator no longer holds any
    of this itself)."""
    original_default = ir_runs._default
    original_runs = dict(ir_runs._runs)
    ir_runs._default = IntegrationRun()
    ir_runs._runs = {ir_runs._default.run_id: ir_runs._default}
    with patch.object(cicd_platform_builder_client, "httpx") as mock_httpx:
        mock_httpx.request.side_effect = _routed_to_cicd_platform_builder
        yield
    ir_runs._default = original_default
    ir_runs._runs = original_runs


def _fake_httpx_response(content=None, model="gemini/gemini-2.5-flash", tool_calls=None):
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"content": content, "model": model, "tool_calls": tool_calls}
    return resp


def _fake_validate_response(valid=True, issues=None):
    # pim is the one remaining stage that calls validator_agent_client for
    # its own real content directly (see cicd_platform_builder/stages/pim/agent.py) -
    # approve() below needs this the same way it needs _fake_httpx_response
    # for ai_layer_client, or approving pim makes a genuinely unmocked
    # network call to a real validator-agent that may not be running on the
    # test machine.
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"valid": valid, "issues": issues or [], "duration_ms": 1}
    return resp


def _fake_psm_response(artifact="Generic stage output", valid=True):
    # psm/atl/acceleo are each genuinely real now, not mock-validated like
    # pim (see cicd_platform_builder/stages/psm/agent.py etc.): each calls its
    # own real *_agent_client, a different real boundary than either
    # ai_layer_client or validator_agent_client directly, approve() needs
    # this mocked too, or approving pim (which starts psm's real run) makes
    # a genuinely unmocked network call to a real psm-agent that may not be
    # running on the test machine.
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "mode": "generation",
        "artifact": artifact,
        "prompt": {"psm_docs": "", "psm_example": "", "constraints": ""},
        "validation": {"valid": valid, "mode": "reflective", "issues": [], "duration_ms": 1, "compiled_output_kept": False},
        "rounds": 1,
    }
    return resp


def _fake_atl_response(artifact="Generic stage output", valid=True):
    # Same real boundary reasoning as _fake_psm_response above -
    # atl_agent_client.run_atl(), not validator_agent_client directly.
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "artifact": artifact,
        "prompt": {"pim_ecore": "", "psm_ecore": "", "atl_example": "", "constraints": ""},
        "validation": {"valid": valid, "issues": [], "duration_ms": 1, "compiled_output_kept": False},
        "rounds": 1,
        "prompt_version": None,
    }
    return resp


def _fake_acceleo_response(artifact="Generic stage output", valid=True):
    # Same real boundary reasoning as _fake_psm_response above -
    # acceleo_agent_client.run_acceleo(), not validator_agent_client directly.
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "artifact": artifact,
        "prompt": {"psm_ecore": "", "platform_docs": "", "acceleo_example": "", "constraints": ""},
        "validation": {"valid": valid, "issues": [], "duration_ms": 1, "compiled_output_kept": False},
        "rounds": 1,
        "prompt_version": None,
    }
    return resp


def _fake_fetch_response(pages=None, confidence=0.8):
    pages = pages or [{
        "url": "https://example.com/docs", "success": True, "status_code": 200,
        "markdown": "# Docs\nSome real content.", "links": [],
    }]
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "seed_url": "https://example.com/docs",
        "pages": pages,
        "meta": {"confidence": confidence, "pages_crawled": len(pages), "depth_reached": 1, "pending_links": []},
    }
    return resp


def _wait_for_narration(run_id: str) -> None:
    thread = chat_log.get_chat_log(run_id)._last_thread
    if thread is not None:
        thread.join(timeout=5)


def start_pipeline(platform_description="A GitLab CI platform", seed_url="https://example.com/docs"):
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        response = client.post("/start", json={"platform_description": platform_description, "seed_url": seed_url})
        ir_runs.wait_for_idle()
    return response


def approve(stage_id, agent_response_text="Generic stage output"):
    # Whichever stage this approval starts running next might be an
    # LLM-prompt one (ai_layer_client), a mock-validated one
    # (validator_agent_client), or one of the real, separate services
    # (psm_agent_client, atl_agent_client, acceleo_agent_client), all five
    # mocked here since the caller doesn't know or care which, same
    # reasoning as _fake_httpx_response's own "Generic stage output" default.
    # psm/atl/acceleo are each in _REQUIRES_MANUAL_START though, so approving
    # INTO one of them never actually triggers its own client - only
    # approving them once already started (after an explicit /rerun) does.
    with patch.object(ai_layer_client, "httpx") as mock_chat_httpx, \
            patch.object(validator_agent_client, "httpx") as mock_validate_httpx, \
            patch.object(psm_agent_client, "httpx") as mock_psm_httpx, \
            patch.object(atl_agent_client, "httpx") as mock_atl_httpx, \
            patch.object(acceleo_agent_client, "httpx") as mock_acceleo_httpx:
        mock_chat_httpx.post.return_value = _fake_httpx_response(agent_response_text)
        mock_validate_httpx.post.return_value = _fake_validate_response()
        mock_psm_httpx.post.return_value = _fake_psm_response(agent_response_text)
        mock_atl_httpx.post.return_value = _fake_atl_response(agent_response_text)
        mock_acceleo_httpx.post.return_value = _fake_acceleo_response(agent_response_text)
        response = client.post(f"/review/{stage_id}", json={"approved": True})
        ir_runs.wait_for_idle()
    return response


def _rerun_manual_start_stage(stage_id, client_module, fake_response, agent_response_text):
    """psm/atl/acceleo are each in _REQUIRES_MANUAL_START: arriving there
    advances the pipeline but does not auto-run it, so a real /rerun call
    (with that stage's own real *_agent_client boundary mocked) is what
    actually starts its first real attempt - the same explicit step
    _advance_to_psm() already does for psm, extracted here since atl and
    acceleo both need the identical shape now too."""
    with patch.object(client_module, "httpx") as mock_httpx:
        mock_httpx.post.return_value = fake_response(agent_response_text)
        response = client.post(f"/rerun/{stage_id}")
        ir_runs.wait_for_idle()
    return response


def _advance_to_psm():
    """Starts the pipeline (lands on docs) and approves docs then
    serialization then pim, landing on psm, then explicitly starts psm's
    own real run, unlike every earlier stage, arriving at psm does NOT
    auto-run it (see pipeline.py's own _REQUIRES_MANUAL_START: psm has a
    real, editable prompt constraints, so a human/caller gets a real pause to
    review or edit it before its first real attempt, the approval into psm
    only advances the pipeline and returns "advanced_pending"). Every
    endpoint test that isn't specifically about the docs/serialization/pim
    stages, or about that pause itself, builds on this instead of
    hand-rolling the docs fetch, the serialization/pim approvals, and psm's
    own manual start.

    Approving docs starts serialization's real run, which calls
    serialization_agent_client.serialize() (a separate service), needs its
    own mock, or serialization never actually completes and the next
    approval is rejected."""
    start_pipeline()
    with patch.object(serialization_agent_client, "serialize", return_value="Serialized docs"):
        approve("docs")
    approve("serialization")
    approve("pim")
    with patch.object(psm_agent_client, "httpx") as mock_psm_httpx:
        mock_psm_httpx.post.return_value = _fake_psm_response("psm output")
        response = client.post("/rerun/psm")
        ir_runs.wait_for_idle()
    return response


def _advance_to_atl(atl_artifact="atl output"):
    """Extends _advance_to_psm() one stage further: approves psm's own
    completed result, landing on atl (also in _REQUIRES_MANUAL_START), then
    explicitly starts atl's own real run via _rerun_manual_start_stage().
    atl_artifact defaults to plain placeholder text - a test that
    subsequently reaches generation's own real execution needs a real
    "create OUT : <Name> from IN : PIM;" shaped string instead (see
    stages/generation/agent.py's own output-model-name parsing), passed
    here explicitly."""
    _advance_to_psm()
    approve("psm", "ATL rules")
    return _rerun_manual_start_stage("atl", atl_agent_client, _fake_atl_response, atl_artifact)


def _advance_to_acceleo(atl_artifact="atl output"):
    """Extends _advance_to_atl() one stage further: approves atl's own
    completed result, landing on acceleo (also in _REQUIRES_MANUAL_START),
    then explicitly starts acceleo's own real run. atl_artifact is
    forwarded to _advance_to_atl() - see its own docstring."""
    _advance_to_atl(atl_artifact)
    approve("atl", "Acceleo template")
    return _rerun_manual_start_stage("acceleo", acceleo_agent_client, _fake_acceleo_response, "acceleo output")


# --- POST /start ----------------------------------------------------------------


def test_start_endpoint_schedules_docs_stage_and_returns_202():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        response = client.post(
            "/start", json={"platform_description": "A GitLab CI platform", "seed_url": "https://example.com/docs"}
        )
        ir_runs.wait_for_idle()

    assert response.status_code == 202
    assert response.json() == {"status": "started", "stage": "docs"}
    mock_httpx.post.assert_any_call(
        f"{retrieval_client.RETRIEVAL_URL}/fetch", json={"url": "https://example.com/docs"},
        timeout=retrieval_client.RETRIEVAL_TIMEOUT,
    )
    # the background run really happened, but it's still current, pending
    # review, approving/rejecting is what advances past it
    assert ir_runs.current().current_stage == "docs"


def test_start_endpoint_records_call_failed_event_on_downstream_error_not_500():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = RuntimeError("all providers exhausted")
        response = client.post(
            "/start", json={"platform_description": "A GitLab CI platform", "seed_url": "https://example.com/docs"}
        )
        ir_runs.wait_for_idle()

    # /start itself always succeeds (202), it only starts the work
    assert response.status_code == 202
    failed = [e for e in ir_runs.current().events if e["type"] == "call_failed"]
    assert len(failed) == 1
    assert "all providers exhausted" in failed[0]["data"]["error"]


def test_start_endpoint_forwards_the_chosen_model_to_the_stage_run():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        client.post(
            "/start",
            json={
                "platform_description": "A GitLab CI platform",
                "seed_url": "https://example.com/docs",
                "model": "gemini-flash",
            },
        )
        ir_runs.wait_for_idle()

    assert ir_runs.current().model == "gemini-flash"


def test_start_endpoint_forwards_docs_options_to_the_real_fetch_call():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        client.post(
            "/start",
            json={
                "platform_description": "A GitLab CI platform",
                "seed_url": "https://example.com/docs",
                "hint": "focus on syntax",
                "exclude_urls": ["https://example.com/blog"],
                "max_pages": 5,
                "max_depth": 2,
                "force_refresh": True,
            },
        )
        ir_runs.wait_for_idle()

    fetch_calls = [c for c in mock_httpx.post.call_args_list if c.args[0].endswith("/fetch")]
    assert fetch_calls[0].kwargs["json"] == {
        "url": "https://example.com/docs", "hint": "focus on syntax",
        "exclude_urls": ["https://example.com/blog"], "max_pages": 5, "max_depth": 2, "force_refresh": True,
    }


def test_start_endpoint_with_mock_skips_the_real_fetch_call():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        client.post(
            "/start",
            json={
                "platform_description": "A GitLab CI platform",
                "seed_url": "https://example.com/docs",
                "mock": True,
            },
        )
        ir_runs.wait_for_idle()

    mock_httpx.post.assert_not_called()
    events = ir_runs.current().events
    assert any("MOCKED" in (e.get("data") or {}).get("output", "") for e in events)


def test_start_endpoint_omits_model_when_none_chosen():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        client.post(
            "/start", json={"platform_description": "A GitLab CI platform", "seed_url": "https://example.com/docs"}
        )
        ir_runs.wait_for_idle()

    assert ir_runs.current().model is None


def test_start_endpoint_returns_409_while_busy():
    """cicd_platform_builder's own busy guard, not orchestrator's, start_pipeline()
    may reuse the current run in place or swap in a brand-new one (see its
    own docstring), but never while it's busy, so restarting (or
    double-clicking Start) mid-run must error, not silently kick off a
    second run against a still-executing background thread."""
    start_pipeline()
    ir_runs.current().busy = True

    response = client.post(
        "/start", json={"platform_description": "A different platform", "seed_url": "https://example.com/other"}
    )

    assert response.status_code == 409
    # the busy run's own IntegrationRun instance is untouched, nothing was reset
    assert ir_runs.current().current_stage == "docs"


def _fake_retrieval_post(url, **kwargs):
    """retrieval's /fetch and /schemas/fetch, answered by URL."""
    if url.endswith("/schemas/fetch"):
        resp = MagicMock()
        resp.json.return_value = {"url": kwargs["json"]["url"], "content": '{"type":"object"}'}
        return resp
    return _fake_fetch_response()


def _start_with_schema(**options):
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = _fake_retrieval_post
        client.post("/start", json={
            "platform_description": "A GitLab CI platform", "seed_url": "https://example.com/docs",
            "schema_url": "https://example.com/schema.json", **options,
        })
        ir_runs.wait_for_idle()
    completed = [e for e in ir_runs.current().events if e["type"] == "call_completed"]
    return completed[-1]["data"]["output"], [c.args[0] for c in mock_httpx.post.call_args_list]


def test_start_endpoint_adds_the_chosen_schema_to_the_documentation_when_asked():
    output, _ = _start_with_schema(schema_in_docs=True)

    assert ir_runs.current().last_context["schema_url"] == "https://example.com/schema.json"
    assert '{"type":"object"}' in output


def test_start_endpoint_keeps_the_schema_out_of_the_documentation_by_default():
    output, called = _start_with_schema()

    # Fetched all the same, so a schema that cannot be used fails before the crawl.
    assert any(url.endswith("/schemas/fetch") for url in called)
    assert '{"type":"object"}' not in output


def test_start_endpoint_runs_on_the_schema_alone_without_a_documentation_url():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = _fake_retrieval_post
        response = client.post("/start", json={
            "platform_description": "A GitLab CI platform", "schema_url": "https://example.com/schema.json", "crawl": False,
        })
        ir_runs.wait_for_idle()
    called = [c.args[0] for c in mock_httpx.post.call_args_list]
    completed = [e for e in ir_runs.current().events if e["type"] == "call_completed"]

    assert response.status_code == 202
    assert called and all(url.endswith("/schemas/fetch") for url in called)
    assert completed[-1]["data"]["output"].startswith("Used only the platform schema from https://example.com/schema.json")


def test_start_endpoint_refuses_a_run_with_nothing_to_document():
    response = client.post("/start", json={"platform_description": "A GitLab CI platform"})

    assert response.status_code == 422
    assert "seed_url is needed" in response.text


def test_rerun_endpoint_turns_the_crawl_off_for_the_docs_stage():
    start_pipeline(seed_url="https://example.com/docs")

    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = _fake_retrieval_post
        response = client.post("/rerun/docs", json={"overrides": {"crawl": False, "schema_url": "https://example.com/schema.json"}})
        ir_runs.wait_for_idle()
    called = [c.args[0] for c in mock_httpx.post.call_args_list]

    assert response.status_code == 202
    assert called and all(url.endswith("/schemas/fetch") for url in called)


# --- POST /schemas/find ---------------------------------------------------------------


def test_schemas_find_endpoint_returns_retrievals_candidates():
    candidates = [{"name": "gitlab-ci", "description": "", "url": "https://gitlab.com/schema.json", "source": "external"}]
    resp = MagicMock()
    resp.json.return_value = {"candidates": candidates}
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = resp
        response = client.post("/schemas/find", json={"platform_name": "GitLab CI"})

    assert response.status_code == 200
    assert response.json() == {"candidates": candidates}
    assert mock_httpx.post.call_args.kwargs["json"] == {"platform_name": "GitLab CI"}


def test_schemas_find_endpoint_passes_on_a_refusal_with_its_reason():
    refused = httpx.Response(422, json={"detail": "Not a URL."}, request=httpx.Request("POST", "http://r"))
    with patch.object(retrieval_client.httpx, "post", return_value=refused):
        response = client.post("/schemas/find", json={"platform_name": "GitLab CI", "documentation_url": "x"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Not a URL."}


def test_schemas_find_endpoint_answers_502_when_the_catalog_cannot_be_searched():
    unread = httpx.Response(502, json={"detail": "catalog down"}, request=httpx.Request("POST", "http://r"))
    with patch.object(retrieval_client.httpx, "post", return_value=unread):
        response = client.post("/schemas/find", json={"platform_name": "GitLab CI"})

    assert response.status_code == 502


# --- POST /reset -------------------------------------------------------------------


def test_reset_endpoint_discards_the_current_run():
    start_pipeline()
    assert len(ir_runs.current().events) > 0

    response = client.post("/reset")

    assert response.status_code == 200
    assert response.json() == {"status": "reset"}
    assert ir_runs.current().events == []
    assert ir_runs.current().current_stage == "docs"


def test_reset_endpoint_returns_409_while_busy():
    start_pipeline()
    ir_runs.current().busy = True

    response = client.post("/reset")

    assert response.status_code == 409
    # busy run wasn't discarded
    assert len(ir_runs.current().events) > 0


# --- POST /resume/{run_id} ----------------------------------------------------------


def test_resume_endpoint_makes_a_past_run_current_again():
    start_pipeline(platform_description="Old run")
    old_run_id = ir_runs.current_run_id()
    start_pipeline(platform_description="Current run")
    assert old_run_id != ir_runs.current_run_id()

    response = client.post(f"/resume/{old_run_id}")

    assert response.status_code == 200
    assert response.json() == {"run_id": old_run_id, "current_stage": "docs"}
    assert ir_runs.current_run_id() == old_run_id
    # the resumed run's own events are untouched, picked up exactly as they were
    assert len(ir_runs.current().events) > 0


def test_resume_endpoint_returns_404_for_an_unknown_run_id():
    response = client.post("/resume/no-such-run")

    assert response.status_code == 404


def test_resume_endpoint_returns_409_while_busy():
    start_pipeline(platform_description="Old run")
    old_run_id = ir_runs.current_run_id()
    start_pipeline(platform_description="Current run")
    ir_runs.current().busy = True

    response = client.post(f"/resume/{old_run_id}")

    assert response.status_code == 409
    assert ir_runs.current_run_id() != old_run_id


# --- POST /fork ----------------------------------------------------------------


def test_fork_endpoint_starts_a_new_run_seeded_from_an_earlier_stage():
    start_pipeline(platform_description="A GitLab CI platform")
    # docs -> serialization -> pim -> psm (paused, manual-start, not yet
    # run), same real advancement _advance_to_psm() does, without also
    # starting psm's own first attempt - forking psm should hand it a
    # clean, not-yet-run seed, matching what a human would actually fork
    # into.
    with patch.object(serialization_agent_client, "serialize", return_value="Serialized docs"):
        approve("docs")
    approve("serialization")
    approve("pim")
    source_run_id = ir_runs.current_run_id()
    source_context = dict(ir_runs.current().last_context)

    response = client.post("/fork", json={"source_run_id": source_run_id, "from_stage": "psm"})

    assert response.status_code == 200
    body = response.json()
    assert body["stage"] == "psm"
    assert body["run_id"] != source_run_id
    assert ir_runs.current_run_id() == body["run_id"]  # the new run is now current
    assert ir_runs.current().last_context == source_context  # nothing to drop for "psm" itself here
    assert ir_runs.current().busy is False  # paused, not auto-started
    # source_run itself is untouched, still there, still current-stage psm
    source_run = ir_runs.get_run(source_run_id)
    assert source_run is not None
    assert source_run.current_stage == "psm"


def test_fork_endpoint_returns_404_for_an_unknown_source_run():
    response = client.post("/fork", json={"source_run_id": "no-such-run", "from_stage": "atl"})

    assert response.status_code == 404


def test_fork_endpoint_returns_400_for_a_stage_the_source_run_never_reached():
    start_pipeline(platform_description="A GitLab CI platform")
    source_run_id = ir_runs.current_run_id()  # still at docs, nothing downstream produced yet

    response = client.post("/fork", json={"source_run_id": source_run_id, "from_stage": "atl"})

    assert response.status_code == 400


def test_fork_endpoint_returns_409_while_busy():
    start_pipeline(platform_description="A GitLab CI platform")
    approve("docs")
    approve("serialization")
    source_run_id = ir_runs.current_run_id()
    start_pipeline(platform_description="A different, current platform")
    ir_runs.current().busy = True

    response = client.post("/fork", json={"source_run_id": source_run_id, "from_stage": "psm"})

    assert response.status_code == 409


# --- GET /providers ----------------------------------------------------------------


def test_providers_endpoint_proxies_ai_layer():
    payload = [{"name": "gemini-flash", "tier": "free"}, {"name": "claude-subscription", "tier": "subscription"}]
    mock_response = MagicMock()
    mock_response.raise_for_status.return_value = None
    mock_response.json.return_value = payload

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        mock_httpx.get.return_value = mock_response
        response = client.get("/providers")

    mock_httpx.get.assert_called_once_with(f"{ai_layer_client.AI_LAYER_URL}/providers", timeout=10.0)
    assert response.status_code == 200
    assert response.json() == payload


# --- GET /stages ---------------------------------------------------------------------


def test_stages_endpoint_proxies_stage_metadata_unchanged():
    # stage_metadata() itself is faked process-wide by conftest.py's own
    # autouse fake_stage_metadata fixture (every other test in this file
    # that triggers chat/tool-schema building already relies on that same
    # fake, not a live cicd_platform_builder) - this is a proxy unit test:
    # does GET /stages forward whatever get_stage_metadata() returns,
    # unchanged, "details" field included. cicd_platform_builder's own
    # STAGE_DETAILS content is verified for real in its own test suite
    # (cicd_platform_builder/tests/stages/test_stages_registry.py).
    response = client.get("/stages")

    assert response.status_code == 200
    assert response.json() == cicd_platform_builder_client.get_stage_metadata()


# --- POST /model -------------------------------------------------------------------


def test_model_endpoint_changes_the_model_for_the_rest_of_the_run():
    response = client.post("/model", json={"model": "claude-subscription"})

    assert response.status_code == 200
    assert response.json() == {"model": "claude-subscription"}
    assert ir_runs.current().model == "claude-subscription"


def test_model_endpoint_back_to_auto_with_null():
    client.post("/model", json={"model": "claude-subscription"})

    response = client.post("/model", json={"model": None})

    assert response.json() == {"model": None}
    assert ir_runs.current().model is None


def test_model_endpoint_change_is_picked_up_by_the_next_real_stage_run():
    # acceleo, not generation: generation now actually runs the real
    # ATL/Acceleo output via execution_agent instead of summarizing it (see
    # stages/generation/agent.py) and takes no model choice at all -
    # psm/atl/acceleo each still forward context["model"] through their own
    # real *_agent_client as a real HTTP request body field, so acceleo (the
    # stage _advance_to_acceleo() already lands on) is what this actually
    # verifies now.
    _advance_to_acceleo()
    client.post("/model", json={"model": "cerebras-120b"})

    with patch.object(acceleo_agent_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_acceleo_response("Acceleo template v2")
        response = client.post("/rerun/acceleo")
        ir_runs.wait_for_idle()

    assert response.status_code == 202
    agent_calls = [c for c in mock_httpx.post.call_args_list]
    assert agent_calls
    assert all(c.kwargs["json"]["model"] == "cerebras-120b" for c in agent_calls)


# --- GET /events ------------------------------------------------------------------


def test_events_endpoint_returns_full_log_current_stage_and_busy():
    start_pipeline()
    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_httpx_response("Noted.")
        events_response = client.get("/events")
        _wait_for_narration(ir_runs.current_run_id())

    assert events_response.status_code == 200
    body = events_response.json()
    assert len(body["events"]) > 0
    assert body["current_stage"] == "docs"
    assert body["busy"] is False
    assert body["model"] is None
    assert body["is_current"] is True


def test_events_endpoint_reports_the_current_model():
    start_pipeline()
    client.post("/model", json={"model": "groq-oss-120b"})

    response = client.get("/events")

    assert response.json()["model"] == "groq-oss-120b"


def test_events_endpoint_since_index_slices_the_log():
    start_pipeline()
    full = client.get("/events").json()["events"]

    sliced = client.get(f"/events?since_index={len(full) - 1}").json()["events"]

    assert sliced == full[-1:]


def test_events_endpoint_reads_a_past_run_by_id_not_just_default():
    start_pipeline(platform_description="Old run")
    old_run_id = ir_runs.current_run_id()
    start_pipeline(platform_description="Current run")

    response = client.get(f"/events?run_id={old_run_id}")

    assert response.status_code == 200
    assert response.json()["current_stage"] == "docs"
    assert response.json()["is_current"] is False
    assert old_run_id != ir_runs.current_run_id()


def test_events_endpoint_returns_404_for_an_unknown_run_id():
    response = client.get("/events?run_id=no-such-run")

    assert response.status_code == 404


# --- GET /runs --------------------------------------------------------------------


def test_runs_endpoint_lists_history_newest_first_with_current_flag():
    start_pipeline(platform_description="First platform")
    first_id = ir_runs.current_run_id()
    start_pipeline(platform_description="Second platform")
    second_id = ir_runs.current_run_id()

    response = client.get("/runs")

    assert response.status_code == 200
    run_list = response.json()
    assert run_list[0]["run_id"] == second_id
    assert run_list[0]["is_current"] is True
    assert run_list[1]["run_id"] == first_id
    assert run_list[1]["is_current"] is False
    assert run_list[1]["platform_name"] == "First platform"


# --- POST /review/{stage_id} -------------------------------------------------------


def test_review_endpoint_approving_schedules_next_stage_and_returns_202():
    start_pipeline()

    with patch.object(serialization_agent_client, "serialize", return_value="Serialized docs"):
        response = client.post("/review/docs", json={"approved": True})
        ir_runs.wait_for_idle()

    assert response.status_code == 202
    assert response.json() == {"status": "started", "stage": "serialization"}
    # serialization ran and completed for real, but it's pending review now too
    assert ir_runs.current().current_stage == "serialization"
    assert ir_runs.current().last_completed_stage == "serialization"


def test_review_endpoint_approving_into_psm_does_not_auto_run_it():
    # psm has a real, editable prompt constraints (see pipeline.py's own
    # _REQUIRES_MANUAL_START) - approving pim advances the pipeline onto
    # psm but does not fire its real call, unlike every stage before it.
    start_pipeline()
    with patch.object(serialization_agent_client, "serialize", return_value="Serialized docs"):
        approve("docs")
    approve("serialization")

    with patch.object(psm_agent_client, "httpx") as mock_psm_httpx:
        response = client.post("/review/pim", json={"approved": True})
        ir_runs.wait_for_idle()

    assert response.status_code == 200
    assert response.json() == {"status": "advanced_pending", "stage": "psm"}
    assert ir_runs.current().current_stage == "psm"
    assert mock_psm_httpx.post.call_count == 0


def test_review_endpoint_returns_complete_status_on_last_stage_approval():
    # A real "create OUT : <Name> from IN : PIM;" shaped atl_output: unlike
    # every earlier stage this run passes through, generation's own real
    # execution actually parses it (see stages/generation/agent.py), so the
    # placeholder text every other test's own _advance_to_acceleo() call
    # gets away with would raise here instead of letting this approval's
    # own real, auto-started generation run complete successfully.
    _advance_to_acceleo(atl_artifact="create OUT : GitLabMM from IN : PIM;")

    passing = {"valid": True, "checks": [{"id": "yaml", "title": "", "status": "pass", "details": []}]}
    with patch.object(execution_agent_client, "execute_atl_from_pim", return_value="<gitlabMM:Pipeline/>"), \
            patch.object(execution_agent_client, "execute_acceleo", return_value={".gitlab-ci.yml": "stages: []\n"}), \
            patch.object(validator_agent_client, "validate_pipeline", return_value=passing):
        response = client.post("/review/acceleo", json={"approved": True})
        ir_runs.wait_for_idle()

    assert response.status_code == 202
    assert ir_runs.current().current_stage == "generation"

    # approving the last stage has no next stage to run
    final_response = client.post("/review/generation", json={"approved": True})

    assert final_response.status_code == 200
    assert final_response.json() == {"status": "complete"}


def test_review_endpoint_returns_rerun_status_with_correction_without_scheduling():
    _advance_to_psm()

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post(
            "/review/psm", json={"approved": False, "correction": "Missing artifact retention policy"}
        )

    assert response.status_code == 200
    assert response.json() == {"status": "rerun", "stage": "psm"}
    # rejecting doesn't start a stage run, no real chat()/retrieval call at all
    mock_httpx.post.assert_not_called()


def test_review_endpoint_rejects_mismatched_stage_id():
    start_pipeline()

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post("/review/atl", json={"approved": True})

    assert response.status_code == 400
    assert "atl" in response.json()["detail"]
    mock_httpx.post.assert_not_called()


def test_review_endpoint_rejects_missing_correction_when_not_approved():
    _advance_to_psm()

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post("/review/psm", json={"approved": False})

    assert response.status_code == 400
    assert "correction" in response.json()["detail"].lower()
    mock_httpx.post.assert_not_called()


def test_review_endpoint_returns_409_while_busy():
    start_pipeline()
    ir_runs.current().busy = True

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post("/review/psm", json={"approved": True})

    assert response.status_code == 409
    mock_httpx.post.assert_not_called()


# --- POST /rerun/{stage_id} ---------------------------------------------------------


def test_rerun_endpoint_schedules_current_stage_again_and_returns_202():
    _advance_to_psm()

    # psm's own real rerun calls validator_agent_client now, not
    # ai_layer_client (see cicd_platform_builder/stages/psm/agent.py).
    with patch.object(validator_agent_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_validate_response()
        response = client.post("/rerun/psm")
        ir_runs.wait_for_idle()

    assert response.status_code == 202
    assert response.json() == {"status": "started", "stage": "psm"}


def test_rerun_endpoint_accepts_overrides_for_docs_stage():
    start_pipeline(seed_url="https://example.com/wrong-docs")

    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        response = client.post("/rerun/docs", json={"overrides": {"seed_url": "https://example.com/correct-docs"}})
        ir_runs.wait_for_idle()

    assert response.status_code == 202
    fetch_calls = [c for c in mock_httpx.post.call_args_list if c.args[0].endswith("/fetch")]
    assert fetch_calls[0].kwargs["json"]["url"] == "https://example.com/correct-docs"


def test_rerun_endpoint_rejects_a_docs_only_override_key_for_psm():
    # psm recognizes its own real override ("mock"), but not a different
    # stage's shape - an override key valid elsewhere still gets rejected
    # here, not silently ignored.
    _advance_to_psm()

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post("/rerun/psm", json={"overrides": {"hint": "doesn't apply to psm"}})

    assert response.status_code == 400
    assert "hint" in response.json()["detail"]
    mock_httpx.post.assert_not_called()


def test_rerun_endpoint_with_no_body_replays_last_context():
    _advance_to_psm()

    with patch.object(validator_agent_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_validate_response()
        response = client.post("/rerun/psm")
        ir_runs.wait_for_idle()

    assert response.status_code == 202


def test_rerun_endpoint_rejects_mismatched_stage_id():
    start_pipeline()

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post("/rerun/atl")

    assert response.status_code == 400
    assert "atl" in response.json()["detail"]
    mock_httpx.post.assert_not_called()


def test_rerun_endpoint_returns_409_while_busy():
    start_pipeline()
    ir_runs.current().busy = True

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post("/rerun/psm")

    assert response.status_code == 409
    mock_httpx.post.assert_not_called()


# --- POST /message ------------------------------------------------------------------
#
# /message answers 202 at once and answers the message after the response
# has gone out (TestClient runs that background step before returning), so
# each test reads the outcome from the run's chat log, where GET /events
# serves it from. A tool that starts a stage running (rerun_stage,
# run_stage, stage_result-approve, start_pipeline) does so via
# cicd_platform_builder's own REST endpoints, so the recorded step result is
# only ever {"status": "started", ...}, never the finished stage's output.


def _chat_events() -> list[dict]:
    return chat_log.get_chat_log(ir_runs.current_run_id()).events


def _tool_steps() -> list[dict]:
    return [e["data"] for e in _chat_events() if e["type"] == "tool_called"]


def test_message_endpoint_accepts_at_once_and_records_the_dispatched_rerun_stage():
    _advance_to_psm()

    tool_calls = [{"function": {"name": "rerun_stage", "arguments": "{}"}}]
    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = [
            _fake_httpx_response(None, tool_calls=tool_calls),  # the answer's own routing call
        ]
        response = client.post("/message", json={"message": "redo the psm stage"})

    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}
    [step] = _tool_steps()
    assert step["tool"] == "rerun_stage"
    assert step["result"] == {"status": "started", "stage": "psm"}


def test_message_endpoint_answers_only_after_responding():
    """Called directly, so nothing runs the background step until the test
    does: the response comes first, the answer after it."""
    start_pipeline()
    tasks = BackgroundTasks()
    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_httpx_response("Here you go.")
        response = main.message_endpoint(main.MessageRequest(message="hello"), tasks)

        assert response == {"status": "accepted"}
        assert len(tasks.tasks) == 1
        mock_httpx.post.assert_not_called()
        assert client.get("/events").json()["replying"] is True

        asyncio.run(tasks())

    assert _chat_events()[-1]["text"] == "Here you go."
    assert client.get("/events").json()["replying"] is False


def test_a_message_that_starts_a_new_run_is_recorded_in_both_runs():
    """End to end through the real cicd_platform_builder: the answer's
    start_pipeline call replaces the finished run with a new one, which the
    UI then shows, so the message and the answer appear in both."""
    start_pipeline()
    old_run = ir_runs.current_run_id()
    arguments = '{"platform_description": "GitHub Actions", "seed_url": "https://example.com/gha"}'
    tool_calls = [{"function": {"name": "start_pipeline", "arguments": arguments}}]
    with patch.object(ai_layer_client, "httpx") as mock_httpx, patch.object(retrieval_client, "httpx") as mock_retrieval:
        mock_retrieval.post.return_value = _fake_fetch_response()
        mock_httpx.post.return_value = _fake_httpx_response(None, tool_calls=tool_calls)
        response = client.post("/message", json={"message": "start over for GitHub Actions"})
        ir_runs.wait_for_idle()

    assert response.status_code == 202
    new_run = ir_runs.current_run_id()
    assert new_run != old_run
    for run in (old_run, new_run):
        events = chat_log.get_chat_log(run).events
        assert any(e["type"] == "user_message" and e["data"]["message"] == "start over for GitHub Actions" for e in events)
        assert any(e["type"] == "tool_called" and e["data"]["tool"] == "start_pipeline" for e in events)
        assert any(e.get("text") == "Called start_pipeline." for e in events)
    assert client.get("/events").json()["replying"] is False


def test_message_endpoint_records_the_clarification_when_no_tool_called():
    start_pipeline()

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_httpx_response("Could you clarify which stage you mean?")
        response = client.post("/message", json={"message": "hello there"})

    assert response.status_code == 202
    user_turn, reply = _chat_events()[-2:]
    assert user_turn["type"] == "user_message"
    assert user_turn["data"] == {"message": "hello there"}
    assert reply["type"] == "message"
    assert reply["text"] == "Could you clarify which stage you mean?"
    assert reply["model"] == "gemini/gemini-2.5-flash"


def test_message_endpoint_records_a_failed_answer_in_the_chat_log():
    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = RuntimeError("all providers exhausted")
        response = client.post("/message", json={"message": "redo the psm stage"})

    assert response.status_code == 202
    failed = _chat_events()[-1]
    assert failed["type"] == "message_failed"
    assert failed["data"] == {"error": "all providers exhausted"}
    assert client.get("/events").json()["replying"] is False


def test_message_endpoint_returns_500_when_the_message_cannot_be_recorded():
    with patch.object(cicd_platform_builder_client, "get_status", side_effect=RuntimeError("runner down")):
        response = client.post("/message", json={"message": "hello"})

    assert response.status_code == 500
    assert response.json()["detail"] == "runner down"


def test_message_endpoint_refuses_a_second_message_while_one_is_being_answered():
    start_pipeline()
    chat_log._reply_slot.acquire()

    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        response = client.post("/message", json={"message": "and another thing"})

    assert response.status_code == 409
    assert client.get("/events").json()["replying"] is True
    assert not any(e["type"] == "user_message" for e in _chat_events())
    mock_httpx.post.assert_not_called()


def test_message_endpoint_has_no_stage_busy_guard_but_a_dispatched_mutation_still_gets_the_real_409():
    """Deliberately different from every mutating endpoint above: a message
    that doesn't need a tool (a status question, small talk) should still
    get a reply even while a stage is busy, so /message itself never 409s
    on that. A tool call that WOULD mutate state still hits
    cicd_platform_builder's real busy guard, surfaced as that step's own
    {"error": ...} result rather than blocking the whole message (see
    main.py's own comment on this endpoint)."""
    start_pipeline()
    ir_runs.current().busy = True

    tool_calls = [{"function": {"name": "rerun_stage", "arguments": "{}"}}]
    with patch.object(ai_layer_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_httpx_response(None, tool_calls=tool_calls)
        response = client.post("/message", json={"message": "redo it"})

    assert response.status_code == 202
    [step] = _tool_steps()
    assert step["tool"] == "rerun_stage"
    assert "still running" in step["result"]["error"]


# --- /publish ------------------------------------------------------------------


def test_publish_refuses_a_run_that_is_not_complete_with_the_reason():
    start_pipeline(platform_description="A GitLab CI platform")

    response = client.post("/publish", json={})

    assert response.status_code == 409
    assert "not complete" in response.json()["detail"]


def test_publish_refuses_a_page_showing_a_run_that_is_no_longer_current():
    start_pipeline(platform_description="A GitLab CI platform")

    response = client.post("/publish", json={"run_id": "0" * 32})

    assert response.status_code == 409
    assert "no longer the current run" in response.json()["detail"]


def test_publish_is_502_when_cicd_platform_builder_cannot_be_reached():
    with patch("main.cicd_platform_builder_client.publish", side_effect=httpx.ConnectError("refused")):
        response = client.post("/publish", json={})

    assert response.status_code == 502


def test_publish_defaults_show_the_runs_platform_description():
    start_pipeline(platform_description="A GitLab CI platform")

    response = client.get("/publish")

    assert response.status_code == 200
    assert response.json()["name"] == "A GitLab CI platform"


def test_docs_pdf_upload_endpoint_forwards_the_file_and_returns_the_kept_name():
    from clients import cicd_platform_builder_client

    kept = {"document_upload": "abc-manual.md", "filename": "manual.pdf", "page_count": 4}
    with patch.object(cicd_platform_builder_client, "upload_docs_pdf", return_value=kept) as upload:
        response = client.post("/docs/pdf-uploads", files={"file": ("manual.pdf", b"%PDF-1.4", "application/pdf")})
    upload.assert_called_once_with("manual.pdf", b"%PDF-1.4")
    assert response.json() == kept


def test_docs_pdf_upload_endpoint_surfaces_a_refusal_as_400():
    from clients import cicd_platform_builder_client
    from clients.cicd_platform_builder_client import CicdPlatformBuilderError

    refusal = CicdPlatformBuilderError(400, "scan.pdf: the PDF has no text to read")
    with patch.object(cicd_platform_builder_client, "upload_docs_pdf", side_effect=refusal):
        response = client.post("/docs/pdf-uploads", files={"file": ("scan.pdf", b"%PDF-", "application/pdf")})
    assert response.status_code == 400
    assert response.json()["detail"] == "scan.pdf: the PDF has no text to read"


def test_start_endpoint_forwards_document_upload_in_docs_options():
    from clients import cicd_platform_builder_client

    with patch.object(cicd_platform_builder_client, "start_pipeline", return_value={"status": "started"}) as start:
        client.post("/start", json={"platform_description": "TeamCity", "seed_url": "", "document_upload": "abc-manual.md"})
    assert start.call_args.args[3] == {"document_upload": "abc-manual.md"}


def test_rerun_endpoint_forwards_another_uploaded_pdf_for_the_docs_stage():
    from clients import cicd_platform_builder_client

    with patch.object(cicd_platform_builder_client, "rerun_stage", return_value={"status": "started"}) as rerun:
        client.post("/rerun/docs", json={"overrides": {"document_upload": "def-variables.md"}})
    rerun.assert_called_once_with("docs", {"document_upload": "def-variables.md"})


def test_settings_passes_keys_and_chain_requests_through_to_ai_layer():
    with patch.object(ai_layer_client, "settings_request", return_value=(201, {"id": "c_1"})) as passthrough:
        response = client.post("/settings/chain", json={"key_id": "k_1", "model": "groq/a"})

    passthrough.assert_called_once_with("POST", "chain", {"key_id": "k_1", "model": "groq/a"})
    assert response.status_code == 201
    assert response.json() == {"id": "c_1"}


def test_settings_keeps_ai_layers_own_error_answers():
    with patch.object(ai_layer_client, "settings_request", return_value=(422, {"detail": "The test call failed"})):
        response = client.put("/settings/chain/order", json={"entry_ids": []})

    assert response.status_code == 422
    assert response.json() == {"detail": "The test call failed"}


def test_settings_passes_an_empty_answer_on_as_empty():
    with patch.object(ai_layer_client, "settings_request", return_value=(204, None)):
        response = client.delete("/settings/keys/k_1")

    assert response.status_code == 204
    assert response.content == b""


def test_settings_refuses_paths_that_are_not_keys_or_chain():
    with patch.object(ai_layer_client, "settings_request") as passthrough:
        response = client.post("/settings/chat", json={"messages": []})

    assert response.status_code == 404
    passthrough.assert_not_called()


def test_settings_refuses_a_dot_dot_path_out_of_keys_or_chain():
    # Encoded, so the test client sends it as is; the server decodes it to "keys/../chat".
    with patch.object(ai_layer_client, "settings_request") as passthrough:
        response = client.post("/settings/keys/%2e%2e/chat", json={"messages": []})

    assert response.status_code == 404
    passthrough.assert_not_called()


def test_settings_is_502_when_ai_layer_cannot_be_reached():
    with patch.object(ai_layer_client, "settings_request", side_effect=httpx.ConnectError("down")):
        response = client.get("/settings/keys")

    assert response.status_code == 502


def test_settings_passes_the_query_string_on():
    with patch.object(ai_layer_client, "settings_request", return_value=(200, [])) as passthrough:
        response = client.get("/settings/usage?hours=168")

    passthrough.assert_called_once_with("GET", "usage?hours=168", None)
    assert response.status_code == 200
