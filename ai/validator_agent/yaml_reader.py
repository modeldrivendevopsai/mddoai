"""Reads a pipeline file as YAML 1.2, once, for every check. Rules the YAML
specification sets, such as a key appearing once per mapping, come from the
reader, so no check lists them itself. Dates stay text, as JSON has no dates."""
import json
import re

from ruamel.yaml import YAML
from ruamel.yaml.constructor import DuplicateKeyError, SafeConstructor
from ruamel.yaml.error import YAMLError
from ruamel.yaml.nodes import MappingNode, SequenceNode

from check_results import shortened

# The most values a file may expand to through anchors and merge keys. Engineering guess.
_MAX_EXPANDED_VALUES = 100_000
_MERGE_TAG = "tag:yaml.org,2002:merge"
# The reader names a repeated key only inside its message text.
_DUPLICATE_KEY = re.compile(r'duplicate key "(.*?)" with value', re.DOTALL)


class _Problem(Exception):
    """A file that is YAML but cannot become JSON-like data. The message says why."""


class _Constructor(SafeConstructor):
    """The safe constructor with dates kept as text."""


_Constructor.add_constructor("tag:yaml.org,2002:timestamp", SafeConstructor.construct_yaml_str)


def _reader() -> YAML:
    reader = YAML(typ="safe", pure=True)
    reader.Constructor = _Constructor
    return reader


def read_yaml(content: str) -> tuple[object, str | None]:
    """The file as plain JSON-like data, or why it cannot be read, in words a
    person can act on. The content is untrusted: whatever the reader raises for
    it is a problem with the file, never an error here."""
    reader = _reader()
    try:
        node = reader.compose(content)
        if node is not None and _expanded_size(node, {}) > _MAX_EXPANDED_VALUES:
            return None, "The file's anchors and merge keys expand to too many values"
        return _plain(reader.load(content)), None
    except _Problem as e:
        return None, str(e)
    except YAMLError as e:
        return None, _describe(e)
    except RecursionError:
        return None, "The file is nested too deeply"
    except Exception:
        # Some values fail with an error that is not a YAMLError.
        return None, "The file contains a value that cannot be read"


def _describe(error: YAMLError) -> str:
    mark = getattr(error, "problem_mark", None)
    where = f" (line {mark.line + 1})" if mark is not None else ""
    duplicate = _DUPLICATE_KEY.search(getattr(error, "problem", None) or "") if isinstance(error, DuplicateKeyError) else None
    if duplicate:
        return f"the key {shortened(duplicate.group(1))!r} appears twice at the same level{where}"
    said = ", ".join(part for part in (getattr(error, "context", None), getattr(error, "problem", None)) if part)
    return f"{shortened(said) or 'The file is not valid YAML'}{where}"


def _expanded_size(node, sizes: dict) -> int:
    """How many values `node` stands for once every alias and merge key is
    expanded, counted without expanding anything: a node an alias repeats is
    counted once and its size reused. A node that contains itself is a problem."""
    if not isinstance(node, (MappingNode, SequenceNode)):
        return 1
    if id(node) in sizes:
        if sizes[id(node)] is None:
            raise _Problem("The file refers to itself through an anchor")
        return sizes[id(node)]
    sizes[id(node)] = None  # Being counted: reaching it again means a cycle.
    if isinstance(node, MappingNode):
        size = 1 + sum(
            _expanded_size(value, sizes) if key.tag == _MERGE_TAG else 1 + _expanded_size(value, sizes)
            for key, value in node.value
        )
    else:
        size = 1 + sum(_expanded_size(item, sizes) for item in node.value)
    sizes[id(node)] = size
    return size


def _plain(data):
    """YAML data as JSON sees it: every mapping key is text, and two keys that
    become the same text are a problem, as a repeated key is."""
    if isinstance(data, dict):
        plain = {}
        for key, value in data.items():
            text = _key_text(key)
            if text in plain:
                raise _Problem(f"the key {shortened(text)!r} appears twice at the same level")
            plain[text] = _plain(value)
        return plain
    if isinstance(data, list):
        return [_plain(item) for item in data]
    return data


def _key_text(key) -> str:
    if isinstance(key, str):
        return key
    if isinstance(key, tuple):
        raise _Problem("A key is a list, which a pipeline file cannot use")
    return json.dumps(key)
