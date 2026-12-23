"""schema_check.py: a generated file against a platform's JSON Schema. Real YAML
and real schemas, nothing mocked."""
import json
import socket
from unittest.mock import patch

import pytest

from schema_check import check_schema
from yaml_reader import read_yaml

_WORKFLOW_SCHEMA = json.dumps({
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "required": ["on", "jobs"],
    "properties": {
        "on": {"type": "string"},
        "jobs": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "required": ["runs-on"],
                "properties": {"runs-on": {"type": "string"}, "steps": {"type": "array"}},
                "additionalProperties": False,
            },
        },
    },
})


def _check(content, schema):
    data, problem = read_yaml(content)
    assert problem is None
    return check_schema(data, schema)


def test_a_file_that_follows_the_schema_passes():
    content = "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps: []\n"

    assert _check(content, _WORKFLOW_SCHEMA) == {
        "id": "schema", "title": "The file follows the platform's schema", "status": "pass", "details": [],
    }


def test_each_place_the_file_departs_from_the_schema_is_named():
    content = "on: push\njobs:\n  build:\n    steps: {}\n    image: node\n"

    result = _check(content, _WORKFLOW_SCHEMA)

    assert result["status"] == "fail"
    assert result["details"] == [
        "$.jobs.build: 'runs-on' is a required property",
        "$.jobs.build: Additional properties are not allowed ('image' was unexpected)",
        "$.jobs.build.steps: {} is not of type 'array'",
    ]


def test_a_failure_inside_one_of_several_choices_names_the_closest_one():
    schema = json.dumps({"type": "object", "properties": {"script": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}}})

    result = _check("script: [make, 3]\n", schema)

    assert result["details"] == ["$.script[1]: 3 is not of type 'string'"]


@pytest.mark.parametrize(
    ("schema", "reason"),
    [
        ("{not json", "The schema is not valid JSON."),
        ("[1, 2]", "The schema is not a JSON Schema."),
        ('{"type": 12}', "The schema is not a valid JSON Schema: "),
    ],
    ids=["not json", "not an object", "not a valid schema"],
)
def test_a_schema_that_cannot_be_used_is_skipped_with_the_reason(schema, reason):
    result = _check("a: b\n", schema)

    assert result["status"] == "skipped"
    assert result["details"][0].startswith(reason)


def test_a_reference_to_another_file_is_never_fetched():
    schema = json.dumps({"$schema": "http://json-schema.org/draft-07/schema#", "$ref": "https://schemas.example/other.json"})

    with patch.object(socket, "getaddrinfo", side_effect=AssertionError("no network")) as lookup:
        result = _check("a: b\n", schema)

    lookup.assert_not_called()
    assert result["status"] == "skipped"
    assert "https://schemas.example/other.json" in result["details"][0]


def test_a_long_message_is_shortened():
    schema = json.dumps({"type": "object", "properties": {"a": {"type": "string"}}})

    detail = _check("a: [" + ", ".join(["x" * 50] * 20) + "]\n", schema)["details"][0]

    assert detail.endswith("...") and len(detail) < 400


def test_a_javascript_only_pattern_skips_the_check():
    schema = json.dumps({"type": "object", "properties": {"name": {"type": "string", "pattern": "(?<word>a)"}}})

    result = _check("name: abc\n", schema)

    assert result["status"] == "skipped"
    assert "regex" in result["details"][0]


def test_a_check_that_never_finishes_is_stopped_and_skipped():
    schema = json.dumps({"type": "object", "properties": {"name": {"type": "string", "pattern": "^(a+)+$"}}})

    with patch("schema_check._TIMEOUT_SECONDS", 1.0):
        result = _check("name: " + "a" * 40 + "!\n", schema)

    assert result["status"] == "skipped"
    assert "stopped" in result["details"][0]
