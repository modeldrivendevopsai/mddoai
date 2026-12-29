"""IntegrationRun: the stage state machine only — advancing through STAGES,
running the current stage's agent, and the review/constraint/threading
mechanics around that. Every method here mutates one of the state
machine's own core fields (current_stage_index, busy, last_context,
last_output, last_completed_stage, constraints, model) as part of what it does; nearly all also
record_event() as a byproduct of that real transition (add_constraint ->
constraint_added, record_review -> review_approved/review_rejected, the
run_stage_async worker -> call_started/call_completed/call_failed).

Deliberately does NOT hold stage-specific ad-hoc actions (like
stages/docs/actions.py's extend_with_page): those don't mutate any of this
class's own fields, aren't dispatched through stage_agents the way a
stage's own agent is, and are specific to one stage, not general run
mechanics — routes/ calls them directly against runs.current(), see
stages/__init__.py's own docstring for why they live with their stage
instead of accumulating here as every stage grows its own extras.

Composes an EventLog (event_log.py) for this run's full real history as raw
events, rather than implementing storage itself — that split IS different
in kind (storage, not a state transition). This module has no knowledge of
HTTP, chat, LLM tool-calling, or narration — it only ever records what
happened. Turning those raw events into a human-readable comment is
orchestrator's own job, done entirely by polling this service's own
GET /events over HTTP, never by this module calling out.
"""
import threading
import uuid
from collections.abc import Callable

from cicd_platform_builder import stages
from cicd_platform_builder.event_log import EventLog

# A docs -> serialization -> pim -> psm -> atl -> acceleo -> generation
# pipeline (see the repo root CLAUDE.md's own description of the real chain:
# SWArch -> PIM -> PSM -> YAML). docs, serialization, and psm are real; the
# rest are placeholder LLM prompts standing in for future real agents. A human
# reviews each stage's output and either approves it (advancing to the next
# stage) or rejects it with a correction that's recorded as a constraint for
# the stage's next run.
STAGES = ["docs", "serialization", "pim", "psm", "atl", "acceleo", "generation"]

# Stages with a real, UI-editable prompt constraints (generation_toolkit.prompt_constraints)
# a human should get to review, and possibly edit, before that stage's real
# first attempt ever fires - see review()'s own docstring for why arriving
# at one of these does not auto-run it. Named and commented, not derived
# automatically; extend this one entry at a time as generation gets a real
# implementation of its own too, don't build a generic "does this stage
# have a prompt" detection mechanism ahead of a real case needing it.
_REQUIRES_MANUAL_START = {"psm", "atl", "acceleo"}

# Which real rerun override keys each stage's own agent actually reads from
# context - see rerun()'s own comment for why this stays a named,
# manually-extended mapping rather than generic pass-through validation (an
# override key valid for one stage but meaningless to another should still
# be rejected, not silently ignored). docs: wraps retrieval's real /fetch
# parameters, plus the platform schema's address and whether docs adds the
# schema to the documentation. psm/atl/acceleo: mock only (each stage's own agent.py reads
# context.get("mock"), see each real service's own generate() docstring),
# skipping the real, slow, billed LLM call for fast local iteration on a
# prompt constraints, while still running the real validator-agent call. A stage
# absent from this mapping accepts none.
_STAGE_OVERRIDE_KEYS: dict[str, set[str]] = {
    "docs": {
        "seed_url", "document_upload", "hint", "exclude_urls", "max_pages", "max_depth", "force_refresh", "mock",
        "schema_url", "schema_in_docs", "crawl",
    },
    "psm": {"mock"},
    "atl": {"mock"},
    "acceleo": {"mock"},
}


# The `source` a constraint_added event carries for a fix the validator's errors
# produced, as against a correction a person typed (which carries none). The
# chat reads this name.
FIX_SOURCE_VALIDATION = "validation"


