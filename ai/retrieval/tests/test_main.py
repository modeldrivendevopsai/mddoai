"""
FastAPI endpoint tests. No real crawling, no real LLM call, retrieval.fetch_documentation
and retrieval.fetch_single_page are mocked.

Tests verify:
  1. /health reports ok.
  2. /fetch calls fetch_documentation with the given url, max_pages, max_depth, force_refresh,
     and hint, returns its result.
  3. /fetch uses the defaults (DEFAULT_MAX_PAGES, DEFAULT_MAX_DEPTH, force_refresh=False,
     hint=None, model=None) when not specified.
  4. /fetch passes force_refresh=True and hint through when specified.
  5. /fetch passes model through when specified, defaulting to None (ai-layer's own
     provider chain) when omitted.
  6. /fetch converts a downstream exception into a 500.
  7. /fetch rejects a non-URL string with 422 before ever calling fetch_documentation.
  8. /fetch rejects max_pages/max_depth outside their bounds with 422 before ever calling
     fetch_documentation.
  9. /fetch/page calls fetch_single_page with the given url, force_refresh, and model, returns
     its result; defaults force_refresh to False and model to None; converts a downstream
     exception to 500; rejects a non-URL string with 422.
"""
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_fetch_returns_fetch_documentation_result():
    fake_result = {
        "seed_url": "https://docs.example.com/",
        "pages": [{"url": "https://docs.example.com/", "success": True, "status_code": 200, "markdown": "content", "links": []}],
        "meta": {"confidence": 0.5, "pages_crawled": 1, "depth_reached": 0, "pending_links": [{"href": "https://docs.example.com/x", "text": "", "title": ""}]},
    }
    with patch.object(main, "fetch_documentation", AsyncMock(return_value=fake_result)) as mock_fetch:
        response = client.post("/fetch", json={"url": "https://docs.example.com/", "max_pages": 3})
    assert response.status_code == 200
    assert response.json() == fake_result
    mock_fetch.assert_called_once_with(
        "https://docs.example.com/", max_pages=3, force_refresh=False, hint=None,
        max_depth=main.DEFAULT_MAX_DEPTH, exclude_urls=None, model=None,
    )


def test_fetch_defaults_max_pages_max_depth_and_force_refresh():
    fake_result = {"seed_url": "u", "pages": [], "meta": {"confidence": 0.0, "pages_crawled": 0, "depth_reached": None, "pending_links": []}}
    with patch.object(main, "fetch_documentation", AsyncMock(return_value=fake_result)) as mock_fetch:
        client.post("/fetch", json={"url": "https://docs.example.com/"})
    mock_fetch.assert_called_once_with(
        "https://docs.example.com/",
        max_pages=main.DEFAULT_MAX_PAGES,
        force_refresh=False,
        hint=None,
        max_depth=main.DEFAULT_MAX_DEPTH,
        exclude_urls=None,
        model=None,
    )


def test_fetch_passes_force_refresh_hint_and_exclude_urls_through():
    fake_result = {"seed_url": "u", "pages": [], "meta": {"confidence": 0.0, "pages_crawled": 0, "depth_reached": None, "pending_links": []}}
    with patch.object(main, "fetch_documentation", AsyncMock(return_value=fake_result)) as mock_fetch:
        client.post("/fetch", json={
            "url": "https://docs.example.com/",
            "force_refresh": True,
            "hint": "prioritize pages about environment variables",
            "max_depth": 8,
            "exclude_urls": ["https://docs.example.com/wrong-page"],
        })
    mock_fetch.assert_called_once_with(
        "https://docs.example.com/",
        max_pages=main.DEFAULT_MAX_PAGES,
        force_refresh=True,
        hint="prioritize pages about environment variables",
        max_depth=8,
        exclude_urls=["https://docs.example.com/wrong-page"],
        model=None,
    )


def test_fetch_passes_model_through():
    fake_result = {"seed_url": "u", "pages": [], "meta": {"confidence": 0.0, "pages_crawled": 0, "depth_reached": None, "pending_links": []}}
    with patch.object(main, "fetch_documentation", AsyncMock(return_value=fake_result)) as mock_fetch:
        client.post("/fetch", json={"url": "https://docs.example.com/", "model": "claude"})
    assert mock_fetch.call_args.kwargs["model"] == "claude"


