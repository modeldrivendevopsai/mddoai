"""stages/docs/agent.py unit tests: the one real (non-placeholder) stage
agent besides serialization_agent. No real API calls —
clients/retrieval_client.httpx is mocked.

Tests verify:
  1. docs_stage() calls fetch_documentation, folds constraints into
     retrieval's own hint parameter (an explicit hint overrides them), and
     returns formatted content on success.
  2. It raises when the crawl found essentially nothing useful (low
     confidence or zero successful pages).
  3. It short-circuits to canned output without calling retrieval at all
     when ORCHESTRATOR_STUB_DOCS is set or the per-run context["mock"] flag
     is passed.
  4. The platform schema: fetched before the crawl, added as a page when
     asked (cut down to fit when too long), and the whole output when the
     crawl is off.
"""
import json
from unittest.mock import patch

import pytest

from clients import retrieval_client
from clients.agent_service_errors import AgentServiceError
from cicd_platform_builder.stages.docs import agent as docs_stage
from helpers import _fake_fetch_response


def test_docs_stage_returns_formatted_content_on_success():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response(confidence=0.75)
        result = docs_stage.docs_stage({"seed_url": "https://example.com/docs"})

    assert "Fetched 1 page(s) from https://example.com/docs, confidence 0.75" in result
    assert "Some real content." in result


def test_docs_stage_folds_constraints_into_hint():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        docs_stage.docs_stage({
            "seed_url": "https://example.com/docs",
            "constraints": {"docs": ["focus on the yaml reference", "skip tutorials"]},
        })

    sent = mock_httpx.post.call_args.kwargs["json"]
    assert sent["hint"] == "focus on the yaml reference skip tutorials"


def test_docs_stage_explicit_hint_overrides_constraints():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        docs_stage.docs_stage({
            "seed_url": "https://example.com/docs",
            "hint": "the human's exact override",
            "constraints": {"docs": ["an older, lower-priority correction"]},
        })

    sent = mock_httpx.post.call_args.kwargs["json"]
    assert sent["hint"] == "the human's exact override"


def test_docs_stage_raises_when_confidence_below_floor():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response(confidence=0.01)
        with pytest.raises(RuntimeError, match="essentially nothing useful"):
            docs_stage.docs_stage({"seed_url": "https://example.com/docs"})


def test_docs_stage_raises_when_no_pages_succeeded():
    failed_page = [{"url": "https://example.com/docs", "success": False, "status_code": 404, "markdown": "", "links": []}]
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response(pages=failed_page, confidence=0.9)
        with pytest.raises(RuntimeError, match="essentially nothing useful"):
            docs_stage.docs_stage({"seed_url": "https://example.com/docs"})


def test_docs_stage_returns_stub_output_without_calling_retrieval_when_flag_set():
    with patch.object(docs_stage, "_STUB_DOCS", True), patch.object(retrieval_client, "httpx") as mock_httpx:
        result = docs_stage.docs_stage({"seed_url": "https://example.com/docs"})

    mock_httpx.post.assert_not_called()
    assert "https://example.com/docs" in result
    assert "MOCKED" in result


def test_docs_stage_returns_stub_output_without_calling_retrieval_when_mock_context_flag_set():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        result = docs_stage.docs_stage({"seed_url": "https://example.com/docs", "mock": True})

    mock_httpx.post.assert_not_called()
    assert "https://example.com/docs" in result
    assert "MOCKED" in result


def test_docs_stage_crawls_for_real_when_mock_context_flag_is_falsy():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        docs_stage.docs_stage({"seed_url": "https://example.com/docs", "mock": False})

    mock_httpx.post.assert_called_once()


def test_docs_stage_raises_a_clear_error_on_empty_seed_url_instead_of_calling_retrieval():
    # Regression test: the run_stage tool can be called with an empty
    # context before any real run has set a seed_url via start_pipeline -
    # this used to silently reach retrieval with url="", surfacing as
    # retrieval's own generic 422 rather than a clear, actionable message.
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        with pytest.raises(ValueError, match="needs a seed_url"):
            docs_stage.docs_stage({})

    mock_httpx.post.assert_not_called()


_SCHEMA = {"url": "https://schemas.example/ci.json", "content": '{"type":"object"}'}


def _docs_with_schema(context, schema=_SCHEMA):
    with patch.object(retrieval_client, "fetch_documentation", return_value=_fake_fetch_response().json()) as crawl, \
         patch.object(retrieval_client, "fetch_schema", return_value=schema) as fetch_schema:
        result = docs_stage.docs_stage({"seed_url": "https://example.com/docs", "schema_url": "https://schemas.example/ci.json", **context})
    return result, crawl, fetch_schema


def test_docs_stage_adds_the_platform_schema_as_a_page_of_its_own_when_asked():
    result, _, fetch_schema = _docs_with_schema({"schema_in_docs": True})

    fetch_schema.assert_called_once_with("https://schemas.example/ci.json")
    assert result.startswith("Fetched 1 page(s) from https://example.com/docs, confidence 0.80. Added the platform schema from https://schemas.example/ci.json.")
    assert result.endswith('Some real content.\n\n# https://schemas.example/ci.json\n```json\n{"type":"object"}\n```')