def _check_saved(state: object) -> None:
    """Raises ValueError unless `state` has the shape snapshot() writes."""
    if not isinstance(state, dict):
        raise ValueError("not an object")
    index = state.get("current_stage_index")
    constraints = state.get("constraints", {})
    events = state.get("events")
    problems = [
        not isinstance(state.get("run_id"), str) or not state.get("run_id"),
        type(index) is not int or not 0 <= index <= len(STAGES),
        not isinstance(constraints, dict)
        or not all(isinstance(items, list) for items in constraints.values()),
        not isinstance(state.get("last_context", {}), dict),
        not isinstance(events, list)
        or not all(
            isinstance(event, dict)
            and isinstance(event.get("type"), str)
            and isinstance(event.get("timestamp"), (int, float))
            for event in events
        ),
    ]
    if any(problems):
        raise ValueError("not a saved run")


class BusyError(RuntimeError):
    """claim_busy() raises this when the run is already executing a stage.
    Every operation that starts a stage (or, for /docs/extend, mutates
    last_output the way a stage run would) claims first, before touching
    any run state, so a request that got past a route handler's pre-flight
    `if run.busy` check still can't race a stage start: it raises this and
    the handler returns the same 409, with nothing half-changed. The
    message is a plain domain string; the HTTP 409 body belongs to the
    route layer, not here."""


