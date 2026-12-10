"""Fits a platform schema into the documentation's length limit. A schema over the
limit loses its largest named parts (the entries of its "definitions" or "$defs"),
biggest first, until it fits. In a schema that long, the largest parts are long
catalogs: Azure Pipelines' "task" entry lists every version of every built-in task
with its inputs, about 85% of the schema, while its pipeline syntax is about 5%.

Only the documentation's copy is cut. The generation stage checks its files
against the whole schema.
"""
import json

_NAMED_PARTS = ("definitions", "$defs")
# What a left-out part becomes, so a reader of the documentation sees it exists.
_LEFT_OUT = {"$comment": "Left out of the documentation to fit its length limit."}


def fit_schema(content: str, max_chars: int) -> tuple[str, list[str]] | None:
    """The schema as compact JSON at most max_chars long, with the names of the
    parts left out, biggest first, or None when it is still too long without
    every named part."""
    if len(content) <= max_chars:
        return content, []
    schema = json.loads(content)
    named = {
        key: schema[key]
        for key in _NAMED_PARTS
        if isinstance(schema, dict) and isinstance(schema.get(key), dict)
    }
    parts = [(len(_compact(part)), key, name) for key, entries in named.items() for name, part in entries.items()]
    # Counted on the compact form this returns, whatever the spacing of content.
    length, left_out = len(_compact(schema)), []
    stub_length = len(_compact(_LEFT_OUT))
    # Biggest first; parts of the same size in name order, so the cut is repeatable.
    for size, key, name in sorted(parts, key=lambda part: (-part[0], part[1], part[2])):
        if length <= max_chars or size <= stub_length:
            break
        schema[key][name] = _LEFT_OUT
        length -= size - stub_length
        left_out.append(name)
    if length > max_chars:
        return None
    return _compact(schema), left_out


def _compact(value) -> str:
    """Compact JSON, the form retrieval fetches a schema in."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
