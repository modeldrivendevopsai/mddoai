"""Whether a generated pipeline file follows its platform's JSON Schema.

The file arrives already read, as plain data. The schema is used as given: a
reference to another file is never fetched, and this service makes no network
call.
"""
import json

from jsonschema import exceptions, validators
from referencing import Registry
from referencing.exceptions import Unresolvable

from check_results import Check, check, shortened, skipped

CHECK_ID = "schema"
TITLE = "The file follows the platform's schema"


def check_schema(data: object, platform_schema: str) -> Check:
    """Passes when `data` follows `platform_schema` (JSON text), fails with each
    place it does not. Skipped, with the reason, when the schema cannot be used."""
    schema, problem = _usable_schema(platform_schema)
    if problem:
        return skipped(CHECK_ID, TITLE, [problem])
    validator = validators.validator_for(schema)(schema, registry=Registry())
    try:
        errors = sorted(validator.iter_errors(data), key=lambda error: error.json_path)
        details = [_describe(exceptions.best_match([error])) for error in errors]
    except Unresolvable as e:
        return skipped(CHECK_ID, TITLE, [f"The schema refers to a file that is not part of it: {shortened(str(e))}"])
    except RecursionError:
        return skipped(CHECK_ID, TITLE, ["The file or the schema is nested too deeply to check."])
    return check(CHECK_ID, TITLE, details)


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