class IntegrationRun:
    """Tracks progress through STAGES and runs each stage's agent."""

    def __init__(self, run_id: str | None = None, on_change: Callable[["IntegrationRun"], None] | None = None):
        # A stable identity for this run, independent of process memory.
        self.run_id = run_id or uuid.uuid4().hex
        # Called after each event, when an operation ends and when the model
        # changes, so whoever owns the run can keep it somewhere durable. This
        # class knows nothing about where. One call at a time per run, so the
        # saved copy is never older than a previous one.
        self._on_change = on_change
        self._on_change_lock = threading.Lock()
        self.current_stage_index = 0
        self.constraints: dict[str, list[str]] = {}
        self.last_context: dict = {}
        self.last_output: str | None = None
        # Which stage last_output actually belongs to: cleared when an attempt
        # starts and set only when it completes, so a call_failed or an
        # attempt still in flight leaves it None. review()'s own guard reads
        # this: without it, approving a stage whose last attempt failed (or
        # hasn't run at all yet) would silently forward an older last_output
        # onward. That is the PREVIOUS stage's output when this stage never
        # succeeded (observed for real: a serialization-agent 500 left
        # last_output holding docs' raw text, and a naive
        # review(approved=True) would have forwarded that to pim as
        # "serialization_output" without error), or this stage's own earlier
        # output when a retry of it failed, usually the very output the retry
        # was asked to correct.
        self.last_completed_stage: str | None = None
        self.event_log = EventLog()
        # Chosen once via start_pipeline()'s optional model param, applied to
        # every real chat() call the placeholder stage agents make for this
        # run (docs doesn't call chat() at all, it's a real retrieval crawl,
        # not an LLM choice). None means ai-layer's own automatic routing.
        # Narration's own model choice is separate, tracked by orchestrator
        # itself, not this field — orchestrator reads this one via GET
        # /status when it needs to know what a run is currently set to.
        self.model: str | None = None
        # Set synchronously by run_stage_async(), before the background thread
        # even starts, so a poller can never race a run that's already been
        # triggered. Cleared by the thread itself in a finally block. A guard
        # against a single impatient user double-clicking, not a task queue,
        # this is single-session-only.
        self.busy: bool = False
        # Guards claim_busy()/release_busy() so the busy check-and-set is one
        # atomic step: without it, two requests that both passed a route
        # handler's own pre-flight `if run.busy` check could both then set
        # busy=True and each spawn a thread against this same run, racing on
        # last_output/last_context/current_stage_index and interleaving the
        # event log.
        self._busy_lock = threading.Lock()
        # The most recently started background thread, if any. Not used by
        # the API itself (callers poll GET /events instead), only exposed so
        # tests/tools can deterministically wait_for_idle() rather than sleep.
        self._last_thread: threading.Thread | None = None

    def snapshot(self) -> dict:
        """Everything that makes this run what it is, as plain data that
        restore() turns back into the same run."""
        return {
            "run_id": self.run_id,
            "current_stage_index": self.current_stage_index,
            "constraints": {stage: list(items) for stage, items in dict(self.constraints).items()},
            "last_context": dict(self.last_context),
            "last_output": self.last_output,
            "last_completed_stage": self.last_completed_stage,
            "model": self.model,
            "events": list(self.event_log.events),
        }

    @classmethod
    def restore(cls, state: dict, on_change: Callable[["IntegrationRun"], None] | None = None) -> "IntegrationRun":
        """A run as snapshot() saved it, idle. Raises ValueError if `state` is
        not a saved run."""
        _check_saved(state)
        run = cls(state["run_id"], on_change)
        run.current_stage_index = state["current_stage_index"]
        run.constraints = state.get("constraints", {})
        run.last_context = state.get("last_context", {})
        run.last_output = state.get("last_output")
        run.last_completed_stage = state.get("last_completed_stage")
        run.model = state.get("model")
        run.event_log.events = state["events"]
        return run

    def _changed(self) -> None:
        if self._on_change is not None:
            with self._on_change_lock:
                self._on_change(self)

    @property
    def current_stage(self) -> str | None:
        if self.current_stage_index >= len(STAGES):
            return None
        return STAGES[self.current_stage_index]

    @property
    def events(self) -> list[dict]:
        return self.event_log.events

    def run_stage(self, context: dict) -> dict:
        stage = self.current_stage
        agent = stages.stage_agents[stage]
        self.last_context = context
        # This attempt supersedes whatever the stage produced before (which
        # stays in last_output if it fails), so nothing is approvable until it
        # completes.
        self.last_completed_stage = None
        # self.constraints is looked up fresh (not snapshotted at run_stage() call time),
        # so a correction recorded via add_constraint() after this call is picked up the
        # next time run_stage()/rerun() runs this same stage. run_id is threaded in the
        # same way, for the pim/psm/atl/acceleo stage agents' own on-disk persistence
        # (stages/_validation.py) — a real run identity, not something those agents
        # invent or track themselves.
        enriched_context = {**context, "constraints": self.constraints, "model": self.model, "run_id": self.run_id}
        raw = agent(enriched_context)
        # A stage agent's normal contract is (context: dict) -> str (see
        # ai/CLAUDE.md's stage-agent recipe). A stage with structured data a
        # plain string has nowhere to put (the prompt actually used,
        # validation/gap results, the name of the attempt it recorded) is the
        # documented exception: it returns (output, extra), and extra rides
        # on the call's events. Backward compatible: a plain str return is
        # unaffected, extra is just {} for it.
        output, extra = raw if isinstance(raw, tuple) else (raw, {})
        self._persist_round_constraints(stage, extra.pop("round_constraints", None))
        self.last_output = output
        self.last_completed_stage = stage
        return {"stage": stage, "output": output, **extra}

    def _persist_round_constraints(self, stage: str, round_constraints: list[str] | None) -> None:
        """psm/atl/acceleo's own real generate-validate-retry loop (see
        generation_toolkit.generation_agent.run_with_retry) can spend up to
        its own max_regenerate_rounds real LLM calls discovering real fixes
        for a persistently-invalid generation, but that in-progress
        learning was, until this method existed, only ever a local
        variable inside that one call, thrown away the moment it returned -
        a human's next real Retry click started run_with_retry's own loop
        completely over, minus whatever had already been manually
        recorded, wasting every real round the previous call already spent
        (confirmed for real: a stuck real run needed 5 external retries,
        each re-discovering the same real mistakes from scratch, before
        this existed). Recording each newly-learned fix as a real
        constraint, the same mechanism a human rejection already uses,
        means the next call actually builds on it. Popped out of extra by
        the caller before this stage's own real constraint_added events
        fire, so the same information doesn't also sit duplicated in the
        call_completed event's own data. Checked fresh against
        self.constraints on every iteration, not a snapshot taken once
        before the loop: add_constraint() mutates that same list in place,
        and a fresh read is what keeps this correct regardless of whether
        stage already had an entry before this call."""
        for fix in round_constraints or []:
            if fix not in self.constraints.get(stage, []):
                self.add_constraint(stage, fix, source=FIX_SOURCE_VALIDATION)

    def rerun(self, overrides: dict | None = None) -> dict:
        """Re-run the current stage in the background, reusing last_context
        plus any given overrides (only meaningful for stages in
        _STAGE_OVERRIDE_KEYS) and picking up constraints recorded since the
        last run. Used by both /rerun and the rerun_stage tool, the only
        difference between a human clicking Retry/Generate and an LLM
        deciding to call rerun_stage is who (if anyone) supplies overrides."""
        overrides = overrides or {}
        # See _STAGE_OVERRIDE_KEYS's own comment for which stages recognize
        # which override keys today. pim/atl/acceleo/generation are still
        # placeholder chat() prompts with no override shape of their own
        # yet, so they accept none. An override key valid for one stage but
        # not the current one is rejected too, not silently ignored - e.g. a
        # docs-shaped override sent while psm is current. Whoever makes the
        # next stage real needs to design ITS real override shape from ITS
        # real API, the same way docs's and psm's were, then add it to that
        # mapping, don't just delete this guard.
        allowed_keys = _STAGE_OVERRIDE_KEYS.get(self.current_stage, set())
        if overrides and not allowed_keys:
            raise ValueError(
                f"'{self.current_stage}' has no structured parameters to override, only "
                f"{' and '.join(sorted(_STAGE_OVERRIDE_KEYS))} do."
            )
        unknown_keys = set(overrides) - allowed_keys
        if unknown_keys:
            raise ValueError(
                f"'{self.current_stage}' doesn't recognize override(s) {sorted(unknown_keys)}, "
                f"it only accepts {sorted(allowed_keys)}."
            )
        context = {**self.last_context, **overrides}
        # A run started from an uploaded PDF reads the PDF before any URL. A new
        # seed_url on a rerun is a person switching to a website, so the PDF goes;
        # a new document_upload is a person replacing the PDF (or a URL) with
        # another, which the docs stage then reads in place of the URL.
        if overrides.get("seed_url"):
            context.pop("document_upload", None)
        self.run_stage_async(context)
        return {"status": "started", "stage": self.current_stage}

    def add_constraint(self, stage: str, constraint: str, source: str | None = None) -> None:
        """`source` says where it came from when a person did not write it: the
        event carries it, so the chat can tell a fix the validator's errors
        produced from a correction a person typed."""
        self.constraints.setdefault(stage, []).append(constraint)
        data = {"constraint": constraint}
        if source:
            data["source"] = source
        self.record_event("constraint_added", stage, data)

    def set_model(self, model: str | None) -> None:
        """Changes the model for the rest of this run, not just what
        start_pipeline() chose: every subsequent real chat() call a stage
        agent makes (a stage run or a retry) picks this up, since they all
        read self.model fresh each time, not a value snapshotted at
        start_pipeline() time."""
        self.model = model
        self._changed()

    def start_stage_run(self, context: dict) -> dict:
        """Start the current stage running in the background, layering the
        given context onto what's already accumulated (self.last_context) -
        the run_stage tool's real target. Mirrors rerun()'s own
        {**self.last_context, **overrides} merge exactly: the tool's own
        schema documents context as "layered onto its normal context,
        rarely needs anything supplied manually", so a caller that has
        nothing extra to add (the common case, {} - confirmed for real:
        this is what the orchestrator's own run_stage tool sends whenever
        the LLM has no override in mind) must not wipe every prior stage's
        real output. Before this merge, a manual-start stage (psm/atl/
        acceleo) begun this way ran against whatever bare dict the caller
        passed as its ENTIRE context, discarding pim_output/psm_output/
        atl_output/etc. that review() had just correctly assembled into
        self.last_context moments earlier - confirmed for real: a live run's
        own atl_output reached the generation stage as an empty string after
        going through exactly this path with context={}."""
        merged_context = {**self.last_context, **context}
        self.run_stage_async(merged_context)
        return {"status": "started", "stage": self.current_stage}

    def start_claimed_stage_run(self, context: dict) -> dict:
        """Same as start_stage_run(), for a caller that has already claimed
        busy on this instance itself (see claim_busy()) and so must not
        claim it again through run_stage_async()'s own claim. This is what
        runs.start_pipeline() uses: it has to claim busy before it even
        decides whether to reuse this instance or reset it, earlier than
        start_stage_run()'s own claim would happen."""
        self._spawn_stage_thread(context)
        return {"status": "started", "stage": self.current_stage}

    def advance_stage(self) -> str | None:
        self.current_stage_index += 1
        return self.current_stage

    def _validate_review(self, stage_id: str, approved: bool, correction: str | None) -> None:
        """A stale or hallucinated stage_id, or an approval=False with no
        correction, can't silently corrupt pipeline state. Nor can approving
        a stage that hasn't actually produced a fresh output yet — still
        running, never started, or its last real attempt failed — since
        there'd be nothing real for the human to have reviewed."""
        if stage_id != self.current_stage:
            raise ValueError(
                f"'{stage_id}' is not the current pending stage (current: {self.current_stage!r})."
            )
        if approved and self.last_completed_stage != stage_id:
            raise ValueError(
                f"Cannot approve '{stage_id}': it hasn't completed successfully yet (still "
                f"running, never started, or its last attempt failed). Rerun it first."
            )
        if not approved and not correction:
            raise ValueError("correction is required when approved is False.")

    def record_review(self, stage_id: str, approved: bool, correction: str | None = None) -> dict:
        """Validates and records a review_approved/review_rejected event. On
        approval, returns the next stage's context WITHOUT running it, so the
        caller decides whether/when to start that run (review(), below,
        starts it immediately; a caller that just wants the state transition
        without triggering a run can call this directly)."""
        self._validate_review(stage_id, approved, correction)
        self.record_event("review_approved" if approved else "review_rejected", stage_id, {
            "correction": correction,
        })
        if approved:
            approved_output = self.last_output
            next_stage = self.advance_stage()
            if next_stage is None:
                return {"status": "complete"}
            next_context = {**self.last_context, f"{stage_id}_output": approved_output}
            return {"status": "advanced", "stage": next_stage, "context": next_context}
        self.add_constraint(stage_id, correction)
        return {"status": "rerun", "stage": stage_id}

    def review(self, stage_id: str, approved: bool, correction: str | None = None) -> dict:
        """Records a review decision and, if it advances the pipeline, starts
        the next stage running in the background right away - UNLESS that
        next stage is in _REQUIRES_MANUAL_START, in which case this stores
        its real, already-computed context (so a later rerun()/Retry click
        has the right context to run with) but deliberately does not start
        it: a stage with a real, editable prompt gets a real pause here, so
        a human can review or edit that prompt before its very first real
        attempt ever fires, not only after seeing a first result. Used by
        both /review and the stage_result tool, the only difference between
        a human clicking Approve/Reject and an LLM deciding to call
        stage_result is who's asking.

        claim_busy() runs first, before record_review() touches anything, for
        every outcome, not just one that starts a stage: two near-simultaneous
        review() calls on the same stage (a double-click, a client retry, the
        orchestrator and a human both acting) must not both mutate state, or a
        rejection could double the recorded correction, and approving the
        final stage could double-advance past it — this is the exact same
        double-submit hazard claim_busy() already exists to close for every
        other mutating path, not something a rejection or a final approval is
        exempt from just because neither one starts a stage on its own. The
        claim is released here for a review that doesn't start a stage (a
        rejection, completing the run, or a manual-start pause); for one that
        spawns a background thread, that worker releases it when the stage
        finishes.

        Known, deliberately unhandled: once record_review() succeeds (the
        approval and advance are now real, recorded history), a
        _spawn_stage_thread() failure — Thread.start() itself raising under
        OS thread-resource exhaustion, not a validation error — still
        releases busy (below) but doesn't unwind the advance/event already
        recorded. EventLog is an append-only record of what genuinely
        happened, not a place to un-happen something once it has, and a
        failure at this exact point means the whole process is likely
        already in real trouble regardless — a human can still see the true
        state via GET /events and rerun the stage directly."""
        self.claim_busy()
        started = False
        try:
            result = self.record_review(stage_id, approved, correction)
            if result["status"] == "advanced":
                if result["stage"] in _REQUIRES_MANUAL_START:
                    self.last_context = result["context"]
                    return {"status": "advanced_pending", "stage": result["stage"]}
                self._spawn_stage_thread(result["context"])
                started = True
                return {"status": "started", "stage": result["stage"]}
            return result
        finally:
            if not started:
                self.release_busy()

    def record_event(self, event_type: str, stage: str | None, data: dict | None = None) -> dict:
        """Appends a raw fact about this run and returns it, via this run's
        own EventLog. Nothing else: no reaction, no narration, no LLM call.
        This module only reports what happened; turning that into a
        human-readable comment is orchestrator's job, done by polling
        GET /events. Tells whoever keeps this run (on_change) that it changed."""
        event = self.event_log.record(event_type, stage, data)
        self._changed()
        return event

    def claim_busy(self) -> None:
        """Atomically mark this run as executing a stage, or raise BusyError
        if it already is. Called before any state change by every operation
        that starts a stage (run_stage_async(), review()) and by
        /docs/extend, so a request that got past a route handler's
        pre-flight `if run.busy` check still can't race a stage start."""
        with self._busy_lock:
            if self.busy:
                raise BusyError("a stage run is already in flight for this run")
            self.busy = True

    def release_busy(self, *, changed: bool = True) -> None:
        """Clear the busy claim. Called by _run_stage_worker() when a stage
        run finishes, and by a claim_busy() caller that turns out not to
        start a stage after all (a rejected review, /docs/extend's own
        fetch-and-append)."""
        with self._busy_lock:
            self.busy = False
        # An operation ends here. State it changed after its last event (an
        # approval that pauses the next stage) is saved now.
        if changed:
            self._changed()

    def _spawn_stage_thread(self, context: dict) -> None:
        """Runs the current stage's agent on a daemon thread. Assumes the
        caller already holds the busy claim (via claim_busy()) - the thread
        releases it when it finishes."""
        self._last_thread = threading.Thread(target=self._run_stage_worker, args=(context,), daemon=True)
        self._last_thread.start()

    def run_stage_async(self, context: dict) -> None:
        """Claims the run busy (raising BusyError if it already is) and
        starts the current stage's agent on a background thread, then
        returns. The only way a stage ever starts running from /start,
        /rerun and /stage/run — none has its own copy of "run it in the
        background." review() claims busy itself (before it advances the
        pipeline) and calls _spawn_stage_thread() directly instead, so it
        doesn't double-claim here. Claiming before the thread starts means a
        poller can never observe a run that's already been triggered as
        not-busy."""
        self.claim_busy()
        self._spawn_stage_thread(context)

    def _run_stage_worker(self, context: dict) -> None:
        stage = self.current_stage
        # Set before the event, so the saved run holds the context this attempt
        # runs with.
        self.last_context = context
        try:
            self.record_event("call_started", stage, context)
            try:
                result = self.run_stage(context)
                self.record_event("call_completed", stage, result)
            except Exception as e:
                # A raised exception's own optional "extra" attribute (a
                # dict) rides along into call_failed's own data, the same
                # (output, extra) exception run_stage() already applies to
                # a successful result - a stage whose real failure still
                # produced a real, useful partial artifact (e.g.
                # generation's own psm_instance when ATL succeeded but
                # Acceleo then failed - see stages/generation/agent.py's
                # own docstring) has somewhere real to put it, instead of
                # every failure being reduced to a bare error string.
                # getattr()'s own default means an ordinary exception with
                # no such attribute (every stage's failures until now)
                # behaves exactly as before.
                extra = getattr(e, "extra", None) or {}
                self.record_event("call_failed", stage, {"error": str(e), **extra})
        finally:
            self.release_busy()
