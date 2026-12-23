"""cicd_platform_builder_client.py unit tests: focused on the newly added
attempt-introspection and psm prompt-constraints pass-throughs (this module had
no test file before). Every real business-error/timeout mechanism these
share (_request()) is exercised already via the shape shown here; this
doesn't re-test CicdPlatformBuilderError itself, only that each new function
hits the real endpoint path with the real payload/params.

Mocks httpx.request directly (the real network boundary), matching
test_psm_agent_client.py's own pattern.
"""
from unittest.mock import patch

import cicd_platform_builder_client
from helpers import _fake_httpx_response_raw


def test_get_run_manifest_hits_the_real_endpoint():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"attempts": [{"stage": "psm"}]})) as mock_request:
        result = cicd_platform_builder_client.get_run_manifest("run-1")

    mock_request.assert_called_once_with(
        "GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/runs/run-1/manifest", timeout=10.0,
    )
    assert result == [{"stage": "psm"}]


def test_get_run_evolution_hits_the_real_endpoint():
    summary = {"run_id": "run-1", "forked_from": None, "stages": []}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw(summary)) as mock_request:
        result = cicd_platform_builder_client.get_run_evolution("run-1")

    mock_request.assert_called_once_with(
        "GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/runs/run-1/evolution", timeout=10.0,
    )
    assert result == summary


def test_get_attempt_hits_the_real_endpoint():
    attempt = {"artifact": {"filename": "psm.ecore", "content": "<ecore/>"}, "result": {"valid": True}}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw(attempt)) as mock_request:
        result = cicd_platform_builder_client.get_attempt("run-1", "psm", "attempt_1")

    mock_request.assert_called_once_with(
        "GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/runs/run-1/psm/attempt_1", timeout=10.0,
    )
    assert result == attempt


def test_get_psm_prompt_constraints_hits_the_real_endpoint():
    config = {"system_prompt": "x", "attachments": []}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw(config)) as mock_request:
        result = cicd_platform_builder_client.get_psm_prompt_constraints("generation")

    mock_request.assert_called_once_with(
        "GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation",
        timeout=10.0,
    )
    assert result == config


def test_save_psm_prompt_constraints_puts_the_real_body():
    config = {"system_prompt": "x", "attachments": []}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({**config, "_version": "v1"})) as mock_request:
        result = cicd_platform_builder_client.save_psm_prompt_constraints("generation", config)

    mock_request.assert_called_once_with(
        "PUT", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation",
        timeout=10.0, json=config,
    )
    assert result["_version"] == "v1"


def test_get_psm_prompt_constraints_history():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"versions": ["v1", "v2"]})):
        result = cicd_platform_builder_client.get_psm_prompt_constraints_history("generation")

    assert result == ["v1", "v2"]


def test_diff_psm_prompt_constraints_versions_sends_query_params():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt_changed": False})) as mock_request:
        cicd_platform_builder_client.diff_psm_prompt_constraints_versions("generation", "v1", "v2")

    assert mock_request.call_args.kwargs["params"] == {"a": "v1", "b": "v2"}


def test_restore_psm_prompt_constraints_version():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "restored"})) as mock_request:
        result = cicd_platform_builder_client.restore_psm_prompt_constraints_version("generation", "v1")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation/restore/v1",
        timeout=10.0,
    )
    assert result["system_prompt"] == "restored"


def test_restore_psm_prompt_constraints_version_with_the_shipped_default_is_revert():
    # "Revert to default" is not a separate client function or endpoint any
    # more - restoring generation_toolkit.prompt_constraints.history's own
    # SHIPPED_DEFAULT_VERSION sentinel through this same restore call IS
    # reverting to default (see history.py's own docstring).
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "shipped"})) as mock_request:
        cicd_platform_builder_client.restore_psm_prompt_constraints_version("generation", "shipped")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation/restore/shipped",
        timeout=10.0,
    )


def test_check_psm_prompt_constraints_references():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"broken": [{"id": "a"}]})):
        result = cicd_platform_builder_client.check_psm_prompt_constraints_references("generation")

    assert result == [{"id": "a"}]


