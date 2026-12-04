"""PSM Generation Agent tests: this module's own responsibility is PSM-specific
wiring (which files to read, how validator-agent maps to a pass/fail check,
and how the real, editable prompt constraints from generation_toolkit.prompt_constraints
gets loaded and resolved) - the generic regenerate-loop mechanics (max rounds,
constraint accumulation, code-fence stripping) are generation_toolkit's own
concern, tested in its own test suite, not re-tested here. Real LLM/
validation calls are all mocked via patch.object(..., ...), the same
convention test_comparison.py uses; only the master example file (real
githubMM.ecore) and the real starting generation/default.default.json
prompt constraints are left real.
"""
import json
from pathlib import Path
from unittest.mock import patch

from clients import ai_layer_client, validator_agent_client
from comparison import DEFAULT_PSM_MASTER_EXAMPLE_PATH
from generation import generate
from generation_toolkit.mock_chain import MOCK_PSM_ECORE


def ok_response(content):
    return {"model": "test-model", "content": content, "tool_calls": None}


def valid_result():
    return {"valid": True, "mode": "reflective", "issues": [], "duration_ms": 5, "compiled_output_kept": False}


def invalid_result(message="dangling reference"):
    return {
        "valid": False,
        "mode": "reflective",
        "issues": [{"severity": "ERROR", "message": message, "source": None}],
        "duration_ms": 5,
        "compiled_output_kept": False,
    }


def test_uses_psm_generation_system_prompt():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")) as mock_chat, \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()):
        generate("<pim/>", "docs")

    messages = mock_chat.call_args.args[0]
    assert messages[0]["role"] == "system"
    assert "generation agent" in messages[0]["content"].lower()


def test_prompt_assembles_docs_and_real_master_example():
    # pim_artifact is still accepted as a parameter but is deliberately not
    # part of the prompt itself - see generate()'s own docstring for why.
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")), \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()):
        result = generate("<pim-artifact/>", "target docs text")

    prompt = result["prompt"]
    assert "pim_ecore" not in prompt
    assert prompt["psm_docs"] == "target docs text"
    # Real githubMM.ecore content, not a mock.
    assert prompt["psm_example"] == Path(DEFAULT_PSM_MASTER_EXAMPLE_PATH).read_text()


def test_validation_result_is_the_real_validator_agent_response():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")), \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()) as mock_validate:
        result = generate("<pim/>", "docs", run_id="run-123")

    mock_validate.assert_called_once_with(
        "<ecore:EPackage/>", mode="codegen", run_id="run-123", stage=None, attempt=None
    )
    assert result["validation"] == valid_result()


def test_forwards_stage_and_attempt_for_compiled_output_nesting():
    # Every regeneration round shares the same stage/attempt: they all
    # belong to one attempt of the psm stage, each round just gets its own
    # uniquely-named subfolder underneath it (see generation.py's own
    # _validate() docstring).
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")), \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()) as mock_validate:
        generate("<pim/>", "docs", run_id="run-123", stage="psm", attempt="attempt_1")

    mock_validate.assert_called_once_with(
        "<ecore:EPackage/>", mode="codegen", run_id="run-123", stage="psm", attempt="attempt_1"
    )


def test_regenerates_once_on_a_real_validation_failure_then_succeeds():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")) as mock_chat, \
         patch.object(validator_agent_client, "validate_ecore",
                       side_effect=[invalid_result("missing RetryPolicy"), valid_result()]):
        result = generate("<pim/>", "docs")

    assert mock_chat.call_count == 2
    assert result["rounds"] == 2
    assert "Fix: missing RetryPolicy" in result["prompt"]["constraints"]
    # round_constraints is what lets cicd_platform_builder's own psm_stage
    # persist this real, per-run fix as a real constraint, so the NEXT
    # external retry builds on it instead of rediscovering it from scratch
    # (see pipeline.py's own _persist_round_constraints()). A membership
    # check, not exact equality: it also carries this config's own real,
    # already-promoted learned_constraints (a separate, permanent concept),
    # which real prompt constraints already have some of.
    assert "Fix: missing RetryPolicy" in result["round_constraints"]


def test_prior_constraints_carried_into_first_round():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")) as mock_chat, \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()):
        generate("<pim/>", "docs", constraints=["Use camelCase names"])

    user_content = mock_chat.call_args.args[0][1]["content"]
    assert "Use camelCase names" in user_content


