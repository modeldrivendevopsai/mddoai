"""HTTP client for validator-agent: structural/syntax validation of .ecore/.atl/.mtl/.swarch
files (backed by the same Java CLIs main/'s own build produces, see
validator_agent/README.md) and of generated pipeline files (plain Python). Every
call either returns validator-agent's own body directly, win or lose, that's
real data, not an error to branch on, or raises: a genuine infra failure
(validator-agent unreachable, its own subprocess crashed) surfaces as a raw
httpx error, matching ai_layer_client.py's own pattern exactly. Deliberately not
cicd_platform_builder_client.py's CicdPlatformBuilderError shape: validator-agent
reports no structured business error to branch on, only 200 (valid or not), a
rejected request (413, 422) or 500 (infra), so there's nothing that wrapper
would add here.
"""
import httpx

from clients.required_env import required_env

VALIDATOR_AGENT_URL = required_env("VALIDATOR_AGENT_URL")
# Comfortably above the 60 seconds validator-agent gives one of its own subprocess
# runs, so a real run never gets cut off from this side first.
VALIDATE_TIMEOUT = 90.0


def validate_ecore(
    content: str,
    filename: str = "model.ecore",
    mode: str = "reflective",
    run_id: str | None = None,
    stage: str | None = None,
    attempt: str | None = None,
) -> dict:
    """POSTs to validator-agent's real /validate/ecore, returns its parsed
    JSON response directly: {"valid": bool, "mode": str, "issues":
    [{"severity", "message", "source"}], "duration_ms": int,
    "compiled_output_kept": bool}. filename defaults to a generic
    name for callers (e.g. psm_agent's own generate()) that validate
    in-memory content with no real source file of its own. stage and
    attempt name the calling stage (e.g. "psm") and its own reserved attempt
    directory (e.g. "attempt_2"), joined in that order onto run_id, so a
    codegen-mode call's real compiled output is kept under that exact
    stage and attempt rather than only scoped by run_id. Only ever matters
    for a real codegen-mode call: a reflective-only caller never passes
    either, since reflective mode produces nothing worth scoping in the
    first place."""
    payload = {"filename": filename, "content": content, "mode": mode}
    if run_id is not None:
        payload["run_id"] = run_id
    if stage is not None:
        payload["stage"] = stage
    if attempt is not None:
        payload["attempt"] = attempt
    response = httpx.post(
        f"{VALIDATOR_AGENT_URL}/validate/ecore",
        json=payload,
        timeout=VALIDATE_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def validate_atl(
    content: str,
    filename: str,
    run_id: str | None = None,
    stage: str | None = None,
    attempt: str | None = None,
    metamodel_ecore: str | None = None,
) -> dict:
    """POSTs to validator-agent's real /validate/atl, returns its parsed
    JSON response directly: {"valid": bool, "issues": [...], "duration_ms":
    int, "compiled_output_kept": bool} — whether the compiled .asm bytecode was
    kept with the attempt in the journal (see validate_ecore's own compiled_output_kept). stage
    and attempt name the calling stage and its own reserved attempt
    directory, joined in that order onto run_id, so that real compiled
    output is kept under that exact stage and attempt rather than only
    scoped by run_id. metamodel_ecore, when given, is the target platform's own
    real PSM .ecore content: beyond letting any platform's metamodel resolve
    (mirroring validate_acceleo's own metamodel_ecore), it also makes the
    real Java validator actually RUN the compiled transformation against a
    real, fixed PIM model instance, catching a real runtime-only ATL failure
    (e.g. instantiating an abstract classifier) that compiling alone can
    never see."""
    payload = {"filename": filename, "content": content}
    if run_id is not None:
        payload["run_id"] = run_id
    if stage is not None:
        payload["stage"] = stage
    if attempt is not None:
        payload["attempt"] = attempt
    if metamodel_ecore is not None:
        payload["metamodel_ecore"] = metamodel_ecore
    response = httpx.post(
        f"{VALIDATOR_AGENT_URL}/validate/atl",
        json=payload,
        timeout=VALIDATE_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def validate_acceleo(
    content: str,
    filename: str,
    run_id: str | None = None,
    stage: str | None = None,
    attempt: str | None = None,
    metamodel_ecore: str | None = None,
    atl_source: str | None = None,
) -> dict:
    """POSTs to validator-agent's real /validate/acceleo, returns its
    parsed JSON response directly: {"valid": bool, "issues": [...],
    "duration_ms": int, "compiled_output_kept": bool} — the compiled
    .emtl module's real path on disk, when compiling actually produced one.
    stage and attempt name the calling stage and its own reserved attempt
    directory, joined in that order onto run_id, so that real compiled
    output is kept under that exact stage and attempt rather than only
    scoped by run_id. metamodel_ecore, when given, is the target platform's own
    real PSM .ecore content, dynamically registered by the real Java
    validator before compiling — needed for any platform besides the ones
    main/'s own EMFUtils.init() hardcodes (today: PIM, SWArch, GitLab),
    since without it "the metamodel couldn't be resolved" regardless of
    how correct the .mtl content actually is. atl_source, when given
    alongside metamodel_ecore, is this run's own already-generated ATL: it
    makes the real Java validator also actually RUN the compiled module
    against a real PSM model instance (produced by running atl_source
    against a real, fixed PIM sample), catching a real runtime-only Acceleo
    failure that compiling alone can never see."""
    payload = {"filename": filename, "content": content}
    if run_id is not None:
        payload["run_id"] = run_id
    if stage is not None:
        payload["stage"] = stage
    if attempt is not None:
        payload["attempt"] = attempt
    if metamodel_ecore is not None:
        payload["metamodel_ecore"] = metamodel_ecore
    if atl_source is not None:
        payload["atl_source"] = atl_source
    response = httpx.post(
        f"{VALIDATOR_AGENT_URL}/validate/acceleo",
        json=payload,
        timeout=VALIDATE_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def validate_swarch(content: str, filename: str) -> dict:
    """POSTs to validator-agent's real /validate/swarch, returns its parsed
    JSON response directly: {"valid": bool, "issues": [...], "duration_ms":
    int}. A model that fails validation is still an HTTP 200 with
    valid=false; only a request validator-agent itself rejects (413/422) or
    a real infrastructure failure (500) raises."""
    response = httpx.post(
        f"{VALIDATOR_AGENT_URL}/validate/swarch",
        json={"filename": filename, "content": content},
        timeout=VALIDATE_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def validate_pipeline(content: str, filename: str, platform_schema: str | None = None) -> dict:
    """POSTs to validator-agent's /validate/pipeline, returns its parsed JSON
    response directly: {"valid": bool, "checks": [...]}. A pipeline that fails
    its checks is still an HTTP 200 with valid=false. `platform_schema` is the
    platform's JSON Schema as JSON text; without one there is no schema
    check."""
    payload = {"content": content, "filename": filename}
    if platform_schema is not None:
        payload["platform_schema"] = platform_schema
    response = httpx.post(
        f"{VALIDATOR_AGENT_URL}/validate/pipeline",
        json=payload,
        timeout=VALIDATE_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()
