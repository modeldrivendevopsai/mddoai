"""routes/prompt_constraints.py unit tests: each endpoint called directly as a
plain function (no TestClient needed), the same convention
cicd_platform_builder/tests/routes/test_docs.py already uses. Every test
requests the isolated_prompt_constraints_dir fixture (see conftest.py) so
nothing here ever touches the prompt folder the suite starts from.

There's no separate "system_prompt" field on a config (see
generation_toolkit.prompt_constraints.resolution's own resolve_for_call): a
config's own first "text" attachment IS the system message. `_system_prompt`
below builds that one attachment, so every test here reads the same way a
real config author's own first block would.
"""
import json

import pytest
from fastapi import HTTPException

from generation_toolkit.prompt_constraints.history import SHIPPED_DEFAULT_VERSION
from generation_toolkit.prompt_constraints.storage import PromptConstraintsValidationError

from routes.prompt_constraints import (
    LearnedConstraintsBody,
    PromptConstraintsBody,
    RemoveLearnedConstraintBody,
    ReorderLearnedConstraintsBody,
    add_learned_constraints_endpoint,
    check_references_endpoint,
    diff_endpoint,
    get_config_endpoint,
    history_endpoint,
    preview_endpoint,
    remove_learned_constraint_endpoint,
    reorder_learned_constraints_endpoint,
    restore_endpoint,
    save_config_endpoint,
)


def _system_prompt(content: str) -> dict:
    return {"id": "system", "name": "System prompt", "type": "text", "content": content}


_MINIMAL_BODY = PromptConstraintsBody(attachments=[])


def _seed_default(isolated_prompt_constraints_dir, name="generation", system_prompt="sys", attachments=None):
    config = {"attachments": [_system_prompt(system_prompt), *(attachments or [])]}
    directory = isolated_prompt_constraints_dir / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "default.default.json").write_text(json.dumps(config), encoding="utf-8")
    return config


def test_get_config_returns_the_shipped_default(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir, system_prompt="hello")

    result = get_config_endpoint("generation")

    assert result["attachments"][0]["content"] == "hello"


def test_get_config_404s_for_an_unknown_name(isolated_prompt_constraints_dir):
    with pytest.raises(HTTPException) as exc_info:
        get_config_endpoint("not-a-real-mode")

    assert exc_info.value.status_code == 404


def test_get_config_404s_when_nothing_exists_at_all(isolated_prompt_constraints_dir):
    with pytest.raises(HTTPException) as exc_info:
        get_config_endpoint("generation")

    assert exc_info.value.status_code == 404


def test_save_config_persists_and_returns_a_stamped_version(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)

    result = save_config_endpoint("generation", _MINIMAL_BODY)

    assert result["_version"]
    assert get_config_endpoint("generation")["_version"] == result["_version"]


def test_save_config_rejects_a_broken_attachment_with_400(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)
    broken = PromptConstraintsBody(
        attachments=[_system_prompt("x"), {"id": "a", "name": "A", "type": "file", "path": "missing.ecore"}]
    )

    with pytest.raises(HTTPException) as exc_info:
        save_config_endpoint("generation", broken)

    assert exc_info.value.status_code == 400


def test_history_lists_every_saved_version(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)
    save_config_endpoint("generation", _MINIMAL_BODY)
    # A genuinely different second save, not _MINIMAL_BODY again -
    # save_config is a real no-op for byte-identical attachments (see its
    # own docstring), so saving the exact same body twice would only ever
    # produce one real version, not two.
    save_config_endpoint("generation", PromptConstraintsBody(attachments=[_system_prompt("changed")]))

    result = history_endpoint("generation")

    # 2 real saves plus the shipped default, always the oldest entry.
    assert len(result["versions"]) == 3
    assert result["versions"][-1] == SHIPPED_DEFAULT_VERSION


def test_diff_reports_no_changes_between_a_version_and_itself(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)
    saved = save_config_endpoint("generation", _MINIMAL_BODY)

    result = diff_endpoint("generation", saved["_version"], saved["_version"])

    assert result["attachments_changed"] == []
    assert result["attachments_added"] == []
    assert result["attachments_removed"] == []


