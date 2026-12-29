"""The generic, stage-agnostic pipeline-lifecycle routes: operate on
"whichever stage is current," not any specific stage's own real
capability, so they carry no per-stage awareness (mirrors the same
generic/stage-specific split orchestrator's own declared tools use).

Every endpoint either calls a real registry-level function from runs.py
(list_runs, reset_pipeline, resume_run, start_pipeline — genuine "which run
is current, run history" bookkeeping) or operates on the current run
directly via runs.current(), calling IntegrationRun's own real methods
(review, rerun, add_constraint, ...) — runs.py deliberately doesn't
duplicate any of those as its own proxy functions, see its own module
docstring. Plus the validation that used to live in orchestrator/main.py:
the busy guard and the /rerun stage-mismatch check both live here, since a
check made in one process before a mutating call to a different process is
a real race, not just a relocation.
"""
import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from clients.agent_service_errors import AgentServiceError
from cicd_platform_builder import pipeline, runs, stages
from cicd_platform_builder.pipeline import BusyError

router = APIRouter()

_BUSY_DETAIL = "A stage is still running, try again shortly."


class StartRequest(BaseModel):
    platform_description: str
    # Not needed when crawl is false: the documentation is then the schema alone.
    seed_url: str = ""
    model: str | None = None
    # The name /docs/pdf-uploads returned: the run reads that PDF's text instead of
    # crawling seed_url, which may then be empty.
    document_upload: str | None = None
    hint: str | None = None
    exclude_urls: list[str] | None = None
    max_pages: int | None = Field(default=None, ge=1)
    max_depth: int | None = Field(default=None, ge=1)
    force_refresh: bool | None = None
    mock: bool | None = None
    schema_url: str | None = None
    schema_in_docs: bool | None = None
    crawl: bool | None = None

    @model_validator(mode="after")
    def _needs_something_to_document(self):
        if not self.seed_url and not self.document_upload and self.crawl is not False and not self.mock:
            raise ValueError(
                "seed_url is needed unless document_upload is set (an uploaded PDF), crawl is false "
                "(a run on the schema alone) or mock is true."
            )
        return self


class ReviewRequest(BaseModel):
    approved: bool
    correction: str | None = None


class RerunOverrides(BaseModel):
    """One shared shape for every stage's rerun overrides, even though most
    fields are docs-specific (retrieval's real /fetch parameters) - see
    pipeline.py's own _STAGE_OVERRIDE_KEYS for exactly which stage
    recognizes which field; an override this model allows but the current
    stage doesn't recognize still raises there. `mock` is the one field two
    stages share: docs skips the real crawl, psm skips the real LLM call -
    each stage's own agent reads it from context, this model just carries it.
    `schema_url` is the platform's JSON Schema: the generation stage checks its
    output against it (without one, against the best one found for the
    platform), and docs adds it to the documentation only when `schema_in_docs`
    is true, cut down to fit when it is too long. `crawl` false makes that
    schema the whole documentation, with no crawl. `document_upload` replaces
    the documentation with another uploaded PDF (the name /docs/pdf-uploads
    returned), before docs is approved."""

    seed_url: str | None = None
    document_upload: str | None = None
    hint: str | None = None
    exclude_urls: list[str] | None = None
    max_pages: int | None = Field(default=None, ge=1)
    max_depth: int | None = Field(default=None, ge=1)
    force_refresh: bool | None = None
    mock: bool | None = None
    schema_url: str | None = None
    schema_in_docs: bool | None = None
    crawl: bool | None = None


class RerunRequest(BaseModel):
    overrides: RerunOverrides | None = None


class ConstraintRequest(BaseModel):
    constraint: str


class StageRunRequest(BaseModel):
    context: dict


class ModelRequest(BaseModel):
    model: str | None = None


class ForkRequest(BaseModel):
    source_run_id: str
    from_stage: str


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/events")
def events_endpoint(since_index: int = 0, run_id: str | None = None):
    """The run's events from since_index on (the current run's when run_id is
    left out), with where they start (offset) and how many the run has in all
    (total), so a poller asks only for what it has not seen."""
    run_id = run_id or runs.current_run_id()
    result = runs.get_run_events(run_id, since_index)
    if result is None:
        raise HTTPException(status_code=404, detail=f"No run with id {run_id!r}")
    return {"run_id": run_id, **result}


@router.get("/status")
def status_endpoint():
    """Cheap current-state check, no events array — used by orchestrator's
    rerun_stage tool wrapper (which needs the real current stage to build
    POST /rerun/{stage_id}'s path, since the tool itself is never told one)
    and anything else that just needs "what's current," not the full log."""
    run = runs.current()
    return {
        "run_id": run.run_id,
        "current_stage": run.current_stage,
        "busy": run.busy,
        "model": run.model,
        "is_current": True,
    }


@router.get("/stages")
def stages_endpoint():
    """Static pipeline metadata: orchestrator fetches this once and caches
    it, rather than duplicating STAGES/STAGE_DESCRIPTIONS as a second,
    hardcoded copy that could drift from this, the real source. `details`
    carries the fuller per-stage shape (input/output/real) from
    stages.STAGE_DETAILS, for a UI to explain a stage to a human rather
    than just narrate it to an LLM."""
    return {
        "stages": pipeline.STAGES,
        "descriptions": stages.STAGE_DESCRIPTIONS,
        "details": {stage: vars(info) for stage, info in stages.STAGE_DETAILS.items()},
    }


