"""acceleo_agent_client.py unit tests: run_acceleo() POSTs to acceleo_agent's
real /generate and returns its parsed JSON response as a plain dict,
unmodified. Mocks httpx.post/httpx.request directly (the real network
boundary), matching test_psm_agent_client.py's own pattern. Not a full
behavioral suite for every prompt-constraints wrapper (each is an identical
one-line httpx.request call, already exhaustively proven correct by
psm_agent_client's own tests) - just real coverage for run_acceleo()'s own
payload shape and one representative config wrapper plus the real upload
call.
"""
from unittest.mock import MagicMock, patch

import pytest

import acceleo_agent_client
from clients.agent_service_errors import AgentServiceError
from helpers import _fake_httpx_response_raw


def _fake_result(artifact="[module m('x')]"):
    return {"artifact": artifact, "prompt": {}, "validation": {"valid": True}, "rounds": 1}


def _fake_error_response(status_code, detail):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = {"detail": detail}
    resp.text = detail
    return resp


def test_run_acceleo_posts_the_real_payload_shape():
    with patch("acceleo_agent_client.httpx.post", return_value=_fake_httpx_response_raw(_fake_result())) as mock_post:
        response = acceleo_agent_client.run_acceleo("<psm/>", "docs")

    mock_post.assert_called_once_with(
        f"{acceleo_agent_client.ACCELEO_AGENT_URL}/generate",
        json={
            "psm_artifact": "<psm/>", "platform_docs": "docs", "atl_artifact": None,
            "constraints": None, "model": None, "run_id": None, "stage": None, "attempt": None,
            "mock": False,
        },
        timeout=acceleo_agent_client.ACCELEO_TIMEOUT,
    )
    assert response == _fake_result()


def test_run_acceleo_forwards_stage_and_attempt_for_compiled_output_nesting():
    with patch("acceleo_agent_client.httpx.post", return_value=_fake_httpx_response_raw(_fake_result())) as mock_post:
        acceleo_agent_client.run_acceleo("<psm/>", "docs", run_id="run-123", stage="acceleo", attempt="attempt_1")

    assert mock_post.call_args.kwargs["json"]["stage"] == "acceleo"
    assert mock_post.call_args.kwargs["json"]["attempt"] == "attempt_1"


def test_run_acceleo_forwards_this_runs_own_already_generated_atl():
    with patch("acceleo_agent_client.httpx.post", return_value=_fake_httpx_response_raw(_fake_result())) as mock_post:
        acceleo_agent_client.run_acceleo("<psm/>", "docs", atl_artifact="module M; ...")

    assert mock_post.call_args.kwargs["json"]["atl_artifact"] == "module M; ..."


def test_run_acceleo_forwards_mock():
    with patch("acceleo_agent_client.httpx.post", return_value=_fake_httpx_response_raw(_fake_result())) as mock_post:
        acceleo_agent_client.run_acceleo("<psm/>", "docs", mock=True)

    assert mock_post.call_args.kwargs["json"]["mock"] is True


def test_get_prompt_constraints_hits_the_real_endpoint():
    config = {"attachments": []}
    with patch("acceleo_agent_client.httpx.request", return_value=_fake_httpx_response_raw(config)) as mock_request:
        result = acceleo_agent_client.get_prompt_constraints("generation")

    mock_request.assert_called_once_with(
        "GET", f"{acceleo_agent_client.ACCELEO_AGENT_URL}/prompt-constraints/generation",
        timeout=acceleo_agent_client.ACCELEO_CONFIG_TIMEOUT,
    )
    assert result == config


def test_upload_attachment_file_posts_a_real_multipart_request():
    with patch("acceleo_agent_client.httpx.post", return_value=_fake_httpx_response_raw({"path": "abc-model.mtl"})) as mock_post:
        result = acceleo_agent_client.upload_attachment_file("model.mtl", b"[module m('x')]")

    mock_post.assert_called_once_with(
        f"{acceleo_agent_client.ACCELEO_AGENT_URL}/attachment-uploads",
        files={"file": ("model.mtl", b"[module m('x')]")},
        timeout=acceleo_agent_client.ACCELEO_CONFIG_TIMEOUT,
    )
    assert result == "abc-model.mtl"


def test_upload_attachment_file_raises_agent_service_error_for_a_real_upload_error():
    with patch(
        "acceleo_agent_client.httpx.post",
        return_value=_fake_error_response(400, "unsupported attachment type"),
    ):
        with pytest.raises(AgentServiceError) as exc_info:
            acceleo_agent_client.upload_attachment_file("model.mtl", b"[module m('x')]")

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "unsupported attachment type"
