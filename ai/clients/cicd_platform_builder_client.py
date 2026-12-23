"""HTTP client for cicd_platform_builder: the pipeline state machine and run
history, reached only over HTTP, never imported as a Python package.

Two kinds of failure, handled differently, matching this repo's established
client pattern (see ai_layer_client.py) but extended for one real difference:
cicd_platform_builder reports its own real business errors (a stale stage id,
busy, an unknown run) as 400/404/409 with a crisp `detail` message, not just
infrastructure failures. Those are raised as CicdPlatformBuilderError, carrying
the real status code and message through unchanged, rather than degrading to
a raw httpx.HTTPStatusError string. A genuine connection failure or 5xx
still propagates raw, there's no fallback for those, same as every other
client in this repo.
"""
import httpx

from clients.required_env import required_env

CICD_PLATFORM_BUILDER_URL = required_env("CICD_PLATFORM_BUILDER_URL")
# 16 minutes: real margin above retrieval_client.RETRIEVAL_TIMEOUT (15 min),
# for /docs/extend specifically — see add_page_to_docs's own docstring for
# why that one endpoint needs more than the fast-bookkeeping default below.
DOCS_EXTEND_TIMEOUT = 960.0
# Longer than cicd_platform_builder's own wait on the journal for a publish.
PUBLISH_TIMEOUT = 60.0
# Longer than cicd_platform_builder's own waits behind it: retrieval reading the
# PDF, then the journal keeping its text.
PDF_UPLOAD_TIMEOUT = 75.0
# Margin above retrieval_client.SCHEMA_TIMEOUT (120s), which the schema lookup
# waits on.
SCHEMA_FIND_TIMEOUT = 150.0

_BUSINESS_ERROR_CODES = (400, 404, 409)


class CicdPlatformBuilderError(Exception):
    """One of cicd_platform_builder's own reported business errors (stale
    stage id, busy, unknown run), not an infrastructure failure. Callers
    that want the real HTTP status back (main.py's exception handler, the
    orchestrator's own tool implementations) read status_code/detail
    directly rather than parsing str(e)."""

    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _request(method: str, path: str, timeout: float = 10.0, **kwargs) -> httpx.Response:
    response = httpx.request(method, f"{CICD_PLATFORM_BUILDER_URL}{path}", timeout=timeout, **kwargs)
    if response.status_code in _BUSINESS_ERROR_CODES:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise CicdPlatformBuilderError(response.status_code, detail)
    response.raise_for_status()
    return response


def get_events(since_index: int = 0, run_id: str | None = None) -> dict:
    params = {"since_index": since_index}
    if run_id is not None:
        params["run_id"] = run_id
    return _request("GET", "/events", params=params).json()


def get_status() -> dict:
    return _request("GET", "/status").json()


def get_stage_metadata() -> dict:
    """{"stages": [...], "descriptions": {...}} — static, safe to cache
    client-side once fetched (the caller's own lazy caching, not done here,
    this function always makes a real call)."""
    return _request("GET", "/stages").json()


def list_runs() -> list[dict]:
    return _request("GET", "/runs").json()


def start_pipeline(
    platform_description: str,
    seed_url: str = "",
    model: str | None = None,
    docs_options: dict | None = None,
) -> dict:
    payload = {"platform_description": platform_description, "seed_url": seed_url, "model": model}
    payload.update(docs_options or {})
    return _request("POST", "/start", json=payload).json()


def reset_pipeline() -> dict:
    return _request("POST", "/reset").json()


def resume_run(run_id: str) -> dict:
    return _request("POST", f"/resume/{run_id}").json()


def delete_run(run_id: str) -> dict:
    """Removes a past run for good, with the files of its attempts. cicd_platform_builder
    refuses the current run and a run a platform was published from, with 409."""
    return _request("DELETE", f"/runs/{run_id}").json()


def fork_run(source_run_id: str, from_stage: str) -> dict:
    """Starts a genuinely new run seeded with source_run_id's own real
    output up to (not including) from_stage, then pauses there pending
    review - the real target for "the problem was actually in an earlier
    stage, let me fix that one instead of redoing the whole pipeline"."""
    payload = {"source_run_id": source_run_id, "from_stage": from_stage}
    return _request("POST", "/fork", json=payload).json()


