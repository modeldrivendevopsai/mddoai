from contextlib import asynccontextmanager

import httpx
from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, model_validator

import assistant
import chat_log
from chat_store import ChatStore
from clients import ai_layer_client, cicd_platform_builder_client, journal_client
from clients.agent_service_errors import AgentServiceError
from clients.cicd_platform_builder_client import CicdPlatformBuilderError
from run_removal import remove_run

# Every new raw pipeline event chat_log notices gets narrated via the
# wired-in reactor (see chat_log.set_reactor()'s own docstring for why this
# is late-bound rather than a direct import both ways). Wired explicitly at
# startup, not as a side effect of importing assistant.py elsewhere.
chat_log.set_reactor(assistant.react_to_event)


@asynccontextmanager
async def lifespan(app: FastAPI):
    chat_log.load_saved(ChatStore())
    yield


app = FastAPI(title="MDDOAI Orchestrator", lifespan=lifespan)


@app.exception_handler(CicdPlatformBuilderError)
def cicd_platform_builder_error_handler(request: Request, exc: CicdPlatformBuilderError):
    """cicd_platform_builder's own busy/stale-stage/unknown-run errors, caught
    once here instead of a try/except at every endpoint below: this is what
    lets every endpoint stay a plain, thin forwarding call. Reconstructs
    the real status code and message cicd_platform_builder itself reported,
    rather than degrading to a generic httpx error string."""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(AgentServiceError)
def journal_error_handler(request: Request, exc: AgentServiceError):
    """The journal's own refusals (an unknown platform, a platform that came
    with the stack), passed on with the status and reason it gave."""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.get("/health")
def health():
    return {"status": "ok"}


class StartRequest(BaseModel):
    platform_description: str
    # Not needed when crawl is false: the documentation is then the schema alone.
    seed_url: str = ""
    model: str | None = None
    # The name /docs/pdf-uploads returned: the run reads that PDF instead of
    # crawling seed_url.
    document_upload: str | None = None
    # Same shape as RerunOverrides below — the docs stage's real retrieval
    # parameters, settable at start time too, not just on a retry.
    hint: str | None = None
    exclude_urls: list[str] | None = None
    max_pages: int | None = Field(default=None, ge=1)
    max_depth: int | None = Field(default=None, ge=1)
    force_refresh: bool | None = None
    # Skips the real crawl entirely, the docs stage returns canned
    # placeholder output instead — for local dev, where a real crawl is
    # slow enough to make iterating on the rest of the pipeline painful.
    mock: bool | None = None
    # The platform's JSON Schema: generation checks its output against it,
    # and docs adds it to the documentation only when schema_in_docs is true.
    # crawl false makes the schema the whole documentation, with no crawl.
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
    seed_url: str | None = None
    # Another uploaded PDF (the name /docs/pdf-uploads returned) in place of
    # the run's documentation.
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


class SchemaFindRequest(BaseModel):
    platform_name: str
    documentation_url: str | None = None


class MessageRequest(BaseModel):
    message: str


class ModelRequest(BaseModel):
    model: str | None = None


@app.get("/events")
def events_endpoint(since_index: int = 0, run_id: str | None = None):
    return chat_log.get_events(run_id=run_id, since_index=since_index)


@app.get("/runs")
def runs_endpoint():
    return cicd_platform_builder_client.list_runs()


@app.post("/model")
def model_endpoint(request: ModelRequest):
    """Changes the model for the rest of the run, not just what /start chose,
    every subsequent real chat() call picks this up. None means ai-layer's
    own automatic routing."""
    return cicd_platform_builder_client.set_model(request.model)


@app.post("/start", status_code=202)
def start_endpoint(request: StartRequest):
    docs_options = request.model_dump(
        include={"document_upload", "hint", "exclude_urls", "max_pages", "max_depth", "force_refresh", "mock", "schema_url", "schema_in_docs", "crawl"},
        exclude_none=True,
    )
    return cicd_platform_builder_client.start_pipeline(
        request.platform_description, request.seed_url, request.model, docs_options
    )