def test_forwards_model_to_chat():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")) as mock_chat, \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()):
        generate("<pim/>", "docs", model="gemini-flash")

    assert mock_chat.call_args.kwargs["model"] == "gemini-flash"


def test_returns_a_real_prompt_version_or_none():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")), \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()):
        result = generate("<pim/>", "docs")

    # Only a live, human-edited save stamps a real "_version" (see
    # generation_toolkit.prompt_constraints.storage) - the shipped
    # default.default.json alone has none. This repo's own real dev stack
    # bind-mounts this exact directory read-write (ai/docker-compose.yml),
    # so a real live edit through the running service can legitimately
    # leave a real live config sitting next to the shipped one - this
    # assertion checks the real type, not a specific value, so it stays
    # correct either way instead of assuming the shared directory is
    # pristine.
    assert result["prompt_version"] is None or isinstance(result["prompt_version"], str)


def test_shipped_learned_constraints_are_applied_even_with_no_run_level_constraints():
    # The generic default (the starting generation config's default.default.json)
    # ships with real, already-proven constraints (ported from the real
    # ai-research experiments) - they should apply to every run, not just a
    # run that also supplies its own live corrections.
    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")) as mock_chat, \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()):
        generate("<pim/>", "docs")

    user_content = mock_chat.call_args.args[0][1]["content"]
    assert "valid Java identifier" in user_content


def test_mock_skips_the_real_llm_call_but_still_validates():
    # mock=True's whole point: fast, free local iteration on the prompt
    # config itself, so the slow/billed real LLM call must never happen,
    # while the real config resolution and the real validator-agent call
    # both still do.
    with patch.object(ai_layer_client, "chat") as mock_chat, \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()) as mock_validate:
        result = generate("<pim-artifact/>", "target docs text", mock=True)

    mock_chat.assert_not_called()
    mock_validate.assert_called_once()
    assert result["validation"] == valid_result()
    assert result["rounds"] == 1
    # Real config resolution still happened - same real master example and
    # real learned constraints a non-mock call would resolve.
    assert result["prompt"]["psm_example"] == Path(DEFAULT_PSM_MASTER_EXAMPLE_PATH).read_text()
    # A mocked call learns no fix, and the permanent constraints stay in the
    # config. They are still in the prompt, which a mocked call builds for display.
    assert result["round_constraints"] == []
    assert "valid Java identifier" in result["prompt"]["constraints"]
    assert result["artifact"] == MOCK_PSM_ECORE
    mock_validate.assert_called_once_with(MOCK_PSM_ECORE, mode="codegen", run_id=None, stage=None, attempt=None)


def test_generate_resolves_a_file_attachment_the_human_uploaded(
    isolated_prompt_constraints_dir, isolated_attachment_uploads_dir
):
    # Real regression test: a "file" attachment referencing a human's own
    # upload is already validated as resolvable by routes/prompt_constraints.py's
    # own save/check-references (both resolve against comparison.files_root(),
    # which includes the uploaded files) - a real generate() call must
    # resolve that same attachment too, not only the editor. Before
    # comparison.files_root() existed, generate() resolved "file" attachments
    # against META_MODELS_DIR alone, so this exact config would have raised
    # AttachmentFileError here instead of succeeding.
    (isolated_attachment_uploads_dir / "custom-guidance.md").write_text(
        "Always emit camelCase attribute names.", encoding="utf-8"
    )
    config = {
        "attachments": [
            {"id": "system", "name": "System prompt", "type": "text", "content": "You are the psm generation agent."},
            {"id": "custom", "name": "Custom guidance", "type": "file", "path": "custom-guidance.md"},
        ]
    }
    directory = isolated_prompt_constraints_dir / "generation"
    directory.mkdir(parents=True)
    (directory / "default.default.json").write_text(json.dumps(config), encoding="utf-8")

    with patch.object(ai_layer_client, "chat", return_value=ok_response("<ecore:EPackage/>")), \
         patch.object(validator_agent_client, "validate_ecore", return_value=valid_result()):
        result = generate("<pim-artifact/>", "target docs text")

    assert result["prompt"]["custom"] == "Always emit camelCase attribute names."
