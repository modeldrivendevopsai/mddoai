"""Generic bounded-regenerate-loop generation: build a prompt, call the LLM,
strip a markdown code fence if the model added one anyway (real models
routinely do, despite being told not to — confirmed against real output),
and — if the caller supplies a real validator — check the result and fold
every one of the validator's issues back in as new constraints for the next
round (skipping any already recorded from an earlier round, so a
persistently-reported issue doesn't get repeated verbatim every round).
Bounded, so a persistently-invalid generation fails closed instead of
looping forever on an LLM that keeps making the same category of mistake.

A stage with no real validator yet (see this package's own __init__.py)
simply omits `validate_fn`, which turns this into a plain single-shot
generate call with the same return shape — nothing else about calling this
needs to change once that stage gets a real validator to check against.
"""
import re
from typing import Callable

from clients import ai_layer_client

from .prompt_builder import build_prompt

# The paper (Karlovs-Karlovskis)'s iterative refinement protocol this
# repo's PSM Generation Agent is modeled on adds one constraint per round.
# Bounded so a persistently-invalid generation fails closed (returns its
# last, still-invalid attempt) instead of looping forever. Raised from 3 to
# 6 after a real Acceleo generation run: the model misused four distinct
# reserved OCL/Acceleo keywords as plain identifiers (`context`, `and`,
# `or`, `not`) in one .mtl file, one real ERROR per round wasn't enough
# rounds to work through all four before hitting the old budget. Raised
# again, from 6 to 10, after a second real case of the same underlying
# pattern: a real Acceleo generation (a genuinely new platform's own
# template, run through the new real ATL/Acceleo execution smoke test, not
# just compiled) still reported three distinct, simultaneous ERROR-severity
# syntax issues ("the invocation isn't terminated", "parenthesis required",
# "model content is invalid") on its 7th and final round under the old
# budget - fixing one real issue per round for several rounds in a row is
# the normal, observed shape of a real regenerate loop recovering from
# several independent mistakes, not evidence of a runaway loop. 10 gives
# that same class of real failure real headroom to actually resolve
# instead of failing closed one or two rounds short, without being
# unbounded. Costs nothing extra on a generation that already validates in
# round 1 (the common case for psm/atl today, confirmed against every real
# run so far), since the loop still exits the moment validate_fn reports
# valid - the cost only lands on a generation that keeps failing, across
# all three of psm/atl/acceleo (none override this), since none has its
# own budget yet.
DEFAULT_MAX_REGENERATE_ROUNDS = 10

_CODE_FENCE_RE = re.compile(r"^```(?:\w+)?\s*\n(.*)\n```\s*$", re.DOTALL)


def strip_code_fence(raw: str) -> str:
    match = _CODE_FENCE_RE.match(raw.strip())
    return match.group(1) if match else raw.strip()


def _default_render(prompt: dict[str, str]) -> str:
    sections = [f"{key}:\n{value}" for key, value in prompt.items() if key != "constraints"]
    content = "\n\n".join(sections)
    if prompt.get("constraints"):
        content += f"\n\nApply these corrections from prior rounds:\n{prompt['constraints']}"
    return content


# A validator message is a hint for the next round, not a transcript, and every
# recorded fix is sent in every later prompt. The ATL engine's "Operation not
# found" message embeds a dump of its whole internal link set: one such message
# was 68,776 characters (about 17,000 tokens) in each later prompt. Every real
# message seen besides a dump is under 300 characters, so 1,000 cuts a dump and
# nothing else (an engineering guess). The start names the failure and the end
# names the operation, so both are kept.
MAX_FIX_CHARS = 1000
_FIX_TAIL_CHARS = 200
_FIX_CUT_MARKER = " [...] "

# An object's address in an engine message (`Impl@38499e48`): a class name, then
# `@` and a Java identity hash (up to 8 hex digits). It changes on every run, so
# the same failure would never match the fix already recorded for it. Text that
# merely looks like one (`user@deadbeef.example`) does not follow a class name or
# end at the hash, and is kept.
_OBJECT_ADDRESS_RE = re.compile(r"(?<=[A-Za-z0-9_$])@[0-9a-f]{5,8}(?![\w.-])")