@app.post("/schemas/find")
def find_schemas_endpoint(request: SchemaFindRequest):
    """The JSON Schemas SchemaStore's catalog lists for a platform, best first,
    for the start form to offer. Changes nothing."""
    try:
        return cicd_platform_builder_client.find_schemas(request.platform_name, request.documentation_url)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="The schema catalog could not be searched, try again shortly.")


@app.post("/reset")
def reset_endpoint():
    """Replaces the current run with a fresh, blank one — the empty-state
    counterpart to /start, and the "give up on this one" counterpart to
    /resume below. The old run isn't deleted, cicd_platform_builder keeps it
    in its own run history, it just stops being current."""
    return cicd_platform_builder_client.reset_pipeline()


@app.post("/resume/{run_id}")
def resume_endpoint(run_id: str):
    """Makes a past run current again, so it can be approved/retried/
    messaged like any other live run, picking up exactly where it left
    off. 404 for an unknown run_id, surfaced via CicdPlatformBuilderError."""
    return cicd_platform_builder_client.resume_run(run_id)


@app.delete("/runs/{run_id}")
def delete_run_endpoint(run_id: str):
    """Deletes a past run for good: its history, its chat and the files of its
    attempts, the same action as the delete_run chat tool. 404 for an unknown
    run, 409 for the current run or a run a platform was published from, with
    the reason, surfaced via CicdPlatformBuilderError."""
    return remove_run(run_id)


class ForkRequest(BaseModel):
    source_run_id: str
    from_stage: str


@app.post("/fork")
def fork_endpoint(request: ForkRequest):
    """Starts a genuinely new run seeded with a past run's own real output
    up to (not including) from_stage, then pauses there pending review -
    the real target for "the problem was actually in an earlier stage, let
    me fix that one instead of redoing the whole pipeline." source_run
    itself is untouched. 404 for an unknown source_run_id, 400 for a stage
    that isn't real or that source_run never actually reached, both
    surfaced via CicdPlatformBuilderError."""
    return cicd_platform_builder_client.fork_run(request.source_run_id, request.from_stage)


class PublishRequest(BaseModel):
    name: str | None = None
    output_filename: str | None = None
    # MAJOR.MINOR.PATCH. Unset means the patch after the platform's highest version.
    version: str | None = None
    # The run the page shows. Publishing is refused if it is no longer the current one.
    run_id: str | None = None


@app.get("/publish")
def publish_defaults_endpoint():
    """What /publish would use for the current run when given nothing."""
    return cicd_platform_builder_client.get_publish_defaults()


@app.post("/publish")
def publish_endpoint(request: PublishRequest):
    """Publishes the current, completed run's platform: the same action as the
    publish_platform chat tool."""
    try:
        return cicd_platform_builder_client.publish(request.name, request.output_filename, request.run_id, request.version)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Publishing is unavailable right now, try again shortly.")


_PLATFORMS_UNAVAILABLE = "The platforms cannot be reached right now, try again shortly."


@app.get("/platforms")
def list_platforms_endpoint():
    """Each platform at its latest version, with the versions it has and whether
    it was published from a run (which is what can be purged)."""
    try:
        return {"platforms": journal_client.list_platforms()}
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=_PLATFORMS_UNAVAILABLE)


@app.get("/platforms/{platform_id}")
def read_platform_endpoint(platform_id: str, version: str | None = None):
    """One platform at the version asked for (its latest when none is named): the
    record the list shows, plus the metamodel, transformation and template
    texts, and the run it was published from when it was published."""
    try:
        platform = journal_client.get_platform(platform_id, version)
    except ValueError:
        # A name that cannot be one part of an address (such as "..") names nothing.
        platform = None
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=_PLATFORMS_UNAVAILABLE)
    if platform is None:
        which = f" version {version}" if version else ""
        raise HTTPException(status_code=404, detail=f"No platform '{platform_id}'{which}.")
    return platform


@app.delete("/platforms/{platform_id}")
def purge_platform_endpoint(platform_id: str):
    """Purges every version of a published platform: the same action as the
    purge_platform chat tool with no version. A platform that came with the
    stack is refused with 409."""
    try:
        return {"purged": journal_client.purge_platform(platform_id)}
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=_PLATFORMS_UNAVAILABLE)


