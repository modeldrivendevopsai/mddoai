"""PSM Knowledge Agent tests. Real LLM call, mocked via patch.object(ai_layer_client, "chat",
...), the same convention this repo's other agent tests use. Uses the real gitlabMM.ecore file at
DEFAULT_PSM_METAMODEL_PATH (a static, already-checked-in repo file, not a mock) as the
metamodel content, so only the LLM call itself is stubbed.

ok_response() returns a plain dict, matching ai_layer_client.chat()'s real return shape
(response.json() from ai-layer's /chat endpoint: {"model", "content", "tool_calls"} —
see ai_layer_client.chat()'s own docstring) — not a raw completion object with .choices.
Every other real call site in this repo reads chat()'s result the same way:
ai_layer_client.chat(...)["content"].

Tests verify:
  1. compare() calls chat() with a system prompt instructing a missing/outdated comparison.
  2. compare() sends the metamodel content and the serialized docs in the user message.
  3. compare() parses a well-formed JSON array response into Suggestion objects.
  4. compare() returns an empty list when the LLM reports no gaps ([]).
  5. compare() returns an empty list, not a crash, when the LLM response has no JSON array.
  6. compare() returns an empty list, not a crash, when the JSON array is malformed.
  7. compare() drops an individual suggestion missing a required key rather than failing
     the whole call.
  8. compare() defaults to DEFAULT_PSM_METAMODEL_PATH (gitlabMM.ecore) when no path is given.
  9. compare() reads from a caller-supplied psm_metamodel_path instead of the default.
  10. source_excerpt is preserved as None when the LLM omits it.
  11. compare() extracts the real JSON array and ignores a stray bracket in trailing prose,
      rather than over-matching to it and silently failing to parse.

Requires META_MODELS_DIR to resolve to a real checkout of meta_models/ (the
default, computed from this file's location, works for local/non-Docker
runs; the real docker-compose entry sets it to the container's mount point).
"""

import json
from pathlib import Path
from unittest.mock import patch

from clients import ai_layer_client
from comparison import (
    COMPARISON_CONFIG_NAME,
    DEFAULT_PSM_METAMODEL_PATH,
    Suggestion,
    compare,
    files_root,
    known_psm_platforms,
    resolve_platform_metamodel,
)


def ok_response(content):
    return {"model": "test-model", "content": content, "tool_calls": None}


def json_response(items):
    return ok_response(json.dumps(items))


def test_compare_calls_chat_with_comparison_system_prompt():
    with patch.object(ai_layer_client, "chat", return_value=json_response([])) as mock_chat:
        compare("some docs")

    messages = mock_chat.call_args.args[0]
    assert messages[0]["role"] == "system"
    assert "missing" in messages[0]["content"]
    assert "outdated" in messages[0]["content"]


def test_compare_sends_metamodel_and_docs_in_user_message():
    with patch.object(ai_layer_client, "chat", return_value=json_response([])) as mock_chat:
        compare("Jobs support a `retry` field with a max count.")

    user_content = mock_chat.call_args.args[0][1]["content"]
    assert "Jobs support a `retry` field with a max count." in user_content
    # gitlabMM.ecore content should be inlined, e.g. its EPackage declaration
    assert "ecore:EPackage" in user_content or "EPackage" in user_content


def test_compare_parses_wellformed_suggestions():
    items = [
        {
            "kind": "missing",
            "target": "Job.retry",
            "description": "Docs describe a retry field with a max count; no such property exists.",
            "source_excerpt": "Jobs support a `retry` field with a max count.",
        }
    ]
    with patch.object(ai_layer_client, "chat", return_value=json_response(items)):
        results = compare("docs")

    assert results == [
        Suggestion(
            kind="missing",
            target="Job.retry",
            description="Docs describe a retry field with a max count; no such property exists.",
            source_excerpt="Jobs support a `retry` field with a max count.",
        )
    ]


def test_compare_returns_empty_list_when_no_gaps():
    with patch.object(ai_layer_client, "chat", return_value=json_response([])):
        assert compare("docs") == []


def test_compare_returns_empty_list_when_no_json_array_present():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("I couldn't compare these.")):
        assert compare("docs") == []


def test_compare_returns_empty_list_on_malformed_json():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("[{not valid json}]")):
        assert compare("docs") == []


def test_compare_drops_suggestion_missing_required_key():
    items = [
        {"kind": "missing", "target": "Job.retry"},  # missing "description"
        {
            "kind": "outdated",
            "target": "Trigger.cron",
            "description": "well formed",
            "source_excerpt": None,
        },
    ]
    with patch.object(ai_layer_client, "chat", return_value=json_response(items)):
        results = compare("docs")

    assert len(results) == 1
    assert results[0].target == "Trigger.cron"


def test_compare_forwards_the_chosen_model():
    with patch.object(ai_layer_client, "chat", return_value=json_response([])) as mock_chat:
        compare("docs", model="gemini-flash")

    assert mock_chat.call_args.kwargs["model"] == "gemini-flash"


def test_compare_passes_none_model_when_none_chosen():
    with patch.object(ai_layer_client, "chat", return_value=json_response([])) as mock_chat:
        compare("docs")

    assert mock_chat.call_args.kwargs["model"] is None


