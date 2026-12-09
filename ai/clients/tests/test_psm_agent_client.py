"""psm_agent_client.py unit tests: run_psm() POSTs to psm_agent's real /psm
and returns its parsed JSON response as a plain dict, unmodified. Mocks
httpx.post directly (the real network boundary), matching
test_validator_agent_client.py's own pattern. Not a full behavioral suite
for run_psm() (this module had none before), just real coverage for the
stage/attempt fields it forwards for compiled-output nesting - see
cicd_platform_builder/stages/psm/agent.py's own reserve_attempt() call.
"""
from unittest.mock import MagicMock, patch

import pytest

import psm_agent_client
from clients.agent_service_errors import AgentServiceError
from helpers import _fake_httpx_response_raw


def _fake_result(mode="generation", artifact="<ecore/>"):
    return {"mode": mode, "artifact": artifact}


def _fake_error_response(status_code, detail):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = {"detail": detail}
    resp.text = detail
    return resp


def test_run_psm_posts_the_real_payload_shape():
    with patch("psm_agent_client.httpx.post", return_value=_fake_httpx_response_raw(_fake_result())) as mock_post:
        response = psm_agent_client.run_psm("GitLab CI", "<pim/>", "docs")

    mock_post.assert_called_once_with(
        f"{psm_agent_client.PSM_AGENT_URL}/psm",
        json={
            "platform_description": "GitLab CI", "pim_artifact": "<pim/>", "platform_docs": "docs",
            "constraints": None, "model": None, "run_id": None, "stage": None, "attempt": None,
            "mock": False,
        },
        timeout=psm_agent_client.PSM_TIMEOUT,
    )
    assert response == _fake_result()


def test_run_psm_forwards_stage_and_attempt_for_compiled_output_nesting():
    with patch("psm_agent_client.httpx.post", return_value=_fake_httpx_response_raw(_fake_result())) as mock_post:
        psm_agent_client.run_psm(
            "GitLab CI", "<pim/>", "docs", run_id="run-123", stage="psm", attempt="attempt_1",
        )

    assert mock_post.call_args.kwargs["json"]["stage"] == "psm"
    assert mock_post.call_args.kwargs["json"]["attempt"] == "attempt_1"


def test_run_psm_forwards_mock():
    with patch("psm_agent_client.httpx.post", return_value=_fake_httpx_response_raw(_fake_result())) as mock_post:
        psm_agent_client.run_psm("GitLab CI", "<pim/>", "docs", mock=True)

    assert mock_post.call_args.kwargs["json"]["mock"] is True


# --- prompt-constraints wrappers: every one is a thin httpx.request() call, ------
# mocked directly at that one real network boundary, matching run_psm()'s
# own convention above.


def test_get_prompt_constraints_hits_the_real_endpoint():
    config = {"system_prompt": "x", "attachments": []}
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw(config)) as mock_request:
        result = psm_agent_client.get_prompt_constraints("generation")

    mock_request.assert_called_once_with(
        "GET", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT,
    )
    assert result == config


def test_save_prompt_constraints_puts_the_real_body():
    config = {"system_prompt": "x", "attachments": []}
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({**config, "_version": "v1"})) as mock_request:
        result = psm_agent_client.save_prompt_constraints("generation", config)

    mock_request.assert_called_once_with(
        "PUT", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT, json=config,
    )
    assert result["_version"] == "v1"


def test_get_prompt_constraints_history():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"versions": ["v1", "v2"]})):
        result = psm_agent_client.get_prompt_constraints_history("generation")

    assert result == ["v1", "v2"]


def test_diff_prompt_constraints_versions_sends_both_versions_as_query_params():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt_changed": False})) as mock_request:
        psm_agent_client.diff_prompt_constraints_versions("generation", "v1", "v2")

    assert mock_request.call_args.kwargs["params"] == {"a": "v1", "b": "v2"}


def test_restore_prompt_constraints_version():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "restored"})) as mock_request:
        result = psm_agent_client.restore_prompt_constraints_version("generation", "v1")

    mock_request.assert_called_once_with(
        "POST", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation/restore/v1",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT,
    )
    assert result["system_prompt"] == "restored"