def review(stage_id: str, approved: bool, correction: str | None = None) -> dict:
    payload = {"approved": approved, "correction": correction}
    return _request("POST", f"/review/{stage_id}", json=payload).json()


def rerun_stage(stage_id: str, overrides: dict | None = None) -> dict:
    payload = {"overrides": overrides} if overrides else None
    return _request("POST", f"/rerun/{stage_id}", json=payload).json()


def add_constraint(stage: str, constraint: str) -> dict:
    return _request("POST", f"/constraint/{stage}", json={"constraint": constraint}).json()


def start_stage_run(context: dict) -> dict:
    return _request("POST", "/stage/run", json={"context": context}).json()


def add_page_to_docs(url: str, force_refresh: bool = False) -> dict:
    """Fetches one specific page for real and appends it to the docs
    stage's current pending output — the add_page_to_docs tool's real HTTP
    target (POST /docs/extend). An add, not a replace: steering/redoing the
    whole crawl instead goes through rerun_stage(), not this.

    16-minute timeout, not the client's usual 10s default: unlike every other
    endpoint here, /docs/extend runs a real page fetch synchronously inline
    (retrieval_client.fetch_page's own budget is 15 minutes, deliberately
    generous for real free-tier LLM latency) instead of kicking off
    background work and returning immediately, so it needs real margin above
    that inner budget rather than a quick-response default."""
    return _request(
        "POST", "/docs/extend", timeout=DOCS_EXTEND_TIMEOUT, json={"url": url, "force_refresh": force_refresh}
    ).json()


def find_schemas(platform_name: str, documentation_url: str | None = None) -> dict:
    """The JSON Schemas SchemaStore's catalog lists for a platform, best first:
    {"candidates": [{"name", "description", "url", "source"}]}, with "source"
    "schemastore" for SchemaStore's copy and "external" for one hosted anywhere
    else (POST /docs/schemas/find). Changes nothing."""
    payload = {"platform_name": platform_name}
    if documentation_url:
        payload["documentation_url"] = documentation_url
    return _request("POST", "/docs/schemas/find", timeout=SCHEMA_FIND_TIMEOUT, json=payload).json()


def get_publish_defaults() -> dict:
    """What publish() uses for the current run when given nothing: the run's
    platform description and the one file its generation stage produced."""
    return _request("GET", "/publish").json()


def publish(
    name: str | None = None,
    output_filename: str | None = None,
    run_id: str | None = None,
    version: str | None = None,
) -> dict:
    """Publishes the current, completed run's platform, as `version`
    (MAJOR.MINOR.PATCH) or the patch after its highest when none is given. With
    run_id, only if that run is still the current one. Returns {"id", "name",
    "version", "output_filename", ...}."""
    return _request(
        "POST",
        "/publish",
        timeout=PUBLISH_TIMEOUT,
        json={"name": name, "output_filename": output_filename, "run_id": run_id, "version": version},
    ).json()


def set_model(model: str | None) -> dict:
    return _request("POST", "/model", json={"model": model}).json()


# --- Generic run/attempt introspection (routes/attempts.py) ---------------


def get_run_manifest(run_id: str) -> list[dict]:
    return _request("GET", f"/runs/{run_id}/manifest").json()["attempts"]


def get_attempt(run_id: str, stage: str, attempt: str) -> dict:
    return _request("GET", f"/runs/{run_id}/{stage}/{attempt}").json()


def get_run_evolution(run_id: str) -> dict:
    return _request("GET", f"/runs/{run_id}/evolution").json()


# --- psm's own prompt-constraints pass-throughs (routes/psm.py) ----------------
# Every one of these is itself a thin pass-through on cicd_platform_builder's
# own side too (see routes/psm.py), all the way down to psm_agent, which is
# the service that actually owns this data - cicd_platform_builder and this
# client both just relay it.


def get_psm_prompt_constraints(name: str) -> dict:
    return _request("GET", f"/psm/prompt-constraints/{name}").json()


def save_psm_prompt_constraints(name: str, config: dict) -> dict:
    return _request("PUT", f"/psm/prompt-constraints/{name}", json=config).json()


