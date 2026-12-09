"""main.py's own atl prompt-constraints endpoints: every one is a one-line
proxy to clients/cicd_platform_builder_client.py's own atl wrappers, mocked
directly at that boundary - mirrors test_prompt_constraints.py's own
psm-specific shape, minus resolve-mode (atl has no dual mode). This
service's real endpoints all live directly in main.py (no routes/ package -
that split belongs to cicd_platform_builder, which owns it); this test file
is still its own, one concern per test file.
"""
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from clients import cicd_platform_builder_client

client = TestClient(main.app)


def test_get_prompt_constraints_endpoint_proxies_the_real_client():
    config = {"attachments": []}
    with patch.object(cicd_platform_builder_client, "get_atl_prompt_constraints", return_value=config) as mock_get:
        response = client.get("/atl/prompt-constraints/generation")

    mock_get.assert_called_once_with("generation")
    assert response.json() == config


def test_save_prompt_constraints_endpoint_forwards_the_real_body():
    body = {"attachments": []}
    with patch.object(cicd_platform_builder_client, "save_atl_prompt_constraints", return_value={**body, "_version": "v1"}) as mock_save:
        response = client.put("/atl/prompt-constraints/generation", json=body)

    mock_save.assert_called_once_with("generation", body)
    assert response.json()["_version"] == "v1"


def test_prompt_constraints_history_endpoint():
    with patch.object(cicd_platform_builder_client, "get_atl_prompt_constraints_history", return_value=["v1", "v2"]):
        response = client.get("/atl/prompt-constraints/generation/history")

    assert response.json() == {"versions": ["v1", "v2"]}


def test_prompt_constraints_diff_endpoint_forwards_query_params():
    with patch.object(cicd_platform_builder_client, "diff_atl_prompt_constraints_versions", return_value={"attachments_changed": []}) as mock_diff:
        response = client.get("/atl/prompt-constraints/generation/diff", params={"a": "v1", "b": "v2"})

    mock_diff.assert_called_once_with("generation", "v1", "v2")
    assert response.json() == {"attachments_changed": []}


def test_restore_prompt_constraints_endpoint():
    with patch.object(cicd_platform_builder_client, "restore_atl_prompt_constraints_version", return_value={"attachments": []}) as mock_restore:
        response = client.post("/atl/prompt-constraints/generation/restore/v1")

    mock_restore.assert_called_once_with("generation", "v1")
    assert response.json() == {"attachments": []}


def test_restore_prompt_constraints_endpoint_with_the_shipped_default_is_revert():
    # "Revert to default" is not a separate endpoint any more - restoring
    # generation_toolkit.prompt_constraints.history's own SHIPPED_DEFAULT_VERSION
    # sentinel through this same restore route IS reverting to default.
    with patch.object(cicd_platform_builder_client, "restore_atl_prompt_constraints_version", return_value={"attachments": []}) as mock_restore:
        response = client.post("/atl/prompt-constraints/generation/restore/shipped")

    mock_restore.assert_called_once_with("generation", "shipped")
    assert response.json() == {"attachments": []}


def test_check_prompt_constraints_references_endpoint():
    with patch.object(cicd_platform_builder_client, "check_atl_prompt_constraints_references", return_value=[]):
        response = client.get("/atl/prompt-constraints/generation/check-references")

    assert response.json() == {"broken": []}


def test_preview_prompt_constraints_endpoint():
    preview = {"system_prompt": "x", "user_content": "y", "attachments": {}}
    with patch.object(cicd_platform_builder_client, "preview_atl_prompt_constraints", return_value=preview) as mock_preview:
        response = client.post("/atl/prompt-constraints/generation/preview")

    mock_preview.assert_called_once_with("generation", None)
    assert response.json() == preview


def test_preview_prompt_constraints_endpoint_forwards_a_given_draft():
    """A caller previewing its own current, unsaved draft sends it as the
    request body - it must reach cicd_platform_builder_client exactly as
    given, not get dropped in favor of a no-body preview of what's saved."""
    preview = {"system_prompt": "x", "user_content": "y", "attachments": {}}
    draft = {"attachments": [{"id": "a", "name": "n", "type": "text", "content": "hi"}]}
    with patch.object(cicd_platform_builder_client, "preview_atl_prompt_constraints", return_value=preview) as mock_preview:
        response = client.post("/atl/prompt-constraints/generation/preview", json=draft)

    mock_preview.assert_called_once_with("generation", draft)
    assert response.json() == preview


def test_add_learned_constraints_endpoint_forwards_the_real_body():
    with patch.object(cicd_platform_builder_client, "add_atl_learned_constraints", return_value={"learned_constraints": ["x"]}) as mock_add:
        response = client.post("/atl/prompt-constraints/generation/learned-constraints", json={"constraints": ["x"]})

    mock_add.assert_called_once_with("generation", ["x"])
    assert response.json() == {"learned_constraints": ["x"]}


def test_remove_learned_constraint_endpoint_forwards_the_real_body():
    with patch.object(cicd_platform_builder_client, "remove_atl_learned_constraint", return_value={"learned_constraints": []}) as mock_remove:
        response = client.request("DELETE", "/atl/prompt-constraints/generation/learned-constraints", json={"constraint": "x"})

    mock_remove.assert_called_once_with("generation", "x")
    assert response.json() == {"learned_constraints": []}


def test_available_files_endpoint():
    with patch.object(cicd_platform_builder_client, "list_atl_available_files", return_value=["pim2gitlabmodel.atl"]):
        response = client.get("/atl/available-files")

    assert response.json() == {"files": ["pim2gitlabmodel.atl"]}


def test_promote_constraints_endpoint_forwards_the_real_body():
    with patch.object(cicd_platform_builder_client, "promote_atl_constraints", return_value={"learned_constraints": ["x"]}) as mock_promote:
        response = client.post("/atl/promote-constraints", json={"constraints": ["x"]})

    mock_promote.assert_called_once_with(["x"])
    assert response.json() == {"learned_constraints": ["x"]}


def test_upload_attachment_endpoint_forwards_a_real_multipart_upload():
    with patch.object(cicd_platform_builder_client, "upload_atl_attachment_file", return_value="abc123-model.atl") as mock_upload:
        response = client.post("/atl/attachment-uploads", files={"file": ("model.atl", b"module m;", "text/plain")})

    mock_upload.assert_called_once_with("model.atl", b"module m;")
    assert response.json() == {"path": "abc123-model.atl"}