def test_docs_stage_leaves_the_schema_out_unless_asked_but_still_checks_it_can_be_fetched():
    for context in ({}, {"schema_in_docs": False}):
        result, _, fetch_schema = _docs_with_schema(context)

        fetch_schema.assert_called_once_with("https://schemas.example/ci.json")
        assert "schema" not in result


def _schema_of_length(length: int, definitions: dict | None = None) -> dict:
    """A schema whose compact JSON is `length` characters long, padded in a
    description no cut can remove, plus `definitions` when given."""
    head = '{"description":"'
    tail = '"' + (f',"definitions":{json.dumps(definitions, separators=(",", ":"))}' if definitions else "") + "}"
    return {"url": "https://schemas.example/ci.json", "content": head + "x" * (length - len(head) - len(tail)) + tail}


# A part about as long as the limit, so leaving it out is what makes the schema fit.
_BIG_PART = {"enum": ["y" * docs_stage._SCHEMA_IN_DOCS_MAX_CHARS]}


def test_docs_stage_cuts_a_schema_over_the_limit_down_to_fit_and_says_what_it_left_out():
    schema = _schema_of_length(docs_stage._SCHEMA_IN_DOCS_MAX_CHARS + 1000, {"task": _BIG_PART, "job": {"type": "object"}})
    result, _, _ = _docs_with_schema({"schema_in_docs": True}, schema)

    assert "Added the platform schema from https://schemas.example/ci.json without task, to fit the documentation." in result
    assert '"job":{"type":"object"}' in result
    assert "y" * 100 not in result


def test_docs_stage_leaves_out_a_schema_that_cannot_be_cut_down_to_fit_and_says_so():
    result, _, _ = _docs_with_schema({"schema_in_docs": True}, _schema_of_length(docs_stage._SCHEMA_IN_DOCS_MAX_CHARS + 1))

    assert "Left out the platform schema from https://schemas.example/ci.json" in result
    assert "x" * 100 not in result


def test_docs_stage_fails_on_a_schema_it_cannot_fetch_before_crawling():
    refused = AgentServiceError(422, "https://schemas.example/ci.json answered 404.")
    with patch.object(retrieval_client, "fetch_documentation") as crawl, \
         patch.object(retrieval_client, "fetch_schema", side_effect=refused):
        with pytest.raises(AgentServiceError, match="answered 404"):
            docs_stage.docs_stage({"seed_url": "https://example.com/docs", "schema_url": "https://schemas.example/ci.json"})

    crawl.assert_not_called()


def test_docs_stage_mock_fetches_no_schema():
    with patch.object(retrieval_client, "fetch_schema") as fetch_schema:
        docs_stage.docs_stage({"seed_url": "https://example.com/docs", "schema_url": "https://schemas.example/ci.json", "mock": True})

    fetch_schema.assert_not_called()


def test_docs_stage_without_the_crawl_uses_the_schema_alone():
    for seed_url in ("", "https://example.com/docs"):
        result, crawl, fetch_schema = _docs_with_schema({"crawl": False, "seed_url": seed_url})

        crawl.assert_not_called()
        fetch_schema.assert_called_once_with("https://schemas.example/ci.json")
        assert result == (
            "Used only the platform schema from https://schemas.example/ci.json, no crawl.\n\n"
            '# https://schemas.example/ci.json\n```json\n{"type":"object"}\n```'
        )


def test_docs_stage_without_the_crawl_needs_a_schema():
    with patch.object(retrieval_client, "fetch_documentation") as crawl, \
         patch.object(retrieval_client, "fetch_schema") as fetch_schema:
        with pytest.raises(ValueError, match="crawl=false the documentation is the platform schema alone"):
            docs_stage.docs_stage({"seed_url": "https://example.com/docs", "crawl": False})

    crawl.assert_not_called()
    fetch_schema.assert_not_called()


def test_docs_stage_without_the_crawl_cuts_a_schema_over_the_limit_down_to_fit():
    schema = _schema_of_length(docs_stage._SCHEMA_IN_DOCS_MAX_CHARS + 1000, {"task": _BIG_PART})
    result, _, _ = _docs_with_schema({"crawl": False}, schema)

    assert result.startswith(
        "Used only the platform schema from https://schemas.example/ci.json without task, to fit the documentation, no crawl."
    )


def test_docs_stage_without_the_crawl_fails_on_a_schema_that_cannot_be_cut_down_to_fit():
    with pytest.raises(RuntimeError, match="cannot be the documentation"):
        _docs_with_schema({"crawl": False}, _schema_of_length(docs_stage._SCHEMA_IN_DOCS_MAX_CHARS + 1))


def test_docs_stage_mock_without_a_seed_url_still_returns_canned_output():
    with patch.object(retrieval_client, "fetch_schema") as fetch_schema:
        result = docs_stage.docs_stage({"crawl": False, "schema_url": "https://schemas.example/ci.json", "mock": True})

    fetch_schema.assert_not_called()
    assert result.startswith("[MOCKED] Skipped the real crawl of the documentation.")