def test_restore_prompt_constraints_version_with_the_shipped_default_is_revert():
    # "Revert to default" is not a separate client function or endpoint any
    # more - restoring generation_toolkit.prompt_constraints.history's own
    # SHIPPED_DEFAULT_VERSION sentinel through this same restore call IS
    # reverting to default (see history.py's own docstring).
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "shipped"})) as mock_request:
        psm_agent_client.restore_prompt_constraints_version("generation", "shipped")

    mock_request.assert_called_once_with(
        "POST", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation/restore/shipped",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT,
    )


def test_check_prompt_constraints_references():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"broken": [{"id": "a"}]})):
        result = psm_agent_client.check_prompt_constraints_references("generation")

    assert result == [{"id": "a"}]


def test_preview_prompt_constraints():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "x", "user_content": "y"})) as mock_request:
        result = psm_agent_client.preview_prompt_constraints("generation")

    mock_request.assert_called_once_with(
        "POST", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation/preview",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT, json=None,
    )
    assert result == {"system_prompt": "x", "user_content": "y"}


def test_preview_prompt_constraints_forwards_a_given_draft():
    draft = {"attachments": [], "learned_constraints": []}
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"system_prompt": "x", "user_content": "y"})) as mock_request:
        result = psm_agent_client.preview_prompt_constraints("generation", draft)

    mock_request.assert_called_once_with(
        "POST", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation/preview",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT, json=draft,
    )
    assert result == {"system_prompt": "x", "user_content": "y"}


def test_add_learned_constraints_posts_the_real_body():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": ["x"]})) as mock_request:
        result = psm_agent_client.add_learned_constraints("generation", ["x"])

    mock_request.assert_called_once_with(
        "POST", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation/learned-constraints",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT, json={"constraints": ["x"]},
    )
    assert result == {"learned_constraints": ["x"]}


def test_remove_learned_constraint_deletes_with_the_real_body():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"learned_constraints": []})) as mock_request:
        result = psm_agent_client.remove_learned_constraint("generation", "x")

    mock_request.assert_called_once_with(
        "DELETE", f"{psm_agent_client.PSM_AGENT_URL}/prompt-constraints/generation/learned-constraints",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT, json={"constraint": "x"},
    )
    assert result == {"learned_constraints": []}


def test_list_available_files():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"files": ["a.ecore"]})) as mock_request:
        result = psm_agent_client.list_available_files()

    mock_request.assert_called_once_with(
        "GET", f"{psm_agent_client.PSM_AGENT_URL}/available-files",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT,
    )
    assert result == ["a.ecore"]


def test_resolve_psm_mode_sends_platform_description_as_a_query_param():
    with patch("psm_agent_client.httpx.request", return_value=_fake_httpx_response_raw({"mode": "generation", "metamodel_path": None})) as mock_request:
        result = psm_agent_client.resolve_psm_mode("A brand new platform")

    mock_request.assert_called_once_with(
        "GET", f"{psm_agent_client.PSM_AGENT_URL}/resolve-mode",
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT, params={"platform_description": "A brand new platform"},
    )
    assert result == {"mode": "generation", "metamodel_path": None}


def test_upload_attachment_file_posts_the_real_multipart_body():
    with patch("psm_agent_client.httpx.post", return_value=_fake_httpx_response_raw({"path": "abc123-model.ecore"})) as mock_post:
        result = psm_agent_client.upload_attachment_file("model.ecore", b"<ecore/>")

    mock_post.assert_called_once_with(
        f"{psm_agent_client.PSM_AGENT_URL}/attachment-uploads",
        files={"file": ("model.ecore", b"<ecore/>")},
        timeout=psm_agent_client.PSM_CONFIG_TIMEOUT,
    )
    assert result == "abc123-model.ecore"


def test_upload_attachment_file_raises_agent_service_error_for_a_real_upload_error():
    with patch(
        "psm_agent_client.httpx.post",
        return_value=_fake_error_response(400, "unsupported attachment type"),
    ):
        with pytest.raises(AgentServiceError) as exc_info:
            psm_agent_client.upload_attachment_file("model.ecore", b"<ecore/>")

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "unsupported attachment type"