@app.delete("/platforms/{platform_id}/versions/{version}")
def purge_platform_version_endpoint(platform_id: str, version: str):
    """Purges one version of a published platform: the same action as the
    purge_platform chat tool with a version."""
    try:
        return {"purged": journal_client.purge_platform(platform_id, version)}
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=_PLATFORMS_UNAVAILABLE)


@app.get("/providers")
def providers_endpoint():
    return ai_layer_client.list_providers()


# The Settings screen's keys and chain, kept by ai-layer. Only these top-level
# paths pass through, and no "." or ".." segment, which httpx would resolve
# (keys/../chat is /chat), so this can't become a way to reach ai-layer's /chat.
_SETTINGS_PATHS = {"keys", "chain", "provider-types", "usage"}
_AI_LAYER_UNAVAILABLE = "The settings cannot be reached right now, try again shortly."


@app.api_route("/settings/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
def settings_endpoint(path: str, request: Request, body: dict | None = Body(default=None)):
    """Add, replace and delete keys, and add, reorder, switch off and test
    chain entries: the same real actions as ai-layer's own endpoints."""
    segments = path.split("/")
    if segments[0] not in _SETTINGS_PATHS or any(s in (".", "..") for s in segments):
        raise HTTPException(status_code=404, detail=f"No settings at '{path}'.")
    try:
        query = f"?{request.url.query}" if request.url.query else ""
        status, content = ai_layer_client.settings_request(request.method, f"{path}{query}", body)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=_AI_LAYER_UNAVAILABLE)
    if content is None:
        return Response(status_code=status)
    return JSONResponse(status_code=status, content=content)


@app.get("/stages")
def stages_endpoint():
    """Static pipeline metadata (stage list, LLM-narration descriptions,
    and the fuller per-stage input/output/real detail) - a thin proxy to
    cicd_platform_builder's own real GET /stages, the same shape
    tools.stage_metadata() already fetches for the system prompt, exposed
    here too so the UI can explain a stage to a human, not just narrate it
    to an LLM."""
    return cicd_platform_builder_client.get_stage_metadata()


@app.post("/review/{stage_id}")
def review_endpoint(stage_id: str, request: ReviewRequest):
    result = cicd_platform_builder_client.review(stage_id, request.approved, request.correction)
    if result["status"] == "started":
        return JSONResponse(status_code=202, content=result)
    return result


@app.post("/rerun/{stage_id}", status_code=202)
def rerun_endpoint(stage_id: str, request: RerunRequest | None = None):
    overrides = request.overrides.model_dump(exclude_none=True) if request and request.overrides else None
    return cicd_platform_builder_client.rerun_stage(stage_id, overrides)


@app.post("/message", status_code=202)
def message_endpoint(request: MessageRequest, background_tasks: BackgroundTasks):
    # Answered after this response goes out, since an answer can outlast
    # any proxy's request timeout; the reply arrives through GET /events.
    # FastAPI's BackgroundTasks is enough here: one answer runs at a time, so
    # it holds at most one of Starlette's shared request threads.
    # 409 while the previous message is still being answered.
    #
    # Deliberately no stage-busy pre-check here, unlike every endpoint above:
    # a message that doesn't need a tool (a status question, small talk)
    # should still get a reply even while a stage is running. Any tool call
    # that WOULD mutate state still hits the real busy guard, inside
    # tool_calling.dispatch_tool()'s own per-call try/except, surfaced as
    # that step's own {"error": ...} result rather than blocking the whole
    # message.
    try:
        answer = assistant.accept_message(request.message)
    except chat_log.ReplyInProgressError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    background_tasks.add_task(answer)
    return {"status": "accepted"}


# --- Run/attempt introspection ---------------------------------------------------
# Generic, stage-agnostic: thin proxy to cicd_platform_builder's own
# /runs/{run_id}/manifest and /runs/{run_id}/{stage}/{attempt}.
# CicdPlatformBuilderError (404 for an unknown run/attempt) is handled once,
# above, by cicd_platform_builder_error_handler - no try/except needed here.


