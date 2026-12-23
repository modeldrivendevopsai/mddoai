"""routes/docs.py unit tests: extend_endpoint(), called directly as a plain
function (no TestClient needed for this). No real API calls —
clients/retrieval_client.httpx is mocked.

Tests verify:
  1. 409 if a stage is already busy, before even attempting the fetch.
  2. busy is held (True) for the real fetch + append itself, not just the
     initial check, and always cleared afterward even on failure — the
     real race this endpoint's own docstring explains it guards against
     (a concurrent stage run mutating last_output at the same time).
  3. ValueError/RuntimeError from extend_with_page() map to 400 with the
     real message preserved.
"""
from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from clients import retrieval_client
from clients.agent_service_errors import AgentServiceError
from cicd_platform_builder import main, pipeline, runs
from cicd_platform_builder.routes.docs import ExtendRequest, SchemaFindRequest, extend_endpoint, find_schemas_endpoint
from helpers import _fake_page_response, _fast_forward_to_generation


@pytest.fixture(autouse=True)
def _reset_default_run():
    original = runs._default
    yield
    runs._default = original
    runs._runs.clear()
    runs._runs[original.run_id] = original


def test_extend_endpoint_rejects_when_already_busy():
    runs._default = pipeline.IntegrationRun()
    runs.current().busy = True

    with pytest.raises(HTTPException) as exc_info:
        extend_endpoint(ExtendRequest(url="https://example.com/docs"))

    assert exc_info.value.status_code == 409


def test_extend_endpoint_holds_busy_during_the_real_fetch_and_clears_it_after():
    runs._default = pipeline.IntegrationRun()
    run = runs.current()
    busy_during_fetch = None

    def _capture_busy_then_fetch(*args, **kwargs):
        nonlocal busy_during_fetch
        busy_during_fetch = run.busy
        return _fake_page_response()

    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = _capture_busy_then_fetch
        extend_endpoint(ExtendRequest(url="https://example.com/docs"))

    assert busy_during_fetch is True
    assert run.busy is False


def test_extend_endpoint_clears_busy_even_when_the_fetch_fails():
    runs._default = pipeline.IntegrationRun()
    run = runs.current()

    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_page_response(success=False)
        with pytest.raises(HTTPException) as exc_info:
            extend_endpoint(ExtendRequest(url="https://example.com/docs"))

    assert exc_info.value.status_code == 400
    assert "failed" in exc_info.value.detail
    assert run.busy is False


def test_extend_endpoint_maps_wrong_stage_to_400():
    runs._default = pipeline.IntegrationRun()
    _fast_forward_to_generation(runs.current())

    with pytest.raises(HTTPException) as exc_info:
        extend_endpoint(ExtendRequest(url="https://example.com/docs"))

    assert exc_info.value.status_code == 400
    assert "docs" in exc_info.value.detail


# --- /docs/pdf-uploads, through the real app and the real journal ----------------


def test_pdf_upload_endpoint_returns_the_name_to_start_a_run_with():
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from cicd_platform_builder.main import app

    converted = MagicMock()
    converted.json.return_value = {"markdown": "stages\nThe order jobs run in.", "page_count": 2, "total_pages": 2}
    converted.raise_for_status.return_value = None
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = converted
        response = TestClient(app).post(
            "/docs/pdf-uploads", files={"file": ("manual.pdf", b"%PDF-1.4", "application/pdf")}
        )
    assert response.status_code == 200
    assert response.json()["filename"] == "manual.pdf"
    assert response.json()["page_count"] == 2
    assert response.json()["document_upload"].endswith("-manual.md")


def test_pdf_upload_endpoint_turns_a_refusal_into_400_with_the_reason():
    import httpx
    from fastapi.testclient import TestClient

    from cicd_platform_builder.main import app

    refused = httpx.Response(
        422, json={"detail": "notes.pdf: the file is not a PDF"},
        request=httpx.Request("POST", "http://retrieval/convert/pdf"),
    )
    with patch.object(retrieval_client.httpx, "post", return_value=refused):
        response = TestClient(app).post("/docs/pdf-uploads", files={"file": ("notes.pdf", b"text", "text/plain")})
    assert response.status_code == 400
    assert response.json()["detail"] == "notes.pdf: the file is not a PDF"


def test_pdf_upload_endpoint_turns_text_too_large_to_keep_into_400():
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    from clients import journal_client
    from clients.agent_service_errors import AgentServiceError
    from cicd_platform_builder.main import app

    converted = MagicMock()
    converted.json.return_value = {"markdown": "x" * 100, "page_count": 1, "total_pages": 1}
    with patch.object(retrieval_client, "httpx") as mock_httpx, patch.object(
        journal_client, "save_upload", side_effect=AgentServiceError(413, "too large")
    ):
        mock_httpx.post.return_value = converted
        response = TestClient(app).post("/docs/pdf-uploads", files={"file": ("big.pdf", b"%PDF-", "application/pdf")})
    assert response.status_code == 400
    assert "more text than can be kept" in response.json()["detail"]


def test_pdf_upload_endpoint_turns_a_slow_read_into_504():
    import httpx
    from fastapi.testclient import TestClient

    from cicd_platform_builder.main import app

    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.side_effect = httpx.ReadTimeout("slow")
        response = TestClient(app).post("/docs/pdf-uploads", files={"file": ("long.pdf", b"%PDF-", "application/pdf")})
    assert response.status_code == 504
    assert "took too long" in response.json()["detail"]


# --- POST /docs/schemas/find ----------------------------------------------------


def test_find_schemas_endpoint_returns_retrievals_candidates():
    found = [{"name": "gitlab-ci", "description": "", "url": "https://gitlab.com/ci.json", "source": "external"}]
    with patch.object(retrieval_client, "find_schemas", return_value=found) as find:
        response = find_schemas_endpoint(SchemaFindRequest(platform_name="GitLab CI", documentation_url="https://docs.gitlab.com/ci/yaml/"))

    assert response == {"candidates": found}
    find.assert_called_once_with("GitLab CI", "https://docs.gitlab.com/ci/yaml/")


def test_find_schemas_endpoint_reports_an_unsearchable_catalog_as_502():
    with patch.object(retrieval_client, "find_schemas", side_effect=httpx.ConnectError("down")):
        with pytest.raises(HTTPException) as exc_info:
            find_schemas_endpoint(SchemaFindRequest(platform_name="GitLab CI"))

    assert exc_info.value.status_code == 502


def test_find_schemas_endpoint_passes_on_retrievals_refusal_as_400():
    refused = AgentServiceError(422, "documentation_url: Input should be a valid URL")
    with patch.object(retrieval_client, "find_schemas", side_effect=refused):
        response = TestClient(main.app).post("/docs/schemas/find", json={"platform_name": "GitLab", "documentation_url": "docs"})

    assert response.status_code == 400
    assert response.json() == {"detail": "documentation_url: Input should be a valid URL"}
