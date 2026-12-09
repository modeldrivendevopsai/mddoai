"""retrieval_client.py unit tests: fetch_documentation()/fetch_page() POST
to retrieval's real endpoints with the right payload shape. Mocks
httpx.post directly (the actual network boundary), not the function itself
— every consumer (cicd_platform_builder's docs_stage and its own extra
docs-extending action) has its own tests that mock these functions instead,
at their own boundary.
"""
from unittest.mock import patch

import httpx
import pytest

import retrieval_client
from clients.agent_service_errors import AgentServiceError
from helpers import _fake_fetch_response, _fake_page_response


def test_fetch_documentation_posts_url_and_omits_unset_optional_params():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        retrieval_client.fetch_documentation("https://example.com/docs")

    mock_httpx.post.assert_called_once_with(
        f"{retrieval_client.RETRIEVAL_URL}/fetch", json={"url": "https://example.com/docs"},
        timeout=retrieval_client.RETRIEVAL_TIMEOUT,
    )


def test_fetch_documentation_forwards_all_optional_params_when_given():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response()
        retrieval_client.fetch_documentation(
            "https://example.com/docs", hint="focus on syntax", exclude_urls=["https://example.com/blog"],
            max_pages=5, max_depth=2, force_refresh=True,
        )

    sent = mock_httpx.post.call_args.kwargs["json"]
    assert sent == {
        "url": "https://example.com/docs", "hint": "focus on syntax",
        "exclude_urls": ["https://example.com/blog"], "max_pages": 5, "max_depth": 2, "force_refresh": True,
    }


def test_fetch_page_posts_url_and_force_refresh():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_page_response()
        retrieval_client.fetch_page("https://example.com/docs/specific-page", force_refresh=True)

    mock_httpx.post.assert_called_once_with(
        f"{retrieval_client.RETRIEVAL_URL}/fetch/page",
        json={"url": "https://example.com/docs/specific-page", "force_refresh": True},
        timeout=retrieval_client.RETRIEVAL_TIMEOUT,
    )


def _response(status: int, payload: dict) -> httpx.Response:
    return httpx.Response(status, json=payload, request=httpx.Request("POST", "http://retrieval/x"))


def test_find_schemas_posts_the_name_and_documentation_url():
    found = [{"name": "gitlab-ci", "description": "", "url": "https://gitlab.com/ci.json", "source": "external"}]
    with patch.object(retrieval_client.httpx, "post", return_value=_response(200, {"candidates": found})) as post:
        assert retrieval_client.find_schemas("GitLab CI", "https://docs.gitlab.com/ci/yaml/") == found
    post.assert_called_once_with(
        f"{retrieval_client.RETRIEVAL_URL}/schemas/find",
        json={"platform_name": "GitLab CI", "documentation_url": "https://docs.gitlab.com/ci/yaml/"},
        timeout=retrieval_client.SCHEMA_TIMEOUT,
    )


def test_find_schemas_leaves_out_a_missing_documentation_url():
    with patch.object(retrieval_client.httpx, "post", return_value=_response(200, {"candidates": []})) as post:
        retrieval_client.find_schemas("TeamCity")
    assert post.call_args.kwargs["json"] == {"platform_name": "TeamCity"}


def test_fetch_schema_returns_the_schema():
    schema = {"url": "https://schemas.example/a.json", "content": '{"type":"object"}'}
    with patch.object(retrieval_client.httpx, "post", return_value=_response(200, schema)) as post:
        assert retrieval_client.fetch_schema("https://schemas.example/a.json") == schema
    post.assert_called_once_with(
        f"{retrieval_client.RETRIEVAL_URL}/schemas/fetch",
        json={"url": "https://schemas.example/a.json"},
        timeout=retrieval_client.SCHEMA_TIMEOUT,
    )


def test_fetch_schema_raises_retrievals_reason():
    refused = _response(422, {"detail": "https://schemas.example/a.json answered 404."})
    with patch.object(retrieval_client.httpx, "post", return_value=refused):
        with pytest.raises(AgentServiceError) as raised:
            retrieval_client.fetch_schema("https://schemas.example/a.json")
    assert raised.value.status_code == 422
    assert raised.value.detail == "https://schemas.example/a.json answered 404."
