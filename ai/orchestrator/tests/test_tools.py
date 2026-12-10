"""
tools/ package unit tests: get_tools() assembles pipeline_control.py's
generic tools and docs.py's tools into one list; stage_metadata()
caches cicd_platform_builder's real GET /stages response. No real API calls —
clients/cicd_platform_builder_client's functions are mocked.

Tests verify:
  1. load_tools() (tool_calling.py's generic filter, exercised here against
     tools.get_tools()'s real, declared shape) scopes add_page_to_docs to
     the docs stage only, while the pipeline-control tools are
     available regardless of stage.
  2. add_page_to_docs and find_schema point directly at
     cicd_platform_builder_client's own functions — no local wrapper needed here, that logic lives server-side,
     in cicd_platform_builder's own test suite.
  3. rerun_stage's own wrapper resolves the real current stage via GET
     /status first (the tool's schema takes only the docs-specific
     override fields, all optional), then calls
     cicd_platform_builder_client.rerun_stage with only the overrides the
     caller actually supplied. start_pipeline's own wrapper does the same
     override-assembly, without needing GET /status first (a fresh run
     has no "current stage" to resolve).
  4. get_tools()/stage_metadata() cache their result rather than making a
     real call on every access (see conftest.py's reset_tools_cache
     fixture, which clears this between tests).
"""
from unittest.mock import patch

import tool_calling
import tools
from clients import cicd_platform_builder_client


def test_load_tools_scopes_docs_only_tools_to_the_docs_stage():
    docs_tools = {t.name for t in tool_calling.load_tools("docs", tools.get_tools())}
    psm_tools = {t.name for t in tool_calling.load_tools("psm", tools.get_tools())}

    assert "add_page_to_docs" in docs_tools
    assert "add_page_to_docs" not in psm_tools
    # these tools have no "stages" key, available everywhere
    global_tools = {"run_stage", "rerun_stage", "stage_result", "add_constraint", "start_pipeline", "find_schema"}
    assert global_tools <= docs_tools
    assert global_tools <= psm_tools


def test_add_page_to_docs_tool_points_directly_at_the_client_function():
    docs_tool = next(t for t in tools.get_tools() if t.name == "add_page_to_docs")
    assert docs_tool.impl is cicd_platform_builder_client.add_page_to_docs


def test_find_schema_tool_points_directly_at_the_client_function():
    schema_tool = next(t for t in tools.get_tools() if t.name == "find_schema")
    assert schema_tool.impl is cicd_platform_builder_client.find_schemas
    assert schema_tool.parameters["required"] == ["platform_name"]


def test_rerun_stage_tool_resolves_the_current_stage_before_calling_the_client():
    rerun_tool = next(t for t in tools.get_tools() if t.name == "rerun_stage")
    with patch.object(cicd_platform_builder_client, "get_status", return_value={"current_stage": "atl"}):
        with patch.object(cicd_platform_builder_client, "rerun_stage", return_value={"status": "started", "stage": "atl"}) as mock_rerun:
            result = rerun_tool.impl()

    mock_rerun.assert_called_once_with("atl", {})
    assert result == {"status": "started", "stage": "atl"}


def test_rerun_stage_tool_forwards_only_the_docs_overrides_actually_supplied():
    rerun_tool = next(t for t in tools.get_tools() if t.name == "rerun_stage")
    with patch.object(cicd_platform_builder_client, "get_status", return_value={"current_stage": "docs"}):
        with patch.object(cicd_platform_builder_client, "rerun_stage", return_value={"status": "started", "stage": "docs"}) as mock_rerun:
            rerun_tool.impl(hint="focus on the yaml reference", max_pages=10)

    mock_rerun.assert_called_once_with("docs", {"hint": "focus on the yaml reference", "max_pages": 10})


def test_rerun_stage_tool_forwards_mock():
    rerun_tool = next(t for t in tools.get_tools() if t.name == "rerun_stage")
    with patch.object(cicd_platform_builder_client, "get_status", return_value={"current_stage": "docs"}):
        with patch.object(cicd_platform_builder_client, "rerun_stage", return_value={"status": "started", "stage": "docs"}) as mock_rerun:
            rerun_tool.impl(mock=True)

    mock_rerun.assert_called_once_with("docs", {"mock": True})


def test_start_pipeline_tool_forwards_model_and_docs_overrides():
    start_tool = next(t for t in tools.get_tools() if t.name == "start_pipeline")
    with patch.object(
        cicd_platform_builder_client, "start_pipeline", return_value={"status": "started", "stage": "docs"},
    ) as mock_start:
        start_tool.impl(
            platform_description="GitLab CI", seed_url="https://docs.gitlab.com/ci/", model="gemini-flash", mock=True,
        )

    mock_start.assert_called_once_with("GitLab CI", "https://docs.gitlab.com/ci/", "gemini-flash", {"mock": True})


def test_start_pipeline_tool_forwards_the_schema_choice():
    start_tool = next(t for t in tools.get_tools() if t.name == "start_pipeline")
    with patch.object(
        cicd_platform_builder_client, "start_pipeline", return_value={"status": "started", "stage": "docs"},
    ) as mock_start:
        start_tool.impl(
            platform_description="GitLab CI", seed_url="https://docs.gitlab.com/ci/",
            schema_url="https://gitlab.com/schema.json", schema_in_docs=False,
        )

    mock_start.assert_called_once_with(
        "GitLab CI", "https://docs.gitlab.com/ci/", None,
        {"schema_url": "https://gitlab.com/schema.json", "schema_in_docs": False},
    )


