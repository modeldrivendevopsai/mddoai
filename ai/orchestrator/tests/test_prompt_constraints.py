"""main.py's own psm prompt-constraints endpoints: every one is a one-line proxy
to clients/cicd_platform_builder_client.py's own psm prompt-constraints wrappers,
mocked directly at that boundary - this behavior has no dependency on any
real pipeline/run state, unlike test_main.py's own real cross-service
tests for the actual pipeline endpoints.
"""
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from clients import cicd_platform_builder_client

client = TestClient(main.app)


def test_get_prompt_constraints_endpoint_proxies_the_real_client():
    config = {"system_prompt": "x", "attachments": []}
    with patch.object(cicd_platform_builder_client, "get_psm_prompt_constraints", return_value=config) as mock_get:
        response = client.get("/psm/prompt-constraints/generation")

    mock_get.assert_called_once_with("generation")
    assert response.json() == config


def test_save_prompt_constraints_endpoint_forwards_the_real_body():
    body = {"attachments": []}
    with patch.object(cicd_platform_builder_client, "save_psm_prompt_constraints", return_value={**body, "_version": "v1"}) as mock_save:
        response = client.put("/psm/prompt-constraints/generation", json=body)

    mock_save.assert_called_once_with("generation", body)
    assert response.json()["_version"] == "v1"


def test_prompt_constraints_history_endpoint():
    with patch.object(cicd_platform_builder_client, "get_psm_prompt_constraints_history", return_value=["v1", "v2"]):
        response = client.get("/psm/prompt-constraints/generation/history")

    assert response.json() == {"versions": ["v1", "v2"]}


def test_prompt_constraints_diff_endpoint_forwards_query_params():
    with patch.object(cicd_platform_builder_client, "diff_psm_prompt_constraints_versions", return_value={"system_prompt_changed": False}) as mock_diff:
        response = client.get("/psm/prompt-constraints/generation/diff", params={"a": "v1", "b": "v2"})

    mock_diff.assert_called_once_with("generation", "v1", "v2")
    assert response.json() == {"system_prompt_changed": False}


def test_restore_prompt_constraints_endpoint():
    with patch.object(cicd_platform_builder_client, "restore_psm_prompt_constraints_version", return_value={"system_prompt": "restored"}) as mock_restore:
        response = client.post("/psm/prompt-constraints/generation/restore/v1")

    mock_restore.assert_called_once_with("generation", "v1")
    assert response.json()["system_prompt"] == "restored"


def test_restore_prompt_constraints_endpoint_with_the_shipped_default_is_revert():
    # "Revert to default" is not a separate endpoint any more - restoring
    # generation_toolkit.prompt_constraints.history's own SHIPPED_DEFAULT_VERSION
    # sentinel through this same restore route IS reverting to default.
    with patch.object(cicd_platform_builder_client, "restore_psm_prompt_constraints_version", return_value={"system_prompt": "shipped"}) as mock_restore:
        client.post("/psm/prompt-constraints/generation/restore/shipped")

    mock_restore.assert_called_once_with("generation", "shipped")


def test_check_references_endpoint():
    with patch.object(cicd_platform_builder_client, "check_psm_prompt_constraints_references", return_value=[{"id": "a"}]):
        response = client.get("/psm/prompt-constraints/generation/check-references")

    assert response.json() == {"broken": [{"id": "a"}]}


def test_preview_endpoint():
    with patch.object(cicd_platform_builder_client, "preview_psm_prompt_constraints", return_value={"system_prompt": "x", "user_content": "y"}) as mock_preview:
        response = client.post("/psm/prompt-constraints/generation/preview")

    mock_preview.assert_called_once_with("generation", None)
    assert response.json() == {"system_prompt": "x", "user_content": "y"}


def test_preview_endpoint_forwards_a_given_draft():
    """A caller previewing its own current, unsaved draft (not just the
    saved config) sends it as the request body - this must reach
    cicd_platform_builder_client exactly as given, not get dropped in favor of
    a no-body preview of whatever's on disk."""
    draft = {"attachments": [{"id": "a", "name": "n", "type": "text", "content": "hi"}]}
    with patch.object(cicd_platform_builder_client, "preview_psm_prompt_constraints", return_value={"system_prompt": "x", "user_content": "y"}) as mock_preview:
        response = client.post("/psm/prompt-constraints/generation/preview", json=draft)

    mock_preview.assert_called_once_with("generation", draft)
    assert response.json() == {"system_prompt": "x", "user_content": "y"}


def test_add_learned_constraints_endpoint_forwards_the_real_body():
    with patch.object(cicd_platform_builder_client, "add_psm_learned_constraints", return_value={"learned_constraints": ["x"]}) as mock_add:
        response = client.post("/psm/prompt-constraints/generation/learned-constraints", json={"constraints": ["x"]})

    mock_add.assert_called_once_with("generation", ["x"])
    assert response.json() == {"learned_constraints": ["x"]}


def test_remove_learned_constraint_endpoint_forwards_the_real_body():
    with patch.object(cicd_platform_builder_client, "remove_psm_learned_constraint", return_value={"learned_constraints": []}) as mock_remove:
        response = client.request(
            "DELETE", "/psm/prompt-constraints/generation/learned-constraints", json={"constraint": "x"}
        )

    mock_remove.assert_called_once_with("generation", "x")
    assert response.json() == {"learned_constraints": []}


def test_available_files_endpoint():
    with patch.object(cicd_platform_builder_client, "list_psm_available_files", return_value=["a.ecore"]):
        response = client.get("/psm/available-files")

    assert response.json() == {"files": ["a.ecore"]}


def test_promote_constraints_endpoint_forwards_the_real_body():
    with patch.object(cicd_platform_builder_client, "promote_psm_constraints", return_value={"learned_constraints": ["x"]}) as mock_promote:
        response = client.post("/psm/promote-constraints", json={"constraints": ["x"]})

    mock_promote.assert_called_once_with(["x"])
    assert response.json() == {"learned_constraints": ["x"]}


def test_resolve_mode_endpoint_proxies_the_real_client():
    with patch.object(cicd_platform_builder_client, "resolve_psm_mode", return_value={"mode": "knowledge", "metamodel_path": "gitlabMM.ecore"}) as mock_resolve:
        response = client.get("/psm/resolve-mode", params={"platform_description": "GitLab CI"})

    mock_resolve.assert_called_once_with("GitLab CI")
    assert response.json() == {"mode": "knowledge", "metamodel_path": "gitlabMM.ecore"}


def test_upload_attachment_endpoint_forwards_a_real_multipart_upload():
    with patch.object(cicd_platform_builder_client, "upload_psm_attachment_file", return_value="abc123-model.ecore") as mock_upload:
        response = client.post("/psm/attachment-uploads", files={"file": ("model.ecore", b"<ecore/>", "application/xml")})

    mock_upload.assert_called_once_with("model.ecore", b"<ecore/>")
    assert response.json() == {"path": "abc123-model.ecore"}