def get_psm_prompt_constraints_history(name: str) -> list[str]:
    return _request("GET", f"/psm/prompt-constraints/{name}/history").json()["versions"]


def diff_psm_prompt_constraints_versions(name: str, version_a: str, version_b: str) -> dict:
    return _request("GET", f"/psm/prompt-constraints/{name}/diff", params={"a": version_a, "b": version_b}).json()


def restore_psm_prompt_constraints_version(name: str, version: str) -> dict:
    return _request("POST", f"/psm/prompt-constraints/{name}/restore/{version}").json()


def check_psm_prompt_constraints_references(name: str) -> list[dict]:
    return _request("GET", f"/psm/prompt-constraints/{name}/check-references").json()["broken"]


def preview_psm_prompt_constraints(name: str, config: dict | None = None) -> dict:
    return _request("POST", f"/psm/prompt-constraints/{name}/preview", json=config).json()


def add_psm_learned_constraints(name: str, constraints: list[str]) -> dict:
    return _request(
        "POST", f"/psm/prompt-constraints/{name}/learned-constraints", json={"constraints": constraints}
    ).json()


def remove_psm_learned_constraint(name: str, constraint: str) -> dict:
    return _request(
        "DELETE", f"/psm/prompt-constraints/{name}/learned-constraints", json={"constraint": constraint}
    ).json()


def reorder_psm_learned_constraints(name: str, constraints: list[str]) -> dict:
    return _request(
        "PUT", f"/psm/prompt-constraints/{name}/learned-constraints/reorder", json={"constraints": constraints}
    ).json()


def list_psm_available_files() -> list[str]:
    return _request("GET", "/psm/available-files").json()["files"]


def promote_psm_constraints(constraints: list[str]) -> dict:
    return _request("POST", "/psm/promote-constraints", json={"constraints": constraints}).json()


def resolve_psm_mode(platform_description: str) -> dict:
    return _request("GET", "/psm/resolve-mode", params={"platform_description": platform_description}).json()


def upload_docs_pdf(filename: str, content: bytes) -> dict:
    """POSTs documentation uploaded as a PDF to /docs/pdf-uploads. Returns
    {"document_upload", "filename", "page_count"}; a refused file (not a PDF, no
    text, too large) raises CicdPlatformBuilderError with the reason. A long PDF
    takes retrieval a while to read, hence the longer timeout."""
    return _request(
        "POST", "/docs/pdf-uploads", timeout=PDF_UPLOAD_TIMEOUT, files={"file": (filename, content, "application/pdf")}
    ).json()


def upload_psm_attachment_file(filename: str, content: bytes) -> str:
    """POSTs a real multipart file upload to cicd_platform_builder's own real
    /psm/attachment-uploads (a thin proxy over psm_agent's own real upload
    endpoint) - returns the real, safe stored path to use as a new "file"
    attachment's own `path`."""
    return _request(
        "POST", "/psm/attachment-uploads", files={"file": (filename, content)}
    ).json()["path"]


# --- atl prompt-constraints/uploads/constraints - same shape as the psm functions
# above, a real, separate service (atl_agent) reached at its own /atl prefix.


def get_atl_prompt_constraints(name: str) -> dict:
    return _request("GET", f"/atl/prompt-constraints/{name}").json()


def save_atl_prompt_constraints(name: str, config: dict) -> dict:
    return _request("PUT", f"/atl/prompt-constraints/{name}", json=config).json()


def get_atl_prompt_constraints_history(name: str) -> list[str]:
    return _request("GET", f"/atl/prompt-constraints/{name}/history").json()["versions"]


def diff_atl_prompt_constraints_versions(name: str, version_a: str, version_b: str) -> dict:
    return _request("GET", f"/atl/prompt-constraints/{name}/diff", params={"a": version_a, "b": version_b}).json()


def restore_atl_prompt_constraints_version(name: str, version: str) -> dict:
    return _request("POST", f"/atl/prompt-constraints/{name}/restore/{version}").json()


def check_atl_prompt_constraints_references(name: str) -> list[dict]:
    return _request("GET", f"/atl/prompt-constraints/{name}/check-references").json()["broken"]


def preview_atl_prompt_constraints(name: str, config: dict | None = None) -> dict:
    return _request("POST", f"/atl/prompt-constraints/{name}/preview", json=config).json()