_HISTORY_UNAVAILABLE = "The run's history cannot be reached right now, try again shortly."


@app.get("/runs/{run_id}/manifest")
def manifest_endpoint(run_id: str):
    try:
        return {"attempts": cicd_platform_builder_client.get_run_manifest(run_id)}
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=_HISTORY_UNAVAILABLE)


@app.get("/runs/{run_id}/evolution")
def evolution_endpoint(run_id: str):
    try:
        return cicd_platform_builder_client.get_run_evolution(run_id)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail=_HISTORY_UNAVAILABLE)


@app.get("/runs/{run_id}/{stage}/{attempt}")
def attempt_endpoint(run_id: str, stage: str, attempt: str):
    return cicd_platform_builder_client.get_attempt(run_id, stage, attempt)


# --- Prompt-constraints CRUD (psm/atl/acceleo) -----------------------------------------
# Each of these three real, separate services (psm_agent, atl_agent,
# acceleo_agent) exposes an identically-shaped prompt-constraints surface,
# reached through cicd_platform_builder's own matching /psm, /atl, /acceleo
# proxy routes (see clients/cicd_platform_builder_client.py's own
# get_psm_prompt_constraints/get_atl_prompt_constraints/get_acceleo_prompt_constraints
# etc.). One shared request-body shape per concern below (all three
# services' real config schema is identical), one endpoint group per
# prefix - ui-host never reaches cicd_platform_builder directly, only through
# this service, the same rule every other endpoint above already follows.


class SaveConfigRequest(BaseModel):
    # No system_prompt field: a config's own first "text" attachment IS
    # the system message (see each real service's own PromptConstraintsBody,
    # the real schema this pass-through mirrors). No learned_constraints
    # field either: those live in their own separate, never-reverted
    # store, not in what Save/Preview's own body carries.
    attachments: list[dict]


class LearnedConstraintsRequest(BaseModel):
    constraints: list[str]


class RemoveLearnedConstraintRequest(BaseModel):
    constraint: str


class ReorderLearnedConstraintsRequest(BaseModel):
    constraints: list[str]


class PromoteConstraintsRequest(BaseModel):
    constraints: list[str]


# --- psm ---


@app.get("/psm/prompt-constraints/{name}")
def psm_get_prompt_constraints_endpoint(name: str):
    return cicd_platform_builder_client.get_psm_prompt_constraints(name)


@app.put("/psm/prompt-constraints/{name}")
def psm_save_prompt_constraints_endpoint(name: str, request: SaveConfigRequest):
    return cicd_platform_builder_client.save_psm_prompt_constraints(name, request.model_dump())


@app.get("/psm/prompt-constraints/{name}/history")
def psm_prompt_constraints_history_endpoint(name: str):
    return {"versions": cicd_platform_builder_client.get_psm_prompt_constraints_history(name)}


@app.get("/psm/prompt-constraints/{name}/diff")
def psm_prompt_constraints_diff_endpoint(name: str, a: str, b: str):
    return cicd_platform_builder_client.diff_psm_prompt_constraints_versions(name, a, b)


@app.post("/psm/prompt-constraints/{name}/restore/{version}")
def psm_restore_prompt_constraints_endpoint(name: str, version: str):
    return cicd_platform_builder_client.restore_psm_prompt_constraints_version(name, version)


@app.get("/psm/prompt-constraints/{name}/check-references")
def psm_check_prompt_constraints_references_endpoint(name: str):
    return {"broken": cicd_platform_builder_client.check_psm_prompt_constraints_references(name)}


@app.post("/psm/prompt-constraints/{name}/preview")
def psm_preview_prompt_constraints_endpoint(name: str, request: SaveConfigRequest | None = None):
    return cicd_platform_builder_client.preview_psm_prompt_constraints(name, request.model_dump() if request is not None else None)


@app.post("/psm/prompt-constraints/{name}/learned-constraints")
def psm_add_learned_constraints_endpoint(name: str, request: LearnedConstraintsRequest):
    return cicd_platform_builder_client.add_psm_learned_constraints(name, request.constraints)