def test_preview_psm_prompt_constraints():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "x", "user_content": "y"})) as mock_request:
        result = cicd_platform_builder_client.preview_psm_prompt_constraints("generation")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation/preview",
        timeout=10.0, json=None,
    )
    assert result == {"system_prompt": "x", "user_content": "y"}


def test_preview_psm_prompt_constraints_forwards_a_given_draft():
    draft = {"attachments": [], "learned_constraints": []}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "x", "user_content": "y"})) as mock_request:
        result = cicd_platform_builder_client.preview_psm_prompt_constraints("generation", draft)

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation/preview",
        timeout=10.0, json=draft,
    )
    assert result == {"system_prompt": "x", "user_content": "y"}


def test_add_psm_learned_constraints_posts_the_real_body():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": ["x"]})) as mock_request:
        result = cicd_platform_builder_client.add_psm_learned_constraints("generation", ["x"])

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation/learned-constraints",
        timeout=10.0, json={"constraints": ["x"]},
    )
    assert result == {"learned_constraints": ["x"]}


def test_remove_psm_learned_constraint_deletes_with_the_real_body():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": []})) as mock_request:
        result = cicd_platform_builder_client.remove_psm_learned_constraint("generation", "x")

    mock_request.assert_called_once_with(
        "DELETE", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation/learned-constraints",
        timeout=10.0, json={"constraint": "x"},
    )
    assert result == {"learned_constraints": []}


def test_reorder_psm_learned_constraints_puts_the_real_body():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": ["b", "a"]})) as mock_request:
        result = cicd_platform_builder_client.reorder_psm_learned_constraints("generation", ["b", "a"])

    mock_request.assert_called_once_with(
        "PUT", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/prompt-constraints/generation/learned-constraints/reorder",
        timeout=10.0, json={"constraints": ["b", "a"]},
    )
    assert result == {"learned_constraints": ["b", "a"]}


def test_list_psm_available_files():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"files": ["a.ecore"]})):
        result = cicd_platform_builder_client.list_psm_available_files()

    assert result == ["a.ecore"]


def test_promote_psm_constraints_posts_the_real_body():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": ["x"]})) as mock_request:
        result = cicd_platform_builder_client.promote_psm_constraints(["x"])

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/promote-constraints",
        timeout=10.0, json={"constraints": ["x"]},
    )
    assert result == {"learned_constraints": ["x"]}


def test_resolve_psm_mode_sends_platform_description_as_a_query_param():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"mode": "generation", "metamodel_path": None})) as mock_request:
        result = cicd_platform_builder_client.resolve_psm_mode("A brand new platform")

    mock_request.assert_called_once_with(
        "GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/resolve-mode",
        timeout=10.0, params={"platform_description": "A brand new platform"},
    )
    assert result == {"mode": "generation", "metamodel_path": None}


def test_upload_psm_attachment_file_posts_the_real_multipart_body():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"path": "abc123-model.ecore"})) as mock_request:
        result = cicd_platform_builder_client.upload_psm_attachment_file("model.ecore", b"<ecore/>")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/psm/attachment-uploads",
        timeout=10.0, files={"file": ("model.ecore", b"<ecore/>")},
    )
    assert result == "abc123-model.ecore"


# --- atl/acceleo prompt-constraints pass-throughs - same shape as psm's own -----
# above, each hitting its own /atl or /acceleo prefix instead.


def test_get_atl_prompt_constraints_hits_the_real_endpoint():
    config = {"attachments": []}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw(config)) as mock_request:
        result = cicd_platform_builder_client.get_atl_prompt_constraints("generation")

    mock_request.assert_called_once_with(
        "GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/atl/prompt-constraints/generation",
        timeout=10.0,
    )
    assert result == config


def test_upload_atl_attachment_file_posts_the_real_multipart_body():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"path": "abc123-model.atl"})) as mock_request:
        result = cicd_platform_builder_client.upload_atl_attachment_file("model.atl", b"module m;")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/atl/attachment-uploads",
        timeout=10.0, files={"file": ("model.atl", b"module m;")},
    )
    assert result == "abc123-model.atl"


def test_promote_atl_constraints_hits_the_real_endpoint():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": ["x"]})) as mock_request:
        result = cicd_platform_builder_client.promote_atl_constraints(["x"])

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/atl/promote-constraints",
        timeout=10.0, json={"constraints": ["x"]},
    )
    assert result == {"learned_constraints": ["x"]}