def add_atl_learned_constraints(name: str, constraints: list[str]) -> dict:
    return _request(
        "POST", f"/atl/prompt-constraints/{name}/learned-constraints", json={"constraints": constraints}
    ).json()


def remove_atl_learned_constraint(name: str, constraint: str) -> dict:
    return _request(
        "DELETE", f"/atl/prompt-constraints/{name}/learned-constraints", json={"constraint": constraint}
    ).json()


def reorder_atl_learned_constraints(name: str, constraints: list[str]) -> dict:
    return _request(
        "PUT", f"/atl/prompt-constraints/{name}/learned-constraints/reorder", json={"constraints": constraints}
    ).json()


def list_atl_available_files() -> list[str]:
    return _request("GET", "/atl/available-files").json()["files"]


def promote_atl_constraints(constraints: list[str]) -> dict:
    return _request("POST", "/atl/promote-constraints", json={"constraints": constraints}).json()


def upload_atl_attachment_file(filename: str, content: bytes) -> str:
    """POSTs a real multipart file upload to cicd_platform_builder's own real
    /atl/attachment-uploads (a thin proxy over atl_agent's own real upload
    endpoint) - returns the real, safe stored path to use as a new "file"
    attachment's own `path`."""
    return _request(
        "POST", "/atl/attachment-uploads", files={"file": (filename, content)}
    ).json()["path"]


# --- acceleo prompt-constraints/uploads/constraints - same shape as atl's above,
# a real, separate service (acceleo_agent) reached at its own /acceleo prefix.


def get_acceleo_prompt_constraints(name: str) -> dict:
    return _request("GET", f"/acceleo/prompt-constraints/{name}").json()


def save_acceleo_prompt_constraints(name: str, config: dict) -> dict:
    return _request("PUT", f"/acceleo/prompt-constraints/{name}", json=config).json()


def get_acceleo_prompt_constraints_history(name: str) -> list[str]:
    return _request("GET", f"/acceleo/prompt-constraints/{name}/history").json()["versions"]


def diff_acceleo_prompt_constraints_versions(name: str, version_a: str, version_b: str) -> dict:
    return _request("GET", f"/acceleo/prompt-constraints/{name}/diff", params={"a": version_a, "b": version_b}).json()


def restore_acceleo_prompt_constraints_version(name: str, version: str) -> dict:
    return _request("POST", f"/acceleo/prompt-constraints/{name}/restore/{version}").json()


def check_acceleo_prompt_constraints_references(name: str) -> list[dict]:
    return _request("GET", f"/acceleo/prompt-constraints/{name}/check-references").json()["broken"]


def preview_acceleo_prompt_constraints(name: str, config: dict | None = None) -> dict:
    return _request("POST", f"/acceleo/prompt-constraints/{name}/preview", json=config).json()


def add_acceleo_learned_constraints(name: str, constraints: list[str]) -> dict:
    return _request(
        "POST", f"/acceleo/prompt-constraints/{name}/learned-constraints", json={"constraints": constraints}
    ).json()


def remove_acceleo_learned_constraint(name: str, constraint: str) -> dict:
    return _request(
        "DELETE", f"/acceleo/prompt-constraints/{name}/learned-constraints", json={"constraint": constraint}
    ).json()


def reorder_acceleo_learned_constraints(name: str, constraints: list[str]) -> dict:
    return _request(
        "PUT", f"/acceleo/prompt-constraints/{name}/learned-constraints/reorder", json={"constraints": constraints}
    ).json()


def list_acceleo_available_files() -> list[str]:
    return _request("GET", "/acceleo/available-files").json()["files"]


def promote_acceleo_constraints(constraints: list[str]) -> dict:
    return _request("POST", "/acceleo/promote-constraints", json={"constraints": constraints}).json()


def upload_acceleo_attachment_file(filename: str, content: bytes) -> str:
    """POSTs a real multipart file upload to cicd_platform_builder's own real
    /acceleo/attachment-uploads (a thin proxy over acceleo_agent's own real
    upload endpoint) - returns the real, safe stored path to use as a new
    "file" attachment's own `path`."""
    return _request(
        "POST", "/acceleo/attachment-uploads", files={"file": (filename, content)}
    ).json()["path"]
