"""What the pim/psm/atl/acceleo/generation stage agents use to keep each try of
their stage: its real output with its validation result, win or lose, in the
journal (see clients/journal_client.py). pim/atl/acceleo also use this module to
turn a failing result into the raised exception pipeline.py's own
_run_stage_worker already reports as a call_failed event. psm deliberately does
not raise on its own generation-mode failure, see stages/psm/agent.py.

An attempt is reserved first, which claims its number, and recorded after. A
stage that calls a fallible service in between (a validator, psm_agent) reserves
it up front so it can pass the attempt's name down as the validator's scope.
"""
import logging
from contextlib import contextmanager
from dataclasses import dataclass

from clients import journal_client

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Attempt:
    """One try of a stage in a run, as the journal numbers it."""

    run_id: str
    stage: str
    name: str  # such as "attempt_3"


def reserve_attempt(run_id: str, stage: str) -> Attempt:
    """The next attempt of the stage in the run."""
    return Attempt(run_id, stage, journal_client.reserve_attempt(run_id, stage))


def attempt_scope_kwargs(stage: str, attempt: Attempt | None) -> dict[str, str | None]:
    """The stage/attempt kwargs a caller forwards into its own real validator
    call, from an already reserved (or absent) attempt, so each stage does not
    repeat its own pair of "x if attempt else None". Both None when there is no
    attempt, because there is no run_id to have reserved one under."""
    return {
        "stage": stage if attempt else None,
        "attempt": attempt.name if attempt else None,
    }


def call_extra(result: dict, attempt: Attempt | None) -> dict:
    """What a stage agent returns beside its artifact: the service's result without
    the artifact, and the name of the attempt the call was recorded as (None when
    no attempt was reserved), so the run's events say which recorded attempt each
    call was."""
    without_artifact = {key: value for key, value in result.items() if key != "artifact"}
    return {**without_artifact, "attempt": attempt.name if attempt else None}


def attach_attempt(failure: Exception, attempt: Attempt | None, **extra) -> Exception:
    """Puts the name of the attempt a failed call was recorded as on the failure's
    `extra`, which the pipeline copies into the call_failed event, so the run's events
    say which attempt a failed call was, as they do for a call that returned. `extra`
    are other facts the failure carries. Returns the failure."""
    failure.extra = {**extra, "attempt": attempt.name if attempt else None}
    return failure


@contextmanager
def reserved_attempt(run_id: str | None, stage: str):
    """Reserves this stage's attempt up front, for a stage that has to hand its
    attempt number to a fallible downstream call before it has a result to
    record. If that call raises before persist_attempt() recorded the attempt,
    the reservation is released, so a transient failure (a validator timeout or
    restart, a network blip) leaves no stray attempt and does not skip a number
    on the next retry. An attempt that was recorded is kept. Yields None, with
    nothing to undo, when there is no run_id."""
    attempt = reserve_attempt(run_id, stage) if run_id else None
    try:
        yield attempt
    except BaseException:
        if attempt is not None:
            _release(attempt)
        raise


def _release(attempt: Attempt) -> None:
    try:
        journal_client.discard_attempt(attempt.run_id, attempt.stage, attempt.name)
    except Exception as e:
        # A recorded attempt is refused with a 409, and is meant to stay. Any
        # other failure must not hide the error that is being raised.
        logger.warning("could not release %s of %s in run %s: %s", attempt.name, attempt.stage, attempt.run_id, e)


def persist_attempt(
    run_id: str,
    stage: str,
    filename: str,
    content: str,
    result: dict,
    attempt: Attempt | None = None,
    prompt: dict | None = None,
    prompt_version: str | None = None,
    extra_files: dict[str, str] | None = None,
) -> Attempt:
    """Records this attempt's real artifact and validator-agent result, before
    the caller decides pass or fail: a failed attempt is exactly the record this
    exists to keep, so it is kept even when raise_if_invalid() is about to
    raise. The journal also adds the attempt to the run's manifest.

    `attempt` is the one the caller reserved. When omitted, this reserves its
    own. `prompt` and `prompt_version`, when given, record the exact resolved
    parts, and the saved prompt-constraints version that produced them, that this
    attempt's LLM call used: every stage with a config-driven prompt (psm, atl,
    acceleo) passes them, and pim, which has none, omits them. `extra_files` are
    other files the try produced, by path inside the attempt, which can sit in
    subfolders."""
    reserved_here = attempt is None
    if reserved_here:
        attempt = reserve_attempt(run_id, stage)
    try:
        journal_client.record_attempt(
            run_id,
            stage,
            attempt.name,
            filename=filename,
            content=content,
            result=result,
            prompt=prompt,
            prompt_version=prompt_version,
            extra_files=extra_files,
        )
    except BaseException:
        # An attempt reserved for this call alone is not left behind, empty. One
        # the caller reserved is the caller's to release (see reserved_attempt).
        if reserved_here:
            _release(attempt)
        raise
    return attempt


def raise_if_invalid(stage: str, result: dict) -> None:
    """Turns a validator-agent 'valid: false' result into a real raised
    failure, carrying its real issue detail, never called for an infra
    failure (a raised httpx error from validator_agent_client propagates on
    its own, before persist_attempt ever runs, so there's no result to
    check here yet)."""
    if result["valid"]:
        return
    issues = "; ".join(f"{issue['severity']}: {issue['message']}" for issue in result["issues"])
    raise RuntimeError(f"{stage} output failed validation: {issues or 'no issue detail returned'}")
