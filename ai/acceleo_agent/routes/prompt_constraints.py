"""Real, git-committable, UI-editable prompt constraints for this service's one
real LLM capability (generation.py's generate()) - see
generation_toolkit.prompt_constraints for the actual persistence mechanism and
generation_toolkit.routes.prompt_constraints.PromptConstraintsRouter for the shared,
generic HTTP surface every generation-capable service exposes identically
over it. This service only ever has one real config name, "generation" -
_context_for below 404s on anything else.

The agent name (where the journal keeps this service's configs), the
files a "file" attachment can resolve against, and the real sample context
values a dry-run validation or a static preview needs all live here, not
in generation_toolkit itself, which stays fully generic: it takes an
agent name, files_root and context_values from its caller, it has no idea
which files this service ships or which context keys it actually supplies
for a real call.
"""
from fastapi import HTTPException

from generation_toolkit.attachments.uploads import UploadedFiles
from generation_toolkit.routes.prompt_constraints import (
    LearnedConstraintsBody,
    PromptConstraintsBody,
    PromptConstraintsRouter,
    RemoveLearnedConstraintBody,
    ReorderLearnedConstraintsBody,
)

from generation import CONFIG_NAME
import prompt_settings

# Every "file" attachment resolves against both places: the one real master-example
# file's own directory, and the files a human uploaded (see routes/uploads.py). Built
# here from prompt_settings, not imported from generation.py's copy: each module that
# needs it builds its own from the same public source, rather than one reaching into
# another's underscore-prefixed constant. A function, so it is read fresh on every request.
def _files_root() -> list:
    return [prompt_settings.REFERENCE_EXAMPLE_PATH.parent, UploadedFiles(prompt_settings.AGENT)]


# The real context keys generate() itself supplies for a real call (see
# generation.py's own context_values inside generate()) - kept here, not
# re-derived, so a dry-run validation or a static preview checks against
# the same shape a real call actually uses.
_SAMPLE_CONTEXT_VALUES: dict[str, str] = {"psm_ecore": "", "platform_docs": ""}


def _context_for(name: str) -> dict[str, str]:
    if name != CONFIG_NAME:
        raise HTTPException(status_code=404, detail=f"unknown prompt constraints name {name!r}")
    return _SAMPLE_CONTEXT_VALUES


_prompt_constraints = PromptConstraintsRouter(prompt_settings.AGENT, _files_root, _context_for)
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