@app.delete("/psm/prompt-constraints/{name}/learned-constraints")
def psm_remove_learned_constraint_endpoint(name: str, request: RemoveLearnedConstraintRequest):
    return cicd_platform_builder_client.remove_psm_learned_constraint(name, request.constraint)


@app.put("/psm/prompt-constraints/{name}/learned-constraints/reorder")
def psm_reorder_learned_constraints_endpoint(name: str, request: ReorderLearnedConstraintsRequest):
    return cicd_platform_builder_client.reorder_psm_learned_constraints(name, request.constraints)


@app.get("/psm/available-files")
def psm_available_files_endpoint():
    return {"files": cicd_platform_builder_client.list_psm_available_files()}


@app.get("/psm/resolve-mode")
def psm_resolve_mode_endpoint(platform_description: str):
    return cicd_platform_builder_client.resolve_psm_mode(platform_description)


@app.post("/docs/pdf-uploads")
def docs_upload_pdf_endpoint(file: UploadFile):
    """Documentation uploaded as a PDF, for a run to start from instead of a URL.
    A plain def, so the blocking call runs in a worker thread, not the event loop."""
    content = file.file.read()
    return cicd_platform_builder_client.upload_docs_pdf(file.filename or "document.pdf", content)


@app.post("/psm/attachment-uploads")
async def psm_upload_attachment_endpoint(file: UploadFile):
    content = await file.read()
    return {"path": cicd_platform_builder_client.upload_psm_attachment_file(file.filename or "upload", content)}


@app.post("/psm/promote-constraints")
def psm_promote_constraints_endpoint(request: PromoteConstraintsRequest):
    return cicd_platform_builder_client.promote_psm_constraints(request.constraints)


# --- atl ---


@app.get("/atl/prompt-constraints/{name}")
def atl_get_prompt_constraints_endpoint(name: str):
    return cicd_platform_builder_client.get_atl_prompt_constraints(name)


@app.put("/atl/prompt-constraints/{name}")
def atl_save_prompt_constraints_endpoint(name: str, request: SaveConfigRequest):
    return cicd_platform_builder_client.save_atl_prompt_constraints(name, request.model_dump())


@app.get("/atl/prompt-constraints/{name}/history")
def atl_prompt_constraints_history_endpoint(name: str):
    return {"versions": cicd_platform_builder_client.get_atl_prompt_constraints_history(name)}


@app.get("/atl/prompt-constraints/{name}/diff")
def atl_prompt_constraints_diff_endpoint(name: str, a: str, b: str):
    return cicd_platform_builder_client.diff_atl_prompt_constraints_versions(name, a, b)


@app.post("/atl/prompt-constraints/{name}/restore/{version}")
def atl_restore_prompt_constraints_endpoint(name: str, version: str):
    return cicd_platform_builder_client.restore_atl_prompt_constraints_version(name, version)


@app.get("/atl/prompt-constraints/{name}/check-references")
def atl_check_prompt_constraints_references_endpoint(name: str):
    return {"broken": cicd_platform_builder_client.check_atl_prompt_constraints_references(name)}


@app.post("/atl/prompt-constraints/{name}/preview")
def atl_preview_prompt_constraints_endpoint(name: str, request: SaveConfigRequest | None = None):
    return cicd_platform_builder_client.preview_atl_prompt_constraints(name, request.model_dump() if request is not None else None)


@app.post("/atl/prompt-constraints/{name}/learned-constraints")
def atl_add_learned_constraints_endpoint(name: str, request: LearnedConstraintsRequest):
    return cicd_platform_builder_client.add_atl_learned_constraints(name, request.constraints)


@app.delete("/atl/prompt-constraints/{name}/learned-constraints")
def atl_remove_learned_constraint_endpoint(name: str, request: RemoveLearnedConstraintRequest):
    return cicd_platform_builder_client.remove_atl_learned_constraint(name, request.constraint)


