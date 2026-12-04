"""run_with_retry() tests: mocks clients.ai_layer_client.chat, the only real
network call this module makes (matches this repo's other agent tests'
convention of mocking the network boundary, not internal logic)."""
from unittest.mock import patch

from clients import ai_layer_client
from generation_toolkit.generation_agent import (
    DEFAULT_MAX_REGENERATE_ROUNDS,
    MAX_FIX_CHARS,
    run_with_retry,
    strip_code_fence,
)


def ok_response(content):
    return {"model": "test-model", "content": content, "tool_calls": None}


def valid_result():
    return {"valid": True, "issues": []}


def invalid_result(message="dangling reference"):
    return {"valid": False, "issues": [{"severity": "ERROR", "message": message, "source": None}]}


def test_single_shot_when_no_validate_fn_given():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output text")) as mock_chat:
        result = run_with_retry("system prompt", {"a": "content"})

    assert mock_chat.call_count == 1
    assert result == {
        "output": "output text",
        "prompt": {"a": "content", "constraints": ""},
        "validation": None,
        "rounds": 1,
        "round_constraints": [],
    }


def test_stops_immediately_when_valid_on_first_round():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat, \
         patch("generation_toolkit.generation_agent._default_root_cause") as mock_root_cause:
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: valid_result())

    assert mock_chat.call_count == 1
    assert result["rounds"] == 1
    assert result["validation"]["valid"] is True
    mock_root_cause.assert_not_called()