def test_diff_404s_for_a_version_that_does_not_exist(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)

    with pytest.raises(HTTPException) as exc_info:
        diff_endpoint("generation", "nope", "also-nope")

    assert exc_info.value.status_code == 404


def test_restore_brings_back_an_old_version_as_a_new_one(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)
    v1 = save_config_endpoint("generation", PromptConstraintsBody(attachments=[_system_prompt("v1")]))
    save_config_endpoint("generation", PromptConstraintsBody(attachments=[_system_prompt("v2")]))

    restored = restore_endpoint("generation", v1["_version"])

    assert restored["attachments"][0]["content"] == "v1"
    assert restored["_version"] != v1["_version"]


def test_restoring_the_shipped_default_version_reverts_to_it(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir, system_prompt="shipped")
    save_config_endpoint("generation", PromptConstraintsBody(attachments=[_system_prompt("edited")]))

    reverted = restore_endpoint("generation", SHIPPED_DEFAULT_VERSION)

    assert reverted["attachments"][0]["content"] == "shipped"


def test_check_references_reports_nothing_broken_for_a_healthy_config(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)

    result = check_references_endpoint("generation")

    assert result["broken"] == []


def test_add_learned_constraints_then_remove(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)

    added = add_learned_constraints_endpoint("generation", LearnedConstraintsBody(constraints=["Fix: use camelCase"]))
    assert added["learned_constraints"] == ["Fix: use camelCase"]

    removed = remove_learned_constraint_endpoint(
        "generation", RemoveLearnedConstraintBody(constraint="Fix: use camelCase")
    )
    assert removed["learned_constraints"] == []


def test_reorder_learned_constraints(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir)
    add_learned_constraints_endpoint("generation", LearnedConstraintsBody(constraints=["first", "second"]))

    reordered = reorder_learned_constraints_endpoint(
        "generation", ReorderLearnedConstraintsBody(constraints=["second", "first"])
    )

    assert reordered["learned_constraints"] == ["second", "first"]


def test_preview_generation_mode_returns_real_rendered_text(isolated_prompt_constraints_dir):
    _seed_default(
        isolated_prompt_constraints_dir,
        system_prompt="the real system prompt",
        attachments=[{"id": "pim_ecore", "name": "PIM artifact", "type": "context", "key": "pim_ecore"}],
    )

    result = preview_endpoint("generation")

    assert result["system_prompt"] == "the real system prompt"
    assert "PIM artifact:" in result["user_content"]
    # Real per-attachment resolved content, not just the merged text - a UI
    # preview needs to show one attachment's own real content in isolation.
    assert result["attachments"] == {"pim_ecore": ""}


def test_preview_comparison_mode_returns_real_rendered_text(isolated_prompt_constraints_dir):
    _seed_default(
        isolated_prompt_constraints_dir,
        name="comparison",
        system_prompt="compare things",
        attachments=[{"id": "psm_metamodel", "name": "PSM metamodel", "type": "context", "key": "psm_metamodel"}],
    )

    result = preview_endpoint("comparison")

    assert result["system_prompt"] == "compare things"
    assert "PSM metamodel:" in result["user_content"]


def test_preview_with_a_given_draft_resolves_the_draft_not_the_saved_config(isolated_prompt_constraints_dir):
    """A caller's own current, unsaved edits (e.g. a UI's in-memory draft)
    must be what gets resolved when a body is given - the whole point of
    accepting one at all - not silently ignored in favor of whatever the
    last Save left on disk."""
    _seed_default(isolated_prompt_constraints_dir, system_prompt="the saved system prompt")

    draft = PromptConstraintsBody(attachments=[_system_prompt("a different, unsaved system prompt")])
    result = preview_endpoint("generation", draft)

    assert result["system_prompt"] == "a different, unsaved system prompt"


def test_preview_with_no_body_still_resolves_the_saved_config(isolated_prompt_constraints_dir):
    _seed_default(isolated_prompt_constraints_dir, system_prompt="the saved system prompt")

    result = preview_endpoint("generation", None)

    assert result["system_prompt"] == "the saved system prompt"
