"""stages/docs/schema_fit.py unit tests: cutting a platform schema down to the
documentation's length limit.

Tests verify:
  1. A schema within the limit comes back unchanged.
  2. A longer one loses its largest named parts ("definitions" or "$defs"),
     biggest first, only as many as it takes, and stays valid JSON.
  3. One that is still too long without every named part gives None.
  4. The length is counted on the compact JSON it returns.
"""
import json

from cicd_platform_builder.stages.docs.schema_fit import fit_schema


def _compact(value) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _schema(**parts) -> str:
    return _compact({"type": "object", "properties": {"steps": {"$ref": "#/definitions/step"}}, **parts})


def test_a_schema_within_the_limit_comes_back_unchanged():
    content = _schema(definitions={"step": {"type": "string"}})

    assert fit_schema(content, len(content)) == (content, [])


def test_a_long_schema_loses_its_largest_parts_first_and_only_as_many_as_it_takes():
    definitions = {"step": {"type": "string"}, "task": {"enum": ["t" * 500]}, "job": {"enum": ["j" * 300]}}
    content = _schema(definitions=definitions)

    fitted, left_out = fit_schema(content, len(content) - 400)

    schema = json.loads(fitted)
    assert left_out == ["task"]
    assert len(fitted) <= len(content) - 400
    assert schema["definitions"]["step"] == {"type": "string"}
    assert schema["definitions"]["job"] == definitions["job"]
    assert set(schema["definitions"]["task"]) == {"$comment"}
    assert schema["properties"] == {"steps": {"$ref": "#/definitions/step"}}


def test_parts_under_defs_are_cut_too_biggest_first_across_both_kinds():
    content = _schema(definitions={"task": {"enum": ["t" * 500]}}, **{"$defs": {"job": {"enum": ["j" * 600]}}})

    fitted, left_out = fit_schema(content, len(content) - 800)

    assert left_out == ["job", "task"]
    assert len(fitted) <= len(content) - 800


def test_a_schema_still_too_long_without_every_named_part_gives_none():
    content = _schema(description="x" * 1000, definitions={"task": {"enum": ["t" * 500]}})

    assert fit_schema(content, 600) is None


def test_a_schema_with_no_named_parts_gives_none_when_too_long():
    content = _compact({"description": "x" * 100})

    assert fit_schema(content, 50) is None


def test_a_schema_exactly_at_the_limit_is_not_cut():
    content = _schema(definitions={"task": {"enum": ["t" * 500]}})

    assert fit_schema(content, len(content)) == (content, [])


def test_parts_no_bigger_than_their_placeholder_are_kept():
    content = _schema(description="x" * 1000, definitions={"a": {}, "b": {"type": "string"}})

    assert fit_schema(content, 900) is None


def test_parts_of_the_same_size_are_cut_in_name_order():
    content = _schema(definitions={"b": {"enum": ["y" * 300]}, "a": {"enum": ["x" * 300]}})

    _, left_out = fit_schema(content, len(content) - 100)

    assert left_out == ["a"]


def test_a_schema_that_is_not_an_object_or_has_no_object_of_parts_gives_none():
    assert fit_schema(_compact(["x" * 100]), 50) is None
    assert fit_schema(_compact({"definitions": ["x" * 100]}), 50) is None


def test_the_length_is_counted_on_the_compact_json_returned_not_on_the_input():
    spaced = json.dumps(json.loads(_schema(definitions={"task": {"enum": ["t" * 500]}, "job": {"type": "object"}})), indent=4)

    fitted, left_out = fit_schema(spaced, len(spaced) - 1)

    assert left_out == []
    assert len(fitted) < len(spaced)
    assert json.loads(fitted) == json.loads(spaced)