def test_fetch_converts_exception_to_500():
    with patch.object(main, "fetch_documentation", AsyncMock(side_effect=RuntimeError("crawler exploded"))):
        response = client.post("/fetch", json={"url": "https://docs.example.com/"})
    assert response.status_code == 500
    assert "crawler exploded" not in response.json()["detail"]  # internal exception text not leaked to caller
    assert "POST /fetch" in response.json()["detail"]


def test_fetch_rejects_invalid_url():
    with patch.object(main, "fetch_documentation", AsyncMock()) as mock_fetch:
        response = client.post("/fetch", json={"url": "not a url"})
    assert response.status_code == 422
    mock_fetch.assert_not_called()


def test_fetch_rejects_max_pages_out_of_bounds():
    with patch.object(main, "fetch_documentation", AsyncMock()) as mock_fetch:
        too_high = client.post("/fetch", json={"url": "https://docs.example.com/", "max_pages": 21})
        too_low = client.post("/fetch", json={"url": "https://docs.example.com/", "max_pages": 0})
    assert too_high.status_code == 422
    assert too_low.status_code == 422
    mock_fetch.assert_not_called()


def test_fetch_rejects_max_depth_out_of_bounds():
    with patch.object(main, "fetch_documentation", AsyncMock()) as mock_fetch:
        too_high = client.post("/fetch", json={"url": "https://docs.example.com/", "max_depth": 11})
        too_low = client.post("/fetch", json={"url": "https://docs.example.com/", "max_depth": 0})
    assert too_high.status_code == 422
    assert too_low.status_code == 422
    mock_fetch.assert_not_called()


# --- /fetch/page ----------------------------------------------------------------


def test_fetch_page_returns_fetch_single_page_result():
    fake_page = {"url": "https://docs.example.com/a", "success": True, "status_code": 200, "markdown": "content", "links": []}
    with patch.object(main, "fetch_single_page", AsyncMock(return_value=fake_page)) as mock_fetch:
        response = client.post("/fetch/page", json={"url": "https://docs.example.com/a"})
    assert response.status_code == 200
    assert response.json() == fake_page
    mock_fetch.assert_called_once_with("https://docs.example.com/a", force_refresh=False, model=None)


def test_fetch_page_passes_force_refresh_through():
    fake_page = {"url": "https://docs.example.com/a", "success": True, "status_code": 200, "markdown": "c", "links": []}
    with patch.object(main, "fetch_single_page", AsyncMock(return_value=fake_page)) as mock_fetch:
        client.post("/fetch/page", json={"url": "https://docs.example.com/a", "force_refresh": True})
    mock_fetch.assert_called_once_with("https://docs.example.com/a", force_refresh=True, model=None)


def test_fetch_page_passes_model_through():
    fake_page = {"url": "https://docs.example.com/a", "success": True, "status_code": 200, "markdown": "c", "links": []}
    with patch.object(main, "fetch_single_page", AsyncMock(return_value=fake_page)) as mock_fetch:
        client.post("/fetch/page", json={"url": "https://docs.example.com/a", "model": "claude"})
    mock_fetch.assert_called_once_with("https://docs.example.com/a", force_refresh=False, model="claude")


def test_fetch_page_converts_exception_to_500():
    with patch.object(main, "fetch_single_page", AsyncMock(side_effect=RuntimeError("fetch exploded"))):
        response = client.post("/fetch/page", json={"url": "https://docs.example.com/a"})
    assert response.status_code == 500
    assert "fetch exploded" not in response.json()["detail"]  # internal exception text not leaked to caller
    assert "POST /fetch/page" in response.json()["detail"]


def test_fetch_page_rejects_invalid_url():
    with patch.object(main, "fetch_single_page", AsyncMock()) as mock_fetch:
        response = client.post("/fetch/page", json={"url": "not a url"})
    assert response.status_code == 422
    mock_fetch.assert_not_called()


# --- /convert/pdf: a real upload, read by the real reader --------------------------


def _upload(content: bytes, filename: str = "manual.pdf"):
    return client.post("/convert/pdf", files={"file": (filename, content, "application/pdf")})


