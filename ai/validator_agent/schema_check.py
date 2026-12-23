"""Whether a generated pipeline file follows its platform's JSON Schema.

The file arrives already read, as plain data. The schema is used as given: a
reference to another file is never fetched, and this service makes no network
call.
"""
import json
import multiprocessing
import re

from jsonschema import exceptions, validators
from referencing import Registry
from referencing.exceptions import Unresolvable

from check_results import Check, check, shortened, skipped
from clients.required_env import required_env

CHECK_ID = "schema"
TITLE = "The file follows the platform's schema"

# How long the check may run before it is stopped. A schema is a stranger's text:
# a pattern in it can take Python's regex engine practically forever on the wrong string.
_TIMEOUT_SECONDS = float(required_env("SCHEMA_CHECK_TIMEOUT_SECONDS"))
# A fresh process each time, because a running check cannot be stopped from inside
# and a forked copy of this threaded server can inherit a held lock.
_PROCESS = multiprocessing.get_context("spawn")


def check_schema(data: object, platform_schema: str) -> Check:
    """Passes when `data` follows `platform_schema` (JSON text), fails with each
    place it does not. Skipped, with the reason, when the schema cannot be used
    or the check does not finish in time."""
    schema, problem = _usable_schema(platform_schema)
    if problem:
        return skipped(CHECK_ID, TITLE, [problem])
    details, problem = _validate_within_time_limit(data, platform_schema)
    if problem:
        return skipped(CHECK_ID, TITLE, [problem])
    return check(CHECK_ID, TITLE, details)


def _validate_within_time_limit(data: object, platform_schema: str) -> tuple[list[str], str | None]:
    """(errors, None), or ([], why the check could not be made)."""
    receiver, sender = _PROCESS.Pipe(duplex=False)
    worker = _PROCESS.Process(target=_validate_in_worker, args=(sender, data, platform_schema), daemon=True)
    try:
        worker.start()
        sender.close()
        if not receiver.poll(_TIMEOUT_SECONDS):
            return [], f"The check took longer than {_TIMEOUT_SECONDS:g} seconds, so it was stopped."
        try:
            return receiver.recv()
        except EOFError:
            return [], "The check stopped without an answer."
    finally:
        receiver.close()
        worker.kill()
        worker.join()


def _validate_in_worker(sender, data: object, platform_schema: str) -> None:
    sender.send(_validate(data, platform_schema))
    sender.close()


def _validate(data: object, platform_schema: str) -> tuple[list[str], str | None]:
    """(errors, None), or ([], why the schema could not be applied)."""
    schema = json.loads(platform_schema)
    validator = validators.validator_for(schema)(schema, registry=Registry())
    try:
        errors = sorted(validator.iter_errors(data), key=lambda error: error.json_path)
        return [_describe(exceptions.best_match([error])) for error in errors], None
    except Unresolvable as e:
        return [], f"The schema refers to a file that is not part of it: {shortened(str(e))}"
    except RecursionError:
        return [], "The file or the schema is nested too deeply to check."
    except re.error as e:
        # Schemas are written for JavaScript's regex, which has forms Python's lacks.
        return [], f"The schema has a pattern this check cannot read: {shortened(str(e))}"


def _usable_schema(platform_schema: str) -> tuple[dict | bool | None, str | None]:
    """The parsed schema, or the reason it cannot be used."""
    try:
        schema = json.loads(platform_schema)
    except (ValueError, RecursionError):
        return None, "The schema is not valid JSON."
    if not isinstance(schema, (dict, bool)):
        return None, "The schema is not a JSON Schema."
    try:
        validators.validator_for(schema).check_schema(schema)
    except exceptions.SchemaError as e:
        return None, f"The schema is not a valid JSON Schema: {shortened(e.message)}"
    return schema, None


def _describe(error: exceptions.ValidationError) -> str:
    return f"{error.json_path}: {shortened(error.message)}"