def test_compare_defaults_to_gitlab_metamodel_path():
    with patch.object(ai_layer_client, "chat", return_value=json_response([])) as mock_chat:
        compare("docs")

    user_content = mock_chat.call_args.args[0][1]["content"]
    # The real path string is no longer embedded in the LLM-facing text
    # (an implementation detail the model doesn't need, see
    # generation_toolkit.prompt_constraints.rendering) - what matters is that
    # the real gitlabMM.ecore file's own content made it in.
    assert Path(DEFAULT_PSM_METAMODEL_PATH).read_text() in user_content


def test_compare_uses_supplied_metamodel_path():
    import os

    github_path = os.path.join(
        os.path.dirname(DEFAULT_PSM_METAMODEL_PATH),
        "..", "..", "com.mddoai.metamodel.github", "model", "githubMM.ecore",
    )
    github_path = os.path.normpath(github_path)

    with patch.object(ai_layer_client, "chat", return_value=json_response([])) as mock_chat:
        compare("docs", psm_metamodel_path=github_path)

    user_content = mock_chat.call_args.args[0][1]["content"]
    assert Path(github_path).read_text() in user_content
    assert Path(DEFAULT_PSM_METAMODEL_PATH).read_text() not in user_content


def test_compare_preserves_none_source_excerpt():
    items = [{"kind": "outdated", "target": "Agent", "description": "changed", "source_excerpt": None}]
    with patch.object(ai_layer_client, "chat", return_value=json_response(items)):
        results = compare("docs")

    assert results[0].source_excerpt is None


def test_known_psm_platforms_discovers_real_gitlab_and_github():
    platforms = known_psm_platforms()

    assert "gitlab" in platforms
    assert "github" in platforms
    assert "pim" not in platforms  # excluded: platform-independent, not a PSM target


def test_known_psm_platforms_is_sorted_for_deterministic_routing():
    assert known_psm_platforms() == sorted(known_psm_platforms())


def test_resolve_platform_metamodel_matches_known_platform_by_substring():
    path = resolve_platform_metamodel("A GitLab CI platform")

    assert path is not None
    assert "gitlab" in path.lower()


def test_resolve_platform_metamodel_returns_none_for_unknown_platform():
    assert resolve_platform_metamodel("TeamCity") is None


def test_compare_ignores_stray_bracket_in_trailing_prose():
    # The real JSON array is well-formed and closes cleanly, but the LLM appended a
    # trailing note containing an unrelated "[old_retry]"-style bracket. A greedy
    # first-'['-to-last-']' regex would swallow that trailing bracket into the match,
    # produce unparseable JSON, and silently return [] even though the real answer
    # was fine. Depth-tracking must stop at the real array's own closing ']'.
    array_json = json.dumps(
        [
            {
                "kind": "missing",
                "target": "Job.retry",
                "description": "Docs describe a retry field with a max count; no such property exists.",
                "source_excerpt": "Jobs support a `retry` field with a max count.",
            }
        ]
    )
    content = f"{array_json}\n\nNote: see also the deprecated field [old_retry] for context."

    with patch.object(ai_layer_client, "chat", return_value=ok_response(content)):
        results = compare("docs")

    assert results == [
        Suggestion(
            kind="missing",
            target="Job.retry",
            description="Docs describe a retry field with a max count; no such property exists.",
            source_excerpt="Jobs support a `retry` field with a max count.",
        )
    ]


def test_files_root_includes_both_metamodels_and_the_uploaded_files():
    from comparison import META_MODELS_DIR
    import prompt_settings
    from generation_toolkit.attachments.uploads import UploadedFiles

    metamodels, uploaded = files_root()

    assert metamodels == META_MODELS_DIR
    assert isinstance(uploaded, UploadedFiles) and uploaded.agent == prompt_settings.AGENT


def test_compare_resolves_a_file_attachment_the_human_uploaded(
    isolated_prompt_constraints_dir, isolated_attachment_uploads_dir
):
    # Same real regression as generation.py's own equivalent test: a "file"
    # attachment referencing a human's own upload must resolve on a real
    # compare() call, not only in the prompt-constraints editor.
    import json

    (isolated_attachment_uploads_dir / "custom-guidance.md").write_text(
        "Flag anything using a deprecated GitLab CI keyword.", encoding="utf-8"
    )
    config = {
        "attachments": [
            {"id": "system", "name": "System prompt", "type": "text", "content": "You are the psm knowledge agent."},
            {"id": "custom", "name": "Custom guidance", "type": "file", "path": "custom-guidance.md"},
        ]
    }
    directory = isolated_prompt_constraints_dir / COMPARISON_CONFIG_NAME
    directory.mkdir(parents=True)
    (directory / "default.default.json").write_text(json.dumps(config), encoding="utf-8")

    with patch.object(ai_layer_client, "chat", return_value=ok_response("[]")) as mock_chat:
        compare("docs")

    user_content = mock_chat.call_args.args[0][1]["content"]
    assert "Flag anything using a deprecated GitLab CI keyword." in user_content