def test_rerun_stage_tool_forwards_the_schema_choice():
    rerun_tool = next(t for t in tools.get_tools() if t.name == "rerun_stage")
    with patch.object(cicd_platform_builder_client, "get_status", return_value={"current_stage": "docs"}):
        with patch.object(cicd_platform_builder_client, "rerun_stage", return_value={"status": "started", "stage": "docs"}) as mock_rerun:
            rerun_tool.impl(schema_url="https://gitlab.com/schema.json", schema_in_docs=True)

    mock_rerun.assert_called_once_with("docs", {"schema_url": "https://gitlab.com/schema.json", "schema_in_docs": True})


def test_start_pipeline_tool_starts_a_run_on_the_schema_alone_without_a_seed_url():
    start_tool = next(t for t in tools.get_tools() if t.name == "start_pipeline")
    assert start_tool.parameters["required"] == ["platform_description"]
    with patch.object(
        cicd_platform_builder_client, "start_pipeline", return_value={"status": "started", "stage": "docs"},
    ) as mock_start:
        start_tool.impl(platform_description="GitLab CI", schema_url="https://gitlab.com/schema.json", crawl=False)

    mock_start.assert_called_once_with(
        "GitLab CI", "", None, {"schema_url": "https://gitlab.com/schema.json", "crawl": False},
    )


def test_rerun_stage_tool_forwards_turning_the_crawl_off():
    rerun_tool = next(t for t in tools.get_tools() if t.name == "rerun_stage")
    with patch.object(cicd_platform_builder_client, "get_status", return_value={"current_stage": "docs"}):
        with patch.object(cicd_platform_builder_client, "rerun_stage", return_value={"status": "started", "stage": "docs"}) as mock_rerun:
            rerun_tool.impl(crawl=False)

    mock_rerun.assert_called_once_with("docs", {"crawl": False})


def test_rerun_stage_tool_can_switch_a_run_on_the_schema_alone_back_to_a_crawl():
    rerun_tool = next(t for t in tools.get_tools() if t.name == "rerun_stage")
    assert "seed_url" in rerun_tool.parameters["properties"]
    with patch.object(cicd_platform_builder_client, "get_status", return_value={"current_stage": "docs"}):
        with patch.object(cicd_platform_builder_client, "rerun_stage", return_value={"status": "started", "stage": "docs"}) as mock_rerun:
            rerun_tool.impl(crawl=True, seed_url="https://docs.gitlab.com/ci/")

    mock_rerun.assert_called_once_with("docs", {"crawl": True, "seed_url": "https://docs.gitlab.com/ci/"})


def test_start_pipeline_tool_omits_docs_overrides_when_none_given():
    start_tool = next(t for t in tools.get_tools() if t.name == "start_pipeline")
    with patch.object(
        cicd_platform_builder_client, "start_pipeline", return_value={"status": "started", "stage": "docs"},
    ) as mock_start:
        start_tool.impl(platform_description="GitLab CI", seed_url="https://docs.gitlab.com/ci/")

    mock_start.assert_called_once_with("GitLab CI", "https://docs.gitlab.com/ci/", None, {})


def test_get_tools_caches_across_calls():
    with patch.object(cicd_platform_builder_client, "get_stage_metadata") as mock_get_stages:
        mock_get_stages.return_value = {"stages": ["docs"], "descriptions": {"docs": "..."}}
        first = tools.get_tools()
        second = tools.get_tools()

    assert first is second
    mock_get_stages.assert_called_once()


def test_stage_metadata_caches_across_calls():
    with patch.object(cicd_platform_builder_client, "get_stage_metadata") as mock_get_stages:
        mock_get_stages.return_value = {"stages": ["docs"], "descriptions": {"docs": "..."}}
        first = tools.stage_metadata()
        second = tools.stage_metadata()

    assert first is second
    mock_get_stages.assert_called_once()


def test_publish_platform_tool_is_the_same_real_action_as_post_publish_and_works_after_the_last_stage():
    publish_tool = next(t for t in tools.get_tools() if t.name == "publish_platform")

    assert publish_tool.impl is cicd_platform_builder_client.publish
    # A completed run has no current stage; the tool must still be offered then.
    assert "publish_platform" in {t.name for t in tool_calling.load_tools(None, tools.get_tools())}
    assert publish_tool.parameters["required"] == []


def test_dispatching_publish_platform_sends_the_real_publish_request():
    published = {"id": "woodpecker-ci", "name": "Woodpecker CI", "version": "1.2.0", "output_filename": "ci.yml"}
    response = type("Response", (), {"status_code": 200, "json": lambda self: published, "raise_for_status": lambda self: None})()

    with patch("clients.cicd_platform_builder_client.httpx.request", return_value=response) as request:
        result = tool_calling.dispatch_tool(
            "publish_platform",
            {"name": "Woodpecker CI", "output_filename": "ci.yml", "version": "1.2.0"},
            tools.get_tools(),
        )

    assert result == published
    method, url = request.call_args.args
    assert (method, url) == ("POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/publish")
    assert request.call_args.kwargs["json"] == {
        "name": "Woodpecker CI", "output_filename": "ci.yml", "run_id": None, "version": "1.2.0",
    }
