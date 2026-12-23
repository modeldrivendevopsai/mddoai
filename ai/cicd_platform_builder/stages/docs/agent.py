"""The docs stage: the one real (non-placeholder) stage agent besides
serialization_agent, calling retrieval_client.fetch_documentation() and
formatting the result. Pure and run-agnostic, like every stage agent (see
stages/__init__.py's own docstring): takes a plain context dict, knows
nothing about IntegrationRun.

When the run has a platform schema (context["schema_url"]), it is fetched before
the crawl, so a schema that cannot be used fails the stage before a long crawl
is spent. It becomes one more page of the output only when
context["schema_in_docs"] is true: the schema is the platform's syntax reference
in machine-readable form, but every page of the docs goes into later stages'
prompts, so a schema over SCHEMA_IN_DOCS_MAX_CHARS loses its largest parts to
fit. With context["crawl"] false there is no crawl and the schema
alone is the output, under the same length limit. Which of these a run uses is its own
choice, so the three can be compared. The generation stage checks against the
schema either way.

Not related to actions.py's extend_with_page() in this same folder, despite
both wrapping retrieval_client calls: docs_stage() replaces the docs stage's
whole output via a real crawl, dispatched through run_stage()/rerun();
extend_with_page() appends one specific page to an already-produced output,
called directly against a run, never dispatched through stage_agents. See
actions.py's own module docstring for the real reasoning behind that split.
"""
import os

from clients import retrieval_client
from cicd_platform_builder.stages.docs import uploads
from cicd_platform_builder.stages.docs.schema_fit import fit_schema

# Opt-in only (unset by default, so a real `docker compose up` still runs the
# real crawl): when set, docs_stage() skips retrieval entirely and returns
# canned output instantly. For iterating on the orchestrator UI/mechanics
# (approve/reject/retry/message) without needing a real, valid documentation
# URL or waiting on a real 90+ second crawl each time. Set in orchestrator's
# own .env (gitignored, not docker-compose.yml's committed defaults), so it
# never silently affects a real run.
_STUB_DOCS = os.environ.get("ORCHESTRATOR_STUB_DOCS", "").strip().lower() in ("1", "true", "yes")
# retrieval's own AdaptiveCrawler stops early on a poor crawl (min_gain_threshold),
# so a fetch that returns can still have found essentially nothing useful. This is
# the floor below which that's treated as a hard failure, not a low-quality result
# for a human to review, an engineering guess, not measured against a real corpus.
_DOCS_MIN_CONFIDENCE = 0.15
# The longest schema, as compact JSON characters, the documentation can hold. A
# longer one loses its largest parts to fit. One that still does not fit is left
# out of crawled documentation and fails a run on the schema alone. The
# generation stage checks against the whole schema either way.
_SCHEMA_IN_DOCS_MAX_CHARS = int(os.environ["SCHEMA_IN_DOCS_MAX_CHARS"])


def docs_stage(context: dict) -> str:
    """The docs stage's normal (non-tool-call) path: crawls the documentation
    from context["seed_url"] through retrieval, or reads the PDF uploaded as
    context["document_upload"] instead, or, with context["crawl"]
    false, uses the platform schema alone. An explicit context["hint"] (from a
    /rerun override) takes priority over the constraints-derived one.
    Short-circuits to canned output, skipping retrieval entirely, when
    either the process-wide ORCHESTRATOR_STUB_DOCS env var is set (see
    _STUB_DOCS) or the caller passed context["mock"] (the per-run "Mock"
    checkbox on the Start/Retry form, see cicd_platform_builder/routes/core.py's
    StartRequest/RerunOverrides — real crawls are slow enough during local
    dev that a permanent env var is too blunt, this is opt-in per run
    instead).
    """
    seed_url = context.get("seed_url") or ""
    document_upload = context.get("document_upload")
    if _STUB_DOCS or context.get("mock"):
        source = uploads.display_name(document_upload) if document_upload else seed_url
        return (
            f"[MOCKED] Skipped the real crawl of {source or 'the documentation'}. "
            f"This is placeholder output for testing the pipeline's mechanics, not real documentation."
        )
    schema_url = context.get("schema_url")
    if context.get("crawl") is False:
        return _schema_only(schema_url)
    if not seed_url and not document_upload:
        # A real, actionable failure instead of retrieval's own generic 422
        # for an empty/invalid URL: this stage has nothing to crawl without
        # one. Real gap this closes: the run_stage tool can be called with
        # an empty/missing context before a real run has ever been started
        # via start_pipeline, which used to silently reach retrieval with an
        # empty seed_url.
        raise ValueError(
            "The docs stage needs a seed_url (the platform's real documentation URL) to fetch "
            "from, and none was given. Start a real run with start_pipeline, set crawl=false to use "
            "the platform schema alone, or set mock=true to skip the crawl entirely."
        )
    schema = retrieval_client.fetch_schema(schema_url) if schema_url else None
    summary, content = _uploaded_document(document_upload) if document_upload else _crawl(seed_url, context)
    if schema and context.get("schema_in_docs"):
        fitted = fit_schema(schema["content"], _SCHEMA_IN_DOCS_MAX_CHARS)
        if fitted is None:
            summary += f" Left out the platform schema from {schema['url']}: {_too_long(schema)}."
        else:
            page, left_out = fitted
            content += f"\n\n{_schema_page(schema['url'], page)}"
            summary += f" Added the platform schema from {schema['url']}{_without(left_out)}."
    return f"{summary}\n\n{content}"