def _compact_message(message: str) -> str:
    message = _OBJECT_ADDRESS_RE.sub("@", message)
    if len(message) <= MAX_FIX_CHARS:
        return message
    head = MAX_FIX_CHARS - _FIX_TAIL_CHARS - len(_FIX_CUT_MARKER)
    return message[:head] + _FIX_CUT_MARKER + message[-_FIX_TAIL_CHARS:]


def _default_root_cause(validation: dict) -> list[str]:
    # ERROR only: an invalid result's own issues can carry WARNING entries
    # too (AtlValidator/EcoreValidator/GenModelBuilder/JavaCompilerCheck all
    # emit both severities into the same list; validity itself only ever
    # depends on whether an ERROR is present, see ValidationResult.of()) -
    # a warning isn't what made this invalid, so it isn't a real fix to ask
    # the model for.
    issues = [issue for issue in (validation.get("issues") or []) if issue.get("severity") == "ERROR"]
    if not issues:
        return ["The generated output failed validation for an unspecified reason; try a simpler structure."]
    return [f"Fix: {_compact_message(issue['message'])}" for issue in issues]


def run_with_retry(
    system_prompt: str,
    parts: dict[str, str],
    *,
    constraints: list[str] | None = None,
    validate_fn: Callable[[str], dict] | None = None,
    root_cause_fn: Callable[[dict], list[str]] = _default_root_cause,
    render_user_content: Callable[[dict[str, str]], str] = _default_render,
    max_regenerate_rounds: int = DEFAULT_MAX_REGENERATE_ROUNDS,
    model: str | None = None,
    temperature: float | None = None,
) -> dict:
    """Returns {"output": str, "prompt": dict, "validation": dict | None,
    "rounds": int, "round_constraints": list[str]}. `prompt` always
    reflects the round that actually produced `output`, so a caller showing
    "what was fed to the model" is always showing the truth. `validation` is
    None when `validate_fn` was never given (single-shot mode).

    `round_constraints` is a real, per-run concept, deliberately named
    apart from this same package's own prompt_constraints.learned_constraints
    (a permanent, cross-run constraint set a human explicitly promotes into
    a stage's saved config - a completely different, longer-lived thing):
    this is only the fixes this call folded in along the way, not the
    `constraints` it was given - real, describable knowledge this call spent
    up to `max_regenerate_rounds` real LLM calls discovering, that would
    otherwise only ever live in this function's own local variable and be
    thrown away the moment it returns, forcing a caller's next external
    retry to rediscover the same real mistakes from a blank slate
    (confirmed for real: a stuck real run needed 5 external retries, each
    silently re-spending its own internal budget from scratch, before this
    existed). The caller is expected to persist these as real per-run
    constraints (the same mechanism a human rejection already uses) so the
    next call actually builds on this one. The constraints the caller gave
    are left out on purpose: the permanent ones live in the saved prompt
    config, and copying them into the run's own constraints made every
    later prompt list them twice.

    `temperature` is forwarded to ai_layer_client.chat() as-is (None lets
    the provider's own default apply). A structured, syntax-strict
    generation task (a transformation or template that must parse under a
    fixed grammar) benefits from a low or zero temperature - it reduces the
    kind of invented-but-wrong construct a higher temperature makes more
    likely, though it cannot fix a genuine, systematic knowledge gap the
    model would get wrong at any temperature."""
    current_constraints = list(constraints or [])
    given_count = len(current_constraints)
    output = ""
    prompt: dict[str, str] = {}
    validation: dict | None = None
    round_num = 1

    for round_num in range(1, max_regenerate_rounds + 2):
        prompt = build_prompt(parts, current_constraints)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": render_user_content(prompt)},
        ]
        response = ai_layer_client.chat(messages, model=model, temperature=temperature)
        output = strip_code_fence(response["content"] or "")

        if validate_fn is None:
            break
        validation = validate_fn(output)
        if validation.get("valid") or round_num > max_regenerate_rounds:
            break
        # Every new fix, not just the first: a model repeating the same
        # category of mistake in several unrelated places (see this
        # module's own DEFAULT_MAX_REGENERATE_ROUNDS comment) needs to be
        # told about all of them to have a real chance of converging. Skips
        # a fix already recorded so a persistently-reported issue doesn't
        # bloat the prompt with the identical line every round.
        for fix in root_cause_fn(validation):
            if fix not in current_constraints:
                current_constraints.append(fix)

    return {
        "output": output,
        "prompt": prompt,
        "validation": validation,
        "rounds": round_num,
        "round_constraints": current_constraints[given_count:],
    }