@app.put("/atl/prompt-constraints/{name}/learned-constraints/reorder")
def atl_reorder_learned_constraints_endpoint(name: str, request: ReorderLearnedConstraintsRequest):
    return cicd_platform_builder_client.reorder_atl_learned_constraints(name, request.constraints)


@app.get("/atl/available-files")
def atl_available_files_endpoint():
    return {"files": cicd_platform_builder_client.list_atl_available_files()}


@app.post("/atl/attachment-uploads")
async def atl_upload_attachment_endpoint(file: UploadFile):
    content = await file.read()
    return {"path": cicd_platform_builder_client.upload_atl_attachment_file(file.filename or "upload", content)}


@app.post("/atl/promote-constraints")
def atl_promote_constraints_endpoint(request: PromoteConstraintsRequest):
    return cicd_platform_builder_client.promote_atl_constraints(request.constraints)


# --- acceleo ---


@app.get("/acceleo/prompt-constraints/{name}")
def acceleo_get_prompt_constraints_endpoint(name: str):
    return cicd_platform_builder_client.get_acceleo_prompt_constraints(name)


@app.put("/acceleo/prompt-constraints/{name}")
def acceleo_save_prompt_constraints_endpoint(name: str, request: SaveConfigRequest):
    return cicd_platform_builder_client.save_acceleo_prompt_constraints(name, request.model_dump())


@app.get("/acceleo/prompt-constraints/{name}/history")
def acceleo_prompt_constraints_history_endpoint(name: str):
    return {"versions": cicd_platform_builder_client.get_acceleo_prompt_constraints_history(name)}


@app.get("/acceleo/prompt-constraints/{name}/diff")
def acceleo_prompt_constraints_diff_endpoint(name: str, a: str, b: str):
    return cicd_platform_builder_client.diff_acceleo_prompt_constraints_versions(name, a, b)


@app.post("/acceleo/prompt-constraints/{name}/restore/{version}")
def acceleo_restore_prompt_constraints_endpoint(name: str, version: str):
    return cicd_platform_builder_client.restore_acceleo_prompt_constraints_version(name, version)


@app.get("/acceleo/prompt-constraints/{name}/check-references")
def acceleo_check_prompt_constraints_references_endpoint(name: str):
    return {"broken": cicd_platform_builder_client.check_acceleo_prompt_constraints_references(name)}


@app.post("/acceleo/prompt-constraints/{name}/preview")
def acceleo_preview_prompt_constraints_endpoint(name: str, request: SaveConfigRequest | None = None):
    return cicd_platform_builder_client.preview_acceleo_prompt_constraints(name, request.model_dump() if request is not None else None)


@app.post("/acceleo/prompt-constraints/{name}/learned-constraints")
def acceleo_add_learned_constraints_endpoint(name: str, request: LearnedConstraintsRequest):
    return cicd_platform_builder_client.add_acceleo_learned_constraints(name, request.constraints)


@app.delete("/acceleo/prompt-constraints/{name}/learned-constraints")
def acceleo_remove_learned_constraint_endpoint(name: str, request: RemoveLearnedConstraintRequest):
    return cicd_platform_builder_client.remove_acceleo_learned_constraint(name, request.constraint)


@app.put("/acceleo/prompt-constraints/{name}/learned-constraints/reorder")
def acceleo_reorder_learned_constraints_endpoint(name: str, request: ReorderLearnedConstraintsRequest):
    return cicd_platform_builder_client.reorder_acceleo_learned_constraints(name, request.constraints)


@app.get("/acceleo/available-files")
def acceleo_available_files_endpoint():
    return {"files": cicd_platform_builder_client.list_acceleo_available_files()}


@app.post("/acceleo/attachment-uploads")
async def acceleo_upload_attachment_endpoint(file: UploadFile):
    content = await file.read()
    return {"path": cicd_platform_builder_client.upload_acceleo_attachment_file(file.filename or "upload", content)}


@app.post("/acceleo/promote-constraints")
def acceleo_promote_constraints_endpoint(request: PromoteConstraintsRequest):
    return cicd_platform_builder_client.promote_acceleo_constraints(request.constraints)