def test_convert_pdf_returns_the_text():
    from tests.pdf_samples import text_pdf

    line = "artifacts: files a job keeps after it finishes, passed to later stages"
    # Four pages, enough text to pass the service's content floor.
    response = _upload(text_pdf([line] * 4))
    assert response.status_code == 200
    assert response.json()["page_count"] == 4
    assert line in response.json()["markdown"]


def test_convert_pdf_refuses_a_file_that_is_not_a_pdf_with_422():
    response = _upload(b"plain text, renamed", filename="notes.pdf")
    assert response.status_code == 422
    assert "notes.pdf" in response.json()["detail"]


def test_convert_pdf_refuses_a_pdf_with_no_text_with_422():
    from tests.pdf_samples import text_pdf

    response = _upload(text_pdf([""]))
    assert response.status_code == 422
    assert "no text" in response.json()["detail"]


def test_convert_pdf_refuses_a_file_over_the_limit_with_413():
    with patch.object(main, "MAX_PDF_BYTES", 10):
        response = _upload(b"%PDF-1.4\n" + b"x" * 100)
    assert response.status_code == 413


# --- /schemas/find and /schemas/fetch -------------------------------------------


def test_schemas_find_returns_the_candidates():
    found = [{"name": "gitlab-ci", "description": "", "url": "https://gitlab.com/ci.json", "source": "external"}]
    with patch.object(main, "find_schemas", AsyncMock(return_value=found)) as find:
        response = client.post("/schemas/find", json={"platform_name": "GitLab CI", "documentation_url": "https://docs.gitlab.com/ci/yaml/"})
    assert response.status_code == 200
    assert response.json() == {"candidates": found}
    find.assert_called_once_with("GitLab CI", "https://docs.gitlab.com/ci/yaml/")


def test_schemas_find_works_without_a_documentation_url():
    with patch.object(main, "find_schemas", AsyncMock(return_value=[])) as find:
        assert client.post("/schemas/find", json={"platform_name": "TeamCity"}).json() == {"candidates": []}
    find.assert_called_once_with("TeamCity", None)


def test_schemas_find_passes_on_a_documentation_url_that_is_not_a_url():
    with patch.object(main, "find_schemas", AsyncMock(return_value=[])) as find:
        assert client.post("/schemas/find", json={"platform_name": "GitLab CI", "documentation_url": "docs.gitlab.com"}).status_code == 200
    find.assert_called_once_with("GitLab CI", "docs.gitlab.com")


def test_schemas_find_reports_an_unreadable_catalog_as_502():
    with patch.object(main, "find_schemas", AsyncMock(side_effect=main.SchemaDownloadError("catalog answered 503."))):
        response = client.post("/schemas/find", json={"platform_name": "GitLab CI"})
    assert response.status_code == 502
    assert "catalog answered 503" in response.json()["detail"]


def test_schemas_find_rejects_an_empty_name():
    assert client.post("/schemas/find", json={"platform_name": ""}).status_code == 422


def test_schemas_fetch_returns_the_schema():
    schema = {"url": "https://schemas.example/a.json", "content": '{"type":"object"}'}
    with patch.object(main, "fetch_schema", AsyncMock(return_value=schema)) as fetch:
        response = client.post("/schemas/fetch", json={"url": "https://schemas.example/a.json"})
    assert response.status_code == 200
    assert response.json() == schema
    fetch.assert_called_once_with("https://schemas.example/a.json")


def test_schemas_fetch_reports_why_a_url_gives_no_schema_as_422():
    for error in (ValueError("https://schemas.example/a.json is not JSON."), main.SchemaDownloadError("https://schemas.example/a.json answered 404.")):
        with patch.object(main, "fetch_schema", AsyncMock(side_effect=error)):
            response = client.post("/schemas/fetch", json={"url": "https://schemas.example/a.json"})
        assert response.status_code == 422
        assert response.json()["detail"] == str(error)


def test_schemas_fetch_hides_an_unexpected_failure():
    with patch.object(main, "fetch_schema", AsyncMock(side_effect=RuntimeError("secret detail"))):
        response = client.post("/schemas/fetch", json={"url": "https://schemas.example/a.json"})
    assert response.status_code == 500
    assert "secret" not in response.text