def test_regenerates_once_then_succeeds_and_adds_one_constraint():
    validations = [invalid_result("missing thing"), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    assert mock_chat.call_count == 2
    assert result["rounds"] == 2
    assert "Fix: missing thing" in result["prompt"]["constraints"]


def test_round_constraints_is_every_real_fix_found_and_not_the_constraints_given():
    # The whole point of returning this: a caller (cicd_platform_builder's own
    # stage agents) persists it as real constraints so the NEXT external
    # retry doesn't have to rediscover the same real mistakes from a blank
    # slate - confirmed for real against a stuck run that needed 5 external
    # retries, each silently re-spending its own internal budget, before
    # this field existed. The constraints given are not returned: the
    # permanent ones live in the saved config, and the caller persisting them
    # into the run made every later prompt list them twice.
    validations = [invalid_result("missing thing"), invalid_result("another problem"), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry(
            "system prompt", {"a": "x"}, constraints=["already known"], validate_fn=lambda _: validations.pop(0)
        )

    assert result["round_constraints"] == ["Fix: missing thing", "Fix: another problem"]
    # What the model was told still starts with what the caller gave.
    assert result["prompt"]["constraints"].startswith("- already known")


def test_round_constraints_is_empty_when_valid_on_first_round():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry(
            "system prompt", {"a": "x"}, constraints=["already known"], validate_fn=lambda _: valid_result()
        )

    assert result["round_constraints"] == []


def test_a_fix_that_is_an_engine_dump_is_cut_to_its_start_and_its_end():
    # The ATL engine's "Operation not found" message embeds its whole internal
    # link set: one real one was 68,776 characters in every later prompt.
    dump = "Operation not found: TransientLinkSet {" + "TransientLink {rule = R} " * 4000 + "}.addSourceElement(String)"
    validations = [invalid_result(dump), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    (fix,) = result["round_constraints"]
    assert len(fix) <= len("Fix: ") + MAX_FIX_CHARS
    assert fix.startswith("Fix: Operation not found: TransientLinkSet {")
    assert fix.endswith(".addSourceElement(String)")
    assert "[...]" in fix


def test_an_ordinary_error_message_is_kept_whole():
    message = "Feature program does not exist on Cache"
    validations = [invalid_result(message), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    assert result["round_constraints"] == [f"Fix: {message}"]


def test_text_that_only_looks_like_an_object_address_is_kept():
    message = "Cannot resolve user@deadbeef.example in com.pkg.Name@ab12cd34f and @cafe123"
    validations = [invalid_result(message), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    # Neither an address-like part of an e-mail, nor a hash too long to be one, nor one with no class before it.
    assert result["round_constraints"] == [f"Fix: {message}"]


def test_the_same_failure_on_two_rounds_is_recorded_once_although_its_object_addresses_differ():
    # An engine message names objects by address, which changes on every run.
    validations = [
        invalid_result("failed on StepImpl@38499e48 (name: build)"),
        invalid_result("failed on StepImpl@5b78fdb1 (name: build)"),
        valid_result(),
    ]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    assert result["round_constraints"] == ["Fix: failed on StepImpl@ (name: build)"]


def test_stops_at_max_rounds_when_never_valid():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: invalid_result())

    assert mock_chat.call_count == DEFAULT_MAX_REGENERATE_ROUNDS + 1
    assert result["rounds"] == DEFAULT_MAX_REGENERATE_ROUNDS + 1
    assert result["validation"]["valid"] is False


def test_respects_a_custom_max_regenerate_rounds():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: invalid_result(), max_regenerate_rounds=1)

    assert mock_chat.call_count == 2
    assert result["rounds"] == 2


def test_uses_a_custom_root_cause_fn():
    validations = [invalid_result("missing thing"), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry(
            "system prompt", {"a": "x"},
            validate_fn=lambda _: validations.pop(0),
            root_cause_fn=lambda v: [f"custom: {v['issues'][0]['message']}"],
        )

    assert "custom: missing thing" in result["prompt"]["constraints"]


def two_issue_invalid_result():
    return {"valid": False, "issues": [
        {"severity": "ERROR", "message": "first problem", "source": None},
        {"severity": "ERROR", "message": "second problem", "source": None},
    ]}


def test_adds_every_issue_as_its_own_constraint_not_just_the_first():
    validations = [two_issue_invalid_result(), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    assert "Fix: first problem" in result["prompt"]["constraints"]
    assert "Fix: second problem" in result["prompt"]["constraints"]


def test_does_not_repeat_an_identical_fix_recorded_in_an_earlier_round():
    # Every round reports the exact same single issue (a model that never
    # corrects it) - it must be recorded once, not once per round, or the
    # prompt would grow an identical line for every one of the (now 7)
    # rounds this loop can run.
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: invalid_result("same problem"))

    assert mock_chat.call_count == DEFAULT_MAX_REGENERATE_ROUNDS + 1
    assert result["prompt"]["constraints"].count("Fix: same problem") == 1


def test_adds_new_fixes_in_the_order_discovered():
    validations = [two_issue_invalid_result(), valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    constraints_text = result["prompt"]["constraints"]
    assert constraints_text.index("Fix: first problem") < constraints_text.index("Fix: second problem")


def test_ignores_warning_severity_issues_since_they_did_not_cause_the_failure():
    # An invalid result can carry WARNING entries alongside the real ERROR
    # (AtlValidator/EcoreValidator/GenModelBuilder/JavaCompilerCheck all do
    # this) - a warning isn't why validation failed, so it must not become
    # a permanent "Fix:" constraint.
    mixed_severity_result = {"valid": False, "issues": [
        {"severity": "ERROR", "message": "real blocking problem", "source": None},
        {"severity": "WARNING", "message": "just a warning", "source": None},
    ]}
    validations = [mixed_severity_result, valid_result()]
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")):
        result = run_with_retry("system prompt", {"a": "x"}, validate_fn=lambda _: validations.pop(0))

    assert "Fix: real blocking problem" in result["prompt"]["constraints"]
    assert "just a warning" not in result["prompt"]["constraints"]


def test_strips_code_fence_regardless_of_language_tag():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("```xml\n<content/>\n```")):
        result = run_with_retry("system prompt", {"a": "x"})

    assert result["output"] == "<content/>"


def test_default_render_includes_all_parts_and_constraints():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        run_with_retry("system prompt", {"a": "content a", "b": "content b"}, constraints=["do this"])

    user_content = mock_chat.call_args.args[0][1]["content"]
    assert "content a" in user_content
    assert "content b" in user_content
    assert "do this" in user_content


def test_custom_render_user_content_is_used():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        run_with_retry("system prompt", {"a": "x"}, render_user_content=lambda p: f"CUSTOM: {p['a']}")

    assert mock_chat.call_args.args[0][1]["content"] == "CUSTOM: x"


def test_forwards_model_to_chat():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        run_with_retry("system prompt", {"a": "x"}, model="gemini-flash")

    assert mock_chat.call_args.kwargs["model"] == "gemini-flash"


def test_forwards_temperature_to_chat():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        run_with_retry("system prompt", {"a": "x"}, temperature=0)

    assert mock_chat.call_args.kwargs["temperature"] == 0


def test_omits_temperature_to_chat_when_not_given():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        run_with_retry("system prompt", {"a": "x"})

    assert mock_chat.call_args.kwargs["temperature"] is None


def test_prior_constraints_carried_into_first_round():
    with patch.object(ai_layer_client, "chat", return_value=ok_response("output")) as mock_chat:
        run_with_retry("system prompt", {"a": "x"}, constraints=["Use camelCase names"])

    assert mock_chat.call_count == 1
    assert "Use camelCase names" in mock_chat.call_args.args[0][1]["content"]


def test_strip_code_fence_leaves_unfenced_content_unchanged():
    assert strip_code_fence("<content/>") == "<content/>"