@router.get("/runs")
def runs_endpoint():
    return runs.list_runs()


@router.delete("/runs/{run_id}")
def delete_run_endpoint(run_id: str):
    """Removes a past run for good, with the files of its attempts. 404 for an
    unknown run, 409 for the current run (restart it or open another first), a
    busy one, or a run a platform was published from (the journal keeps it), and
    502 when the journal cannot be reached."""
    try:
        runs.delete_run(run_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except runs.CurrentRunError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    except AgentServiceError as e:
        # The journal's own refusal, with its reason.
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="The journal is unavailable, try again shortly.")
    return {"deleted": run_id}


@router.post("/model")
def model_endpoint(request: ModelRequest):
    """Changes the model for the rest of the run, not just what /start chose,
    every subsequent real chat() call picks this up. None means ai-layer's
    own automatic routing."""
    runs.current().set_model(request.model)
    return {"model": request.model}


@router.post("/start", status_code=202)
def start_endpoint(request: StartRequest):
    # start_pipeline() may reuse the current run in place (see its own
    # docstring) instead of always swapping in a brand-new IntegrationRun,
    # but never while the current run is busy — without this guard, a
    # start mid-run would either kick off a second stage run against the
    # same still-executing run (the reuse case) or silently orphan the old
    # run's background thread (the reset case), instead of rejecting the
    # request.
    if runs.current().busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    docs_options = request.model_dump(
        include={"document_upload", "hint", "exclude_urls", "max_pages", "max_depth", "force_refresh", "mock", "schema_url", "schema_in_docs", "crawl"},
        exclude_none=True,
    )
    try:
        return runs.start_pipeline(request.platform_description, request.seed_url, request.model, docs_options)
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)


@router.post("/reset")
def reset_endpoint():
    """Replaces the current run with a fresh, blank one — the empty-state
    counterpart to /start, and the "give up on this one" counterpart to
    /resume below. The old run isn't deleted, reset_pipeline() keeps it in
    the run history, it just stops being current."""
    if runs.current().busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    try:
        runs.reset_pipeline()
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    return {"status": "reset"}


@router.post("/resume/{run_id}")
def resume_endpoint(run_id: str):
    """Makes a past run current again, so it can be approved/retried/messaged
    like any other live run, picking up exactly where it left off. 404 for
    an unknown run_id."""
    if runs.current().busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    try:
        return runs.resume_run(run_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)


@router.post("/fork")
def fork_endpoint(request: ForkRequest):
    """Starts a genuinely new run, seeded with a past run's own real output
    up to (not including) from_stage, then pauses there pending a human's
    review, same as any other manual-start stage — the real target for "the
    problem was actually in an earlier stage, let me fix that one instead
    of redoing the whole pipeline." source_run itself is untouched, its own
    real history (including its own failure) stays exactly as it happened.
    404 for an unknown source_run_id, 400 for a from_stage that isn't a
    real stage, or one source_run never actually reached."""
    if runs.current().busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    if runs.get_run(request.source_run_id) is None:
        raise HTTPException(status_code=404, detail=f"No run with id {request.source_run_id!r}")
    try:
        return runs.fork_run(request.source_run_id, request.from_stage)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)


@router.post("/review/{stage_id}")
def review_endpoint(stage_id: str, request: ReviewRequest):
    if runs.current().busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    try:
        result = runs.current().review(stage_id, request.approved, request.correction)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    if result["status"] == "started":
        return JSONResponse(status_code=202, content=result)
    return result


@router.post("/rerun/{stage_id}", status_code=202)
def rerun_endpoint(stage_id: str, request: RerunRequest | None = None):
    run = runs.current()
    if run.busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    if stage_id != run.current_stage:
        raise HTTPException(
            status_code=400,
            detail=f"'{stage_id}' is not the current pending stage (current: {run.current_stage!r}).",
        )
    overrides = request.overrides.model_dump(exclude_none=True) if request and request.overrides else {}
    try:
        return run.rerun(overrides)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)


@router.post("/constraint/{stage}")
def constraint_endpoint(stage: str, request: ConstraintRequest):
    """Records a correction against a stage without rerunning it — the
    add_constraint tool's real HTTP target. The correction is folded into
    that stage's prompt automatically the next time it runs (via POST
    /rerun, or the pipeline advancing into it)."""
    runs.current().add_constraint(stage, request.constraint)
    return {"status": "recorded", "stage": stage}


@router.post("/stage/run", status_code=202)
def stage_run_endpoint(request: StageRunRequest):
    """Starts the CURRENT pending stage running with new context — the
    run_stage tool's real HTTP target. No {stage_id} in the path: the tool
    itself is never told one, "current stage" is resolved server-side, same
    as it always has been."""
    if runs.current().busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    try:
        return runs.current().start_stage_run(request.context)
    except BusyError:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