def _crawl(seed_url: str, context: dict) -> tuple[str, str]:
    """The crawled pages as one text and a one-line summary, or an error when
    the crawl found essentially nothing."""
    constraints = context.get("constraints", {}).get("docs", [])
    hint = context.get("hint") or (" ".join(constraints) if constraints else None)
    result = retrieval_client.fetch_documentation(
        seed_url,
        hint=hint,
        exclude_urls=context.get("exclude_urls"),
        max_pages=context.get("max_pages"),
        max_depth=context.get("max_depth"),
        force_refresh=context.get("force_refresh"),
    )
    pages = [p for p in result["pages"] if p["success"]]
    confidence = result["meta"]["confidence"]
    if not pages or confidence < _DOCS_MIN_CONFIDENCE:
        raise RuntimeError(
            f"Fetch for {seed_url} found essentially nothing useful "
            f"(confidence {confidence:.2f}, {len(pages)} usable page(s))."
        )
    content = "\n\n".join(f"# {p['url']}\n{p['markdown']}" for p in pages)
    return f"Fetched {len(pages)} page(s) from {seed_url}, confidence {confidence:.2f}.", content


def _uploaded_document(name: str) -> tuple[str, str]:
    """A run started from an uploaded PDF instead of a URL: the text read from it
    at upload, with nothing crawled, and a one-line summary."""
    markdown = uploads.read_document(name)
    if markdown is None:
        raise ValueError(f"The uploaded documentation {name!r} is no longer kept. Upload the PDF again.")
    filename = uploads.display_name(name)
    return f"Read the uploaded PDF {filename}.", f"# {filename}\n{markdown}"


def _schema_only(schema_url: str | None) -> str:
    """The output of a run with no crawl: the platform schema as the whole
    documentation."""
    if not schema_url:
        raise ValueError(
            "With crawl=false the documentation is the platform schema alone, and this run has "
            "none. Set schema_url, or turn the crawl back on."
        )
    schema = retrieval_client.fetch_schema(schema_url)
    fitted = fit_schema(schema["content"], _SCHEMA_IN_DOCS_MAX_CHARS)
    if fitted is None:
        raise RuntimeError(
            f"The platform schema from {schema['url']} cannot be the documentation: {_too_long(schema)}."
        )
    page, left_out = fitted
    summary = f"Used only the platform schema from {schema['url']}{_without(left_out)}, no crawl."
    return f"{summary}\n\n{_schema_page(schema['url'], page)}"


def _too_long(schema: dict) -> str:
    return (
        f"{len(schema['content'])} characters, over the {_SCHEMA_IN_DOCS_MAX_CHARS} allowed in the "
        f"documentation, and it cannot be cut down to fit"
    )


def _without(left_out: list[str]) -> str:
    """The parts fit_schema() left out, as the end of a summary sentence."""
    return f" without {', '.join(left_out)}, to fit the documentation" if left_out else ""


def _schema_page(url: str, content: str) -> str:
    """The schema as a page of the documentation, headed by its URL like a
    fetched page. The JSON is on one line, so no line of it can start a
    heading or close the code fence."""
    return f"# {url}\n```json\n{content}\n```"
