"""The generic, stage-agnostic pipeline-lifecycle tools: they operate on
"whichever stage is current," not any specific stage's own abilities, so
they carry no stages= restriction (see tool_calling.Tool's own docstring).
Every impl is an cicd_platform_builder_client function directly, except
rerun_stage and start_pipeline, which each need a small wrapper (see their
own docstrings below) for the same reason: the real REST endpoint groups
the docs stage's structured overrides into one nested object, but a tool
schema exposes them as flat, individually-described parameters for the
LLM.
"""
import tool_calling
from clients import cicd_platform_builder_client


def _docs_overrides(
    hint, exclude_urls, max_pages, max_depth, force_refresh, mock=None, schema_url=None, schema_in_docs=None,
    crawl=None,
) -> dict:
    """Assembles cicd_platform_builder's real RerunOverrides/StartRequest
    override shape from individual tool arguments, dropping anything the
    LLM didn't actually supply. Named for docs, whose real /fetch parameters
    are most of these fields, but `mock` isn't docs-exclusive - psm
    recognizes it too (see cicd_platform_builder's own _STAGE_OVERRIDE_KEYS),
    so the same flat schema still works there: whichever fields the current
    stage doesn't recognize simply never get supplied for it, the LLM's own
    schema description (mock aside) already steers it that way. Shared by
    _rerun_stage_tool and _start_pipeline_tool below since both wrap a REST
    endpoint accepting the identical override fields."""
    overrides = {
        "hint": hint, "exclude_urls": exclude_urls, "max_pages": max_pages,
        "max_depth": max_depth, "force_refresh": force_refresh, "mock": mock,
        "schema_url": schema_url, "schema_in_docs": schema_in_docs, "crawl": crawl,
    }
    return {k: v for k, v in overrides.items() if v is not None}


def _rerun_stage_tool(
    seed_url: str | None = None,
    hint: str | None = None,
    exclude_urls: list[str] | None = None,
    max_pages: int | None = None,
    max_depth: int | None = None,
    force_refresh: bool | None = None,
    mock: bool | None = None,
    schema_url: str | None = None,
    schema_in_docs: bool | None = None,
    crawl: bool | None = None,
) -> dict:
    """Tool-call wrapper around cicd_platform_builder_client.rerun_stage():
    reads the current stage fresh via GET /status first (the real POST
    /rerun/{stage_id} endpoint needs a stage_id in its path for its own
    staleness check, the same real check a direct REST caller's stage_id
    would be validated against), then forwards only the override fields the
    LLM actually supplied. These are real, structured overrides (see
    cicd_platform_builder's own RerunOverrides) — the REST endpoint has always
    accepted them, this tool's own schema just exposes them now so a
    chat-triggered rerun has the same real steering ability a direct
    REST/manual caller already had. cicd_platform_builder's own rerun()
    rejects any it doesn't recognize for the current stage with a real
    ValueError (surfaced here as this call's own error result) - see its
    own _STAGE_OVERRIDE_KEYS for which stage accepts which fields today."""
    current_stage = cicd_platform_builder_client.get_status()["current_stage"]
    overrides = _docs_overrides(
        hint, exclude_urls, max_pages, max_depth, force_refresh, mock, schema_url, schema_in_docs, crawl
    )
    if seed_url is not None:
        overrides["seed_url"] = seed_url
    return cicd_platform_builder_client.rerun_stage(current_stage, overrides)


def _start_pipeline_tool(
    platform_description: str,
    seed_url: str = "",
    model: str | None = None,
    hint: str | None = None,
    exclude_urls: list[str] | None = None,
    max_pages: int | None = None,
    max_depth: int | None = None,
    force_refresh: bool | None = None,
    mock: bool | None = None,
    schema_url: str | None = None,
    schema_in_docs: bool | None = None,
    crawl: bool | None = None,
) -> dict:
    """Tool-call wrapper around cicd_platform_builder_client.start_pipeline():
    the real POST /start endpoint accepts the docs stage's structured
    overrides (including mock, for a fast canned run with no real crawl,
    e.g. when a human explicitly wants to test the pipeline's mechanics)
    as flat top-level fields, but the client function groups them into one
    docs_options dict — this assembles that from whichever of the tool's
    own optional arguments the LLM actually supplied, same pattern
    _rerun_stage_tool already uses."""
    docs_options = _docs_overrides(
        hint, exclude_urls, max_pages, max_depth, force_refresh, mock, schema_url, schema_in_docs, crawl
    )
    return cicd_platform_builder_client.start_pipeline(platform_description, seed_url, model, docs_options)


