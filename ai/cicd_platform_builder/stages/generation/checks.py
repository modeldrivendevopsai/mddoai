"""The generation stage's check of the files it generated: each one goes through
validator-agent's pipeline checklist, with the run's platform schema
(context["schema_url"]). A run with no schema of its own, unless it is a mock run,
is checked against the best one retrieval finds for its platform, the same lookup
the start form makes, so leaving the schema out does not turn the check off.

The schema is fetched here, through retrieval, whether or not the docs stage
added it to the documentation, so runs with and without the schema as input are
checked the same way. Its SHA-256 is kept with the result, as the file at a
schema URL can change between runs. A schema that cannot be fetched means no
schema check, and the result says why; a file validator-agent cannot check
counts as not valid, with a failed check saying why. Either way the generated
files are still worth reviewing, so neither fails the stage.
"""
import hashlib

import httpx

from clients import retrieval_client, validator_agent_client
from clients.agent_service_errors import AgentServiceError


def check_generated_files(generated_files: dict[str, str], context: dict) -> dict:
    """{"valid", "schema_url", "schema_sha256", "schema_problem", "files"}:
    `files` holds each file's checklist by name, `valid` is false when any check
    failed, `schema_url` and `schema_sha256` identify the schema checked against,
    and `schema_problem` says why no schema could be used, or is None."""
    if context.get("schema_url"):
        schema_url = context["schema_url"]
        schema, problem = _platform_schema(schema_url)
    elif context.get("mock") or not context.get("platform_description"):
        schema_url, schema, problem = None, None, None
    else:
        schema_url, schema, problem = _found_schema(context["platform_description"], context.get("seed_url") or None)
    files = {name: _checklist(content, name, schema) for name, content in generated_files.items()}
    return {
        "valid": all(result["valid"] for result in files.values()),
        "schema_url": schema_url,
        "schema_sha256": hashlib.sha256(schema.encode("utf-8")).hexdigest() if schema else None,
        "schema_problem": problem,
        "files": files,
    }


def _checklist(content: str, name: str, schema: str | None) -> dict:
    """validator-agent's checklist for one file, or one failed check saying why
    it could not be checked."""
    try:
        return validator_agent_client.validate_pipeline(content, name, schema)
    except AgentServiceError as e:
        reason = f"validator-agent refused it: {e.detail}"
    except httpx.HTTPError as e:
        reason = f"validator-agent did not answer ({type(e).__name__})."
    return {"valid": False, "checks": [
        {"id": "checked", "title": "The file could be checked", "status": "fail", "details": [reason]},
    ]}


def failed_checks(validation: dict) -> list[dict]:
    """The failed checks and the schema problem as the journal's issues:
    {"severity", "message"}, one per problem found."""
    issues = [
        {"severity": "ERROR", "message": f"{name}: {entry['title']}: {detail}"}
        for name, result in validation["files"].items()
        for entry in result["checks"]
        if entry["status"] == "fail"
        for detail in entry["details"] or ["failed"]
    ]
    if validation["schema_problem"]:
        issues.append({"severity": "WARNING", "message": validation["schema_problem"]})
    return issues


def _found_schema(platform: str, documentation_url: str | None) -> tuple[str | None, str | None, str | None]:
    """The URL and JSON text of the best schema retrieval finds for the platform
    that can be fetched, trying the matches in order, with the reason when none
    can be used. Finding none is not a problem: not every platform has a schema."""
    try:
        candidates = retrieval_client.find_schemas(platform, documentation_url)
    except AgentServiceError as e:
        return None, None, f"No schema could be looked up for the platform: {e.detail}"
    except httpx.HTTPError as e:
        return None, None, f"No schema could be looked up for the platform: the lookup failed ({type(e).__name__})."
    first_problem = None
    for candidate in candidates:
        schema, problem = _platform_schema(candidate["url"])
        if schema:
            return candidate["url"], schema, None
        first_problem = first_problem or problem
    return (candidates[0]["url"] if candidates else None), None, first_problem


def _platform_schema(schema_url: str) -> tuple[str | None, str | None]:
    """The schema's JSON text, or None with the reason it is missing."""
    try:
        return retrieval_client.fetch_schema(schema_url)["content"], None
    except AgentServiceError as e:
        return None, f"The schema could not be used: {e.detail}"
    except httpx.HTTPError:
        return None, f"The schema at {schema_url} could not be fetched: the retrieval service did not answer."