def test_get_acceleo_prompt_constraints_hits_the_real_endpoint():
    config = {"attachments": []}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw(config)) as mock_request:
        result = cicd_platform_builder_client.get_acceleo_prompt_constraints("generation")

    mock_request.assert_called_once_with(
        "GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/acceleo/prompt-constraints/generation",
        timeout=10.0,
    )
    assert result == config


def test_upload_acceleo_attachment_file_posts_the_real_multipart_body():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"path": "abc123-model.mtl"})) as mock_request:
        result = cicd_platform_builder_client.upload_acceleo_attachment_file("model.mtl", b"[module m('x')]")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/acceleo/attachment-uploads",
        timeout=10.0, files={"file": ("model.mtl", b"[module m('x')]")},
    )
    assert result == "abc123-model.mtl"


def test_promote_acceleo_constraints_hits_the_real_endpoint():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": ["x"]})) as mock_request:
        result = cicd_platform_builder_client.promote_acceleo_constraints(["x"])

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/acceleo/promote-constraints",
        timeout=10.0, json={"constraints": ["x"]},
    )
    assert result == {"learned_constraints": ["x"]}


def test_publish_posts_the_name_and_output_file_and_returns_the_published_version():
    published = {"id": "woodpecker-ci", "name": "Woodpecker CI", "version": "1.2.0", "output_filename": "ci.yml"}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw(published)) as mock_request:
        result = cicd_platform_builder_client.publish("Woodpecker CI", "ci.yml", "run1", "1.2.0")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/publish",
        timeout=cicd_platform_builder_client.PUBLISH_TIMEOUT,
        json={"name": "Woodpecker CI", "output_filename": "ci.yml", "run_id": "run1", "version": "1.2.0"},
    )
    assert result == published


def test_publish_waits_longer_than_cicd_platform_builder_waits_on_the_journal():
    from clients import journal_client

    assert cicd_platform_builder_client.PUBLISH_TIMEOUT > journal_client.PUBLISH_TIMEOUT


def test_get_publish_defaults_hits_the_real_endpoint():
    with patch("cicd_platform_builder_client.httpx.request",
               return_value=_fake_httpx_response_raw({"name": "X", "output_filename": "x.yml"})) as mock_request:
        assert cicd_platform_builder_client.get_publish_defaults() == {"name": "X", "output_filename": "x.yml"}

    mock_request.assert_called_once_with("GET", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/publish", timeout=10.0)


def test_find_schemas_posts_the_name_and_documentation_url():
    found = {"candidates": [{"name": "gitlab-ci", "description": "", "url": "https://gitlab.com/ci.json", "source": "external"}]}
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw(found)) as mock_request:
        result = cicd_platform_builder_client.find_schemas("GitLab CI", "https://docs.gitlab.com/ci/yaml/")

    mock_request.assert_called_once_with(
        "POST", f"{cicd_platform_builder_client.CICD_PLATFORM_BUILDER_URL}/docs/schemas/find",
        timeout=cicd_platform_builder_client.SCHEMA_FIND_TIMEOUT,
        json={"platform_name": "GitLab CI", "documentation_url": "https://docs.gitlab.com/ci/yaml/"},
    )
    assert result == found


def test_find_schemas_leaves_out_a_missing_documentation_url():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"candidates": []})) as mock_request:
        cicd_platform_builder_client.find_schemas("TeamCity")

    assert mock_request.call_args.kwargs["json"] == {"platform_name": "TeamCity"}


def test_start_pipeline_without_a_seed_url_sends_an_empty_one():
    with patch("cicd_platform_builder_client.httpx.request", return_value=_fake_httpx_response_raw({"status": "started"})) as mock_request:
        cicd_platform_builder_client.start_pipeline("GitLab CI", docs_options={"schema_url": "https://gitlab.com/schema.json", "crawl": False})

    assert mock_request.call_args.kwargs["json"] == {
        "platform_description": "GitLab CI", "seed_url": "", "model": None,
        "schema_url": "https://gitlab.com/schema.json", "crawl": False,
    }