def get_tools(stage_metadata: dict) -> list["tool_calling.Tool"]:
    stages = stage_metadata["stages"]
    return [
        tool_calling.Tool(
            name="run_stage",
            description=(
                "Run the CURRENT pending pipeline stage of an already-started run, with extra or "
                "overriding context beyond what it would normally use. This does NOT start a new "
                "run and does NOT set up the docs stage's seed_url on its own — use start_pipeline "
                "for that, whether the human gave a real platform/URL or asked you to just pick "
                "one. Only reach for this when a run already exists and the human wants the "
                "current stage's agent given some specific extra input right now. Do NOT use this "
                "for approving, rejecting, or redoing existing output, use stage_result or "
                "rerun_stage for that. In particular, 'next'/'next stage'/'continue'/'moving on' "
                "mean approve and advance (stage_result), not this tool."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "context": {
                        "type": "object",
                        "description": (
                            "Extra or overriding input for the current stage's agent, layered onto "
                            "its normal context. Rarely needs anything supplied manually."
                        ),
                    },
                },
                "required": ["context"],
            },
            impl=cicd_platform_builder_client.start_stage_run,
        ),
        tool_calling.Tool(
            name="rerun_stage",
            description=(
                "Re-run the CURRENT pending stage's agent, reusing the context from its last "
                "run and folding in any constraints recorded via add_constraint since then. Use "
                "this when the user wants the current stage redone right now, e.g. 'redo the "
                "ATL stage', or immediately after calling add_constraint to apply a correction "
                "the user just gave. On the docs stage specifically, hint/exclude_urls/max_pages/"
                "max_depth/force_refresh steer a brand-new crawl (a different hint, excluding "
                "known-bad pages, a narrower/wider crawl) — this REPLACES the docs stage's "
                "current output with a fresh crawl, it does not add to what's already there. To "
                "add one specific known page without redoing the whole crawl, use "
                "add_page_to_docs instead. Those five parameters, seed_url, the two schema ones and crawl only mean "
                "anything on the docs stage; using them on any other stage is rejected. mock (see below) is different: "
                "it also means something on the psm, atl, and acceleo stages."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "seed_url": {
                        "type": "string",
                        "description": (
                            "Docs stage only: a different documentation URL to crawl from. Needed with "
                            "crawl=true on a run that was started on its schema alone."
                        ),
                    },
                    "hint": {
                        "type": "string",
                        "description": "Docs stage only: free text steering a fresh crawl toward something specific.",
                    },
                    "exclude_urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Docs stage only: URLs already known to be wrong, ruled out of the fresh crawl.",
                    },
                    "max_pages": {"type": "integer", "description": "Docs stage only: cap on how many pages to crawl."},
                    "max_depth": {"type": "integer", "description": "Docs stage only: cap on how many link-hops deep to crawl."},
                    "force_refresh": {
                        "type": "boolean",
                        "description": "Docs stage only: redo the content cleanup instead of reusing a cached result. Pages are always fetched anew.",
                    },
                    "mock": {
                        "type": "boolean",
                        "description": (
                            "Skip the real, slow step and use a fixed placeholder instead: on the "
                            "docs stage, skip the real crawl entirely for canned placeholder "
                            "output; on the psm, atl, and acceleo stages, skip the real LLM call "
                            "for a fixed, already-valid placeholder artifact (the real prompt "
                            "config and the real validator-agent check still run). Only set this "
                            "when the human explicitly asks for a mock/test/fake rerun."
                        ),
                    },
                    "schema_url": {
                        "type": "string",
                        "description": (
                            "Docs stage only: the URL of the platform's JSON Schema, usually one find_schema "
                            "returned. The generation stage checks its output against it (without one, against "
                            "the best one it finds for the platform), and the docs stage adds it to the "
                            "documentation only when schema_in_docs is true."
                        ),
                    },
                    "schema_in_docs": {
                        "type": "boolean",
                        "description": (
                            "Docs stage only: whether the docs stage adds the schema at schema_url to the documentation "
                            "the later stages read. Defaults to false, which keeps the schema for the "
                            "generation stage's check only. Set it only when the human asks for the schema "
                            "in the documentation. A schema too long for the documentation loses its largest "
                            "parts to fit, or is left out if it still does not."
                        ),
                    },
                    "crawl": {
                        "type": "boolean",
                        "description": (
                            "Docs stage only: false skips the crawl and makes the schema at schema_url the "
                            "whole documentation; true crawls again, which needs a seed_url. Omit it to keep "
                            "the run's current choice. Set it only when the human asks. A schema too long "
                            "for the documentation is cut down to fit, and fails the stage if it cannot be."
                        ),
                    },
                },
            },
            impl=_rerun_stage_tool,
        ),
        tool_calling.Tool(
            name="stage_result",
            description=(
                "Record a human review decision for a named stage. approved=true advances the "
                "pipeline and immediately starts the next stage running, use this when the user "
                "approves/accepts a stage's output. approved=false with a correction records "
                "the correction for later (it does NOT rerun immediately), use this only when "
                "the user explicitly rejects a stage without asking for an immediate redo; if "
                "they want it fixed right now, prefer add_constraint followed by rerun_stage "
                "instead."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "stage_id": {
                        "type": "string",
                        "enum": stages,
                        "description": "Which stage this decision applies to.",
                    },
                    "approved": {"type": "boolean", "description": "true to approve and advance, false to reject."},
                    "correction": {
                        "type": ["string", "null"],
                        "description": "Required when approved is false: the human's correction.",
                    },
                },
                "required": ["stage_id", "approved"],
            },
            impl=cicd_platform_builder_client.review,
        ),
        tool_calling.Tool(
            name="add_constraint",
            description=(
                "Record a correction against a stage without rerunning it yet. The correction "
                "is automatically folded into that stage's prompt the next time it runs (via "
                "rerun_stage, or the pipeline advancing into it). Call this immediately before "
                "rerun_stage when the user gives feedback and wants a stage fixed now, e.g. "
                "'the ATL rules are wrong, use kebab-case names' -> "
                "add_constraint('atl', 'Use kebab-case rule names') then rerun_stage()."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "stage": {
                        "type": "string",
                        "enum": stages,
                        "description": "Which stage this correction applies to.",
                    },
                    "constraint": {"type": "string", "description": "The human's correction/instruction for this stage."},
                },
                "required": ["stage", "constraint"],
            },
            impl=cicd_platform_builder_client.add_constraint,
        ),
        tool_calling.Tool(
            name="start_pipeline",
            description=(
                "Reset the pipeline and start fresh at the docs stage for a NEW platform "
                "description and its real documentation URL (or, with crawl=false, its JSON Schema "
                "alone), discarding all progress, approved "
                "stages, and recorded constraints from the current run. Use this when the user "
                "wants to start over or switch to a different platform entirely, e.g. 'let's do "
                "this for GitLab instead' or 'start over with a new platform', NOT for "
                "continuing or redoing the current pipeline (use run_stage or rerun_stage for "
                "that). The optional parameters below steer the very first real crawl the same "
                "way rerun_stage's own optional parameters steer a later one."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "platform_description": {
                        "type": "string",
                        "description": "Description of the new CI/CD platform to generate a pipeline for.",
                    },
                    "seed_url": {
                        "type": "string",
                        "description": (
                            "The platform's real CI/CD documentation URL, for the docs stage to fetch. "
                            "Required unless crawl is false."
                        ),
                    },
                    "model": {
                        "type": "string",
                        "description": "Which model to use for the rest of this run. Omit for automatic routing.",
                    },
                    "hint": {"type": "string", "description": "Free text steering the initial crawl toward something specific."},
                    "exclude_urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "URLs already known to be wrong, ruled out of the initial crawl.",
                    },
                    "max_pages": {"type": "integer", "description": "Cap on how many pages to crawl."},
                    "max_depth": {"type": "integer", "description": "Cap on how many link-hops deep to crawl."},
                    "force_refresh": {"type": "boolean", "description": "Redo the content cleanup instead of reusing a cached result. Pages are always fetched anew."},
                    "mock": {
                        "type": "boolean",
                        "description": (
                            "Skip the real crawl entirely and use canned placeholder output "
                            "instead, for quickly testing the pipeline's mechanics. Only set "
                            "this when the human explicitly asks for a mock/test/fake run."
                        ),
                    },
                    "schema_url": {
                        "type": "string",
                        "description": (
                            "The URL of the platform's JSON Schema, usually one find_schema returned. The "
                            "generation stage checks its output against it (without one, against the best one "
                            "it finds for the platform), and the docs stage adds it to the documentation only "
                            "when schema_in_docs is true."
                        ),
                    },
                    "schema_in_docs": {
                        "type": "boolean",
                        "description": (
                            "Whether the docs stage adds the schema at schema_url to the documentation "
                            "the later stages read. Defaults to false, which keeps the schema for the "
                            "generation stage's check only. Set it only when the human asks for the schema "
                            "in the documentation. A schema too long for the documentation loses its largest "
                            "parts to fit, or is left out if it still does not."
                        ),
                    },
                    "crawl": {
                        "type": "boolean",
                        "description": (
                            "False skips the crawl and makes the schema at schema_url the whole documentation; "
                            "then seed_url is not needed. Defaults to true. Set it only when the human asks "
                            "for a run on the schema alone. A schema too long for the documentation is cut "
                            "down to fit, and fails the stage if it cannot be."
                        ),
                    },
                },
                "required": ["platform_description"],
            },
            impl=_start_pipeline_tool,
        ),
        tool_calling.Tool(
            name="publish_platform",
            description=(
                "Publish the platform this run built, so pipelines can be generated for it in the "
                "'Generate a CI/CD pipeline' mode next to the other platforms. Only works once "
                "every stage of the run is approved; publishing the same platform again adds a new "
                "version, the next patch after the highest unless a version is given. Use this when "
                "the human asks to publish, release or make the platform "
                "available, e.g. 'publish it' or 'make this platform usable in the generator'. Do "
                "NOT use it to approve a stage (that is stage_result)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "The platform's display name. Omit to use the run's own platform description.",
                    },
                    "output_filename": {
                        "type": "string",
                        "description": (
                            "Which generated file is the pipeline file, as one file name. Omit when the "
                            "generation stage produced exactly one file."
                        ),
                    },
                    "version": {
                        "type": "string",
                        "description": (
                            "The version to publish as, MAJOR.MINOR.PATCH such as 1.2.0. Omit for the patch "
                            "after the platform's highest version. A version that exists is refused."
                        ),
                    },
                },
                "required": [],
            },
            impl=cicd_platform_builder_client.publish,
        ),
    ]
