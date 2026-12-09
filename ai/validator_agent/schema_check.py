"""Whether a generated pipeline file follows its platform's JSON Schema.

The file is read as YAML 1.2, the YAML current platforms document, so `on:`
stays a key and `8080:80` stays text, and a date stays text because JSON has
no dates. These are check-jsonschema's choices. That project is a command line
tool with no Python API, so this uses the same two libraries, ruamel.yaml and
jsonschema, directly.

The schema is used as given: a reference to another file is never fetched, and
this service makes no network call.
"""
import json

from jsonschema import exceptions, validators
from referencing import Registry
from referencing.exceptions import Unresolvable
from ruamel.yaml import YAML
from ruamel.yaml.constructor import SafeConstructor
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import MappingNode, SequenceNode

from check_results import Check, check, skipped

CHECK_ID = "schema"
TITLE = "The file follows the platform's schema"

# The most values a file may stand for once its anchors and merge keys are
# expanded. A generated pipeline has a few hundred, and a few hundred bytes of
# nested merges can expand past any limit. Engineering guess.
_MAX_EXPANDED_VALUES = 100_000
# A schema error can quote much of the file; this keeps one line readable.
# Engineering guess.
_MAX_MESSAGE_CHARS = 300
_MERGE_TAG = "tag:yaml.org,2002:merge"


class _Constructor(SafeConstructor):
    """The safe YAML 1.2 constructor with dates kept as text. Its own subclass,
    so the change does not reach other users of ruamel.yaml."""


_Constructor.add_constructor("tag:yaml.org,2002:timestamp", SafeConstructor.construct_yaml_str)


def _reader() -> YAML:
    reader = YAML(typ="safe", pure=True)
    reader.Constructor = _Constructor
    return reader


def check_schema(content: str, platform_schema: str) -> Check:
    """Passes when `content` follows `platform_schema` (JSON text), fails with
    each place it does not. Skipped, with the reason, when the schema cannot be
    used or the file cannot be read as YAML 1.2."""
    schema, problem = _usable_schema(platform_schema)
    if problem:
        return skipped(CHECK_ID, TITLE, [problem])
    data, problem = _yaml_data(content)
    if problem:
        return skipped(CHECK_ID, TITLE, [problem])
    validator = validators.validator_for(schema)(schema, registry=Registry())
    try:
        errors = sorted(validator.iter_errors(data), key=lambda error: error.json_path)
        details = [_describe(exceptions.best_match([error])) for error in errors]
    except Unresolvable as e:
        return skipped(CHECK_ID, TITLE, [f"The schema refers to a file that is not part of it: {_short(str(e))}"])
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
        return None, f"The schema is not a valid JSON Schema: {_short(e.message)}"
    return schema, None


def _yaml_data(content: str) -> tuple[object, str | None]:
    """The file as plain JSON-like data, or the reason it cannot be read."""
    reader = _reader()
    try:
        node = reader.compose(content)
        if node is not None and _expanded_size(node, {}) > _MAX_EXPANDED_VALUES:
            return None, "The file's anchors and merge keys expand to too many values to check."
        return _plain(reader.load(content)), None
    except YAMLError as e:
        return None, f"The file cannot be read as YAML 1.2: {_short(str(e))}"
    except RecursionError:
        return None, "The file is nested too deeply to check."


def _expanded_size(node, sizes: dict) -> int:
    """How many values `node` stands for once every alias and merge key is
    expanded, counted without expanding anything: a node an alias repeats is
    counted once and its size reused."""
    known = sizes.get(id(node))
    if known is not None:
        return known
    # A node that contains itself through an alias counts once.
    sizes[id(node)] = 1
    if isinstance(node, MappingNode):
        size = 1 + sum(
            _expanded_size(value, sizes) if key.tag == _MERGE_TAG else 1 + _expanded_size(value, sizes)
            for key, value in node.value
        )
    elif isinstance(node, SequenceNode):
        size = 1 + sum(_expanded_size(item, sizes) for item in node.value)
    else:
        size = 1
    sizes[id(node)] = size
    return size


def _plain(data):
    """YAML data as JSON sees it: every mapping key is text."""
    if isinstance(data, dict):
        return {str(key): _plain(value) for key, value in data.items()}
    if isinstance(data, list):
        return [_plain(item) for item in data]
    return data


def _describe(error: exceptions.ValidationError) -> str:
    return f"{error.json_path}: {_short(error.message)}"


def _short(text: str) -> str:
    return text if len(text) <= _MAX_MESSAGE_CHARS else f"{text[:_MAX_MESSAGE_CHARS]}..."
