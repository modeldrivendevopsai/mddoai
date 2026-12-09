"""schema_check.py: a generated file against a platform's JSON Schema. Real YAML
and real schemas, nothing mocked."""
import json
import socket
import time
from unittest.mock import patch

import pytest

from pipeline_checks import check_pipeline
from schema_check import check_schema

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


def test_a_file_that_follows_the_schema_passes():
    content = "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps: []\n"

    assert check_schema(content, _WORKFLOW_SCHEMA) == {
        "id": "schema", "title": "The file follows the platform's schema", "status": "pass", "details": [],
    }


def test_yaml_1_2_keeps_on_a_key_and_a_port_mapping_text():
    # YAML 1.1 reads `on` as true and 8080:80 as a number; YAML 1.2 does not.
    schema = json.dumps({"type": "object", "required": ["on"], "properties": {"port": {"type": "string"}}})

    assert check_schema("on: push\nport: 8080:80\n", schema)["status"] == "pass"


def test_a_date_is_text_as_json_has_no_dates():
    schema = json.dumps({"type": "object", "properties": {"when": {"type": "string"}}})

    assert check_schema("when: 2026-12-10\n", schema)["status"] == "pass"


def test_each_place_the_file_departs_from_the_schema_is_named():
    content = "on: push\njobs:\n  build:\n    steps: {}\n    image: node\n"

    result = check_schema(content, _WORKFLOW_SCHEMA)

    assert result["status"] == "fail"
    assert result["details"] == [
        "$.jobs.build: 'runs-on' is a required property",
        "$.jobs.build: Additional properties are not allowed ('image' was unexpected)",
        "$.jobs.build.steps: {} is not of type 'array'",
    ]


def test_a_failure_inside_one_of_several_choices_names_the_closest_one():
    schema = json.dumps({"type": "object", "properties": {"script": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}}})

    result = check_schema("script: [make, 3]\n", schema)

    assert result["details"] == ["$.script[1]: 3 is not of type 'string'"]


def test_merge_keys_are_expanded_before_the_check():
    content = "on: push\n.base: &base {runs-on: ubuntu-latest}\njobs:\n  build:\n    <<: *base\n"
    schema = json.dumps({"type": "object", "properties": {"jobs": {"additionalProperties": {"required": ["runs-on"]}}}})

    assert check_schema(content, schema)["status"] == "pass"


def test_nested_merges_that_would_expand_enormously_are_skipped_in_no_time():
    lines = ["a0: &a0 {x: 1}"]
    for level in range(1, 21):
        lines.append(f"a{level}: &a{level} {{<<: [{', '.join([f'*a{level - 1}'] * 10)}]}}")
    started = time.monotonic()

    result = check_schema("\n".join(lines) + "\n", '{"type": "object"}')

    assert result["status"] == "skipped"
    assert "too many values" in result["details"][0]
    assert time.monotonic() - started < 2


def test_a_file_that_refers_to_itself_is_skipped_not_an_error():
    result = check_schema("a: &a [*a]\n", '{"type": "object"}')

    assert result["status"] in ("pass", "skipped")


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
    result = check_schema("a: b\n", schema)

    assert result["status"] == "skipped"
    assert result["details"][0].startswith(reason)


def test_a_reference_to_another_file_is_never_fetched():
    schema = json.dumps({"$schema": "http://json-schema.org/draft-07/schema#", "$ref": "https://schemas.example/other.json"})

    with patch.object(socket, "getaddrinfo", side_effect=AssertionError("no network")) as lookup:
        result = check_schema("a: b\n", schema)

    lookup.assert_not_called()
    assert result["status"] == "skipped"
    assert "https://schemas.example/other.json" in result["details"][0]


def test_a_file_yaml_1_2_cannot_read_is_skipped():
    # A duplicate key is an error in YAML 1.2.
    result = check_schema("a: 1\na: 2\n", '{"type": "object"}')

    assert result["status"] == "skipped"
    assert result["details"][0].startswith("The file cannot be read as YAML 1.2")


def test_a_long_message_is_shortened():
    schema = json.dumps({"type": "object", "properties": {"a": {"type": "string"}}})

    detail = check_schema("a: [" + ", ".join(["x" * 50] * 20) + "]\n", schema)["details"][0]

    assert detail.endswith("...") and len(detail) < 400


def test_the_checklist_runs_the_schema_check_only_on_valid_yaml():
    assert check_pipeline("a: [b\n", ".yml", '{"type": "object"}')["checks"][1]["details"] == ["The file is not valid YAML."]
    assert check_pipeline("a: b\n", ".yml", '{"type": "array"}')["valid"] is False
