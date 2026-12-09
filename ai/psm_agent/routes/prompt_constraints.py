"""Real, git-committable, UI-editable prompt constraints for this service's two
real LLM capabilities (generation.py's "generation" mode, comparison.py's
"comparison" mode) - see generation_toolkit.prompt_constraints for the actual
persistence mechanism and generation_toolkit.routes.prompt_constraints.PromptConstraintsRouter
for the shared, generic HTTP surface every generation-capable service
exposes identically over it.

The agent name (where the journal keeps this service's configs), the
files a "file" attachment can resolve against, and the real sample context
values a dry-run validation or a static preview needs all live here, not
in generation_toolkit itself, which stays fully generic: it takes an
agent name, files_root and context_values from its caller, it has no idea
which files this service ships or which context keys generation.py/
comparison.py actually supply for a real call.
"""
from fastapi import HTTPException

from generation_toolkit.routes.prompt_constraints import (
    LearnedConstraintsBody,
    PromptConstraintsBody,
    PromptConstraintsRouter,
    RemoveLearnedConstraintBody,
    ReorderLearnedConstraintsBody,
)

from comparison import files_root
import prompt_settings

# comparison.files_root() is the one, single real source both this editor
# and generation.py's/psm_flow.py's own real calls resolve "file" attachments
# against - passed to PromptConstraintsRouter as-is (not called here), since it
# calls it fresh on every request.

# The real context keys generate()/compare() themselves supply for a real
# call (see generation.py's own context_values inside generate(),
# comparison.py's own inside _load_and_resolve()) - kept here, not
# re-derived, so a dry-run validation or a static preview checks against
# the same shape a real call actually uses. If either of those two
# functions' own context keys ever change, this mapping needs updating
# too - there's no single source of truth to read it from otherwise,
# since generation_toolkit itself is deliberately generic and has no
# concept of "psm_agent's own context keys."
_SAMPLE_CONTEXT_VALUES: dict[str, dict[str, str]] = {
    "generation": {"pim_ecore": "", "psm_docs": ""},
    "comparison": {"psm_metamodel": "", "serialized_docs": ""},
}


def _context_for(name: str) -> dict[str, str]:
    if name not in _SAMPLE_CONTEXT_VALUES:
        raise HTTPException(status_code=404, detail=f"unknown prompt constraints name {name!r}")
    return _SAMPLE_CONTEXT_VALUES[name]


_prompt_constraints = PromptConstraintsRouter(prompt_settings.AGENT, files_root, _context_for)
router = _prompt_constraints.router

# Re-exported under the same names this service's own tests already import
# directly (see tests/routes/test_prompt_constraints.py) - each is a bound
# method on the shared router above, not a duplicate implementation.
get_config_endpoint = _prompt_constraints.get_config_endpoint
save_config_endpoint = _prompt_constraints.save_config_endpoint
history_endpoint = _prompt_constraints.history_endpoint
diff_endpoint = _prompt_constraints.diff_endpoint
restore_endpoint = _prompt_constraints.restore_endpoint
check_references_endpoint = _prompt_constraints.check_references_endpoint
add_learned_constraints_endpoint = _prompt_constraints.add_learned_constraints_endpoint
remove_learned_constraint_endpoint = _prompt_constraints.remove_learned_constraint_endpoint
reorder_learned_constraints_endpoint = _prompt_constraints.reorder_learned_constraints_endpoint
preview_endpoint = _prompt_constraints.preview_endpoint
