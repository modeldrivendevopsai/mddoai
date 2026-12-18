"""yaml_reader.py: a pipeline file read as YAML 1.2. Real YAML in, nothing mocked."""
import pytest

from yaml_reader import read_yaml

_CANNOT_BE_READ = "The file contains a value that cannot be read"
_REFERS_TO_ITSELF = "The file refers to itself through an anchor"

# Each list holds the one before it twice, then the last list holds itself.
_SHARED_THEN_SELF = (
    "a0: &a0 [1, 1]\n"
    + "".join(f"a{n}: &a{n} [*a{n - 1}, *a{n - 1}]\n" for n in range(1, 12))
    + "p: &p [*a11, *p]\n"
)


def test_a_file_is_read_as_plain_data():
    assert read_yaml("a: [1, two]\nb: {c: null}\n") == ({"a": [1, "two"], "b": {"c": None}}, None)


def test_a_file_with_nothing_in_it_reads_as_nothing():
    assert read_yaml("") == (None, None)


def test_yaml_1_2_keeps_on_a_key_and_a_port_mapping_text():
    # YAML 1.1 reads `on` as true and 8080:80 as a number; YAML 1.2 does not.
    assert read_yaml("on: push\nport: 8080:80\n") == ({"on": "push", "port": "8080:80"}, None)


def test_a_date_is_text_as_json_has_no_dates():
    assert read_yaml("when: 2026-12-10\n") == ({"when": "2026-12-10"}, None)


def test_keys_are_text_as_json_writes_them():
    assert read_yaml("2: a\ntrue: b\nnull: c\n1.5: d\n") == ({"2": "a", "true": "b", "null": "c", "1.5": "d"}, None)


def test_merge_keys_are_expanded():
    data, problem = read_yaml(".base: &base {runs-on: ubuntu}\nbuild:\n  <<: *base\n  steps: []\n")

    assert problem is None
    assert data["build"] == {"runs-on": "ubuntu", "steps": []}


def test_a_node_used_twice_is_not_a_cycle():
    assert read_yaml("a: &a [1]\nb: [*a, *a]\n") == ({"a": [1], "b": [[1], [1]]}, None)


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("job:\n  script: [a]\njob:\n  script: [b]\n", "the key 'job' appears twice at the same level (line 3)"),
        ("job:\n  script: [a]\n  script: [b]\n", "the key 'script' appears twice at the same level (line 3)"),
        ("{a: 1, a: 2}\n", "the key 'a' appears twice at the same level (line 1)"),
        ("- name: x\n  name: y\n", "the key 'name' appears twice at the same level (line 2)"),
        ('a: 1\n"a": 2\n', "the key 'a' appears twice at the same level (line 2)"),
        ('"a\\nb": 1\n"a\\nb": 2\n', "the key 'a\\nb' appears twice at the same level (line 2)"),
        ('1: a\n"1": b\n', "the key '1' appears twice at the same level"),
        ('true: a\n"true": b\n', "the key 'true' appears twice at the same level"),
    ],
    ids=[
        "a job named twice",
        "inside a job",
        "in a flow mapping",
        "in a list item",
        "once quoted, once not",
        "a key with a line break",
        "a number and a text that look alike",
        "a boolean and a text that look alike",
    ],
)
def test_a_key_written_twice_at_the_same_level_is_a_problem_that_names_it(content, problem):
    assert read_yaml(content) == (None, problem)


def test_a_long_repeated_key_is_shortened_in_the_problem():
    _, problem = read_yaml(f"{'k' * 800}: 1\n{'k' * 800}: 2\n")

    assert problem.startswith(f"the key '{'k' * 300}...' appears twice")


@pytest.mark.parametrize(
    "content",
    ["build:\n  script: [a]\ntest:\n  script: [b]\n", "a:\n  a: 1\n"],
    ids=["the same key in two jobs", "the same key one level down"],
)
def test_the_same_key_in_different_places_is_not_a_duplicate(content):
    assert read_yaml(content)[1] is None


def test_a_syntax_error_says_which_line():
    assert read_yaml("stages: [build\n")[1].endswith("(line 2)")


def test_a_second_document_is_named_as_the_problem():
    assert read_yaml("a: 1\n---\nb: 2\n") == (None, "expected a single document in the stream, but found another document (line 2)")


def test_a_list_as_a_key_is_a_problem_not_text_that_looks_like_a_list():
    assert read_yaml("? [a, b]\n: x\n") == (None, "A key is a list, which a pipeline file cannot use")


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ("a: " + "9" * 5000 + "\n", _CANNOT_BE_READ),
        ("a: !!bool maybe\n", _CANNOT_BE_READ),
        ("!!binary YQ==: x\n", _CANNOT_BE_READ),
        ("[" * 5000 + "]" * 5000, "The file is nested too deeply"),
    ],
    ids=["a number too long to read", "a boolean that is not one", "a key that is bytes", "nested too deeply"],
)
def test_content_the_reader_cannot_handle_is_a_problem_not_an_error(content, problem):
    assert read_yaml(content) == (None, problem)


def test_a_python_tag_is_a_problem_not_run():
    data, problem = read_yaml("a: !!python/object:os.system x\n")

    assert data is None
    assert "python/object:os.system" in problem


def test_nested_merges_that_would_expand_enormously_are_a_problem():
    # Each level merges the one before it ten times, so expanding the merges
    # would multiply the work by ten at every level.
    lines = ["a0: &a0 {x: 1}"]
    for level in range(1, 21):
        lines.append(f"a{level}: &a{level} {{<<: [{', '.join([f'*a{level - 1}'] * 10)}]}}")

    assert read_yaml("\n".join(lines) + "\n") == (None, "The file's anchors and merge keys expand to too many values")


@pytest.mark.parametrize(
    "content",
    ["a: &a [*a]\n", "a: &a {<<: *a}\n", _SHARED_THEN_SELF],
    ids=["a list in itself", "a mapping merging itself", "a list of shared lists that holds itself"],
)
def test_a_file_that_contains_itself_is_a_problem_found_at_once(content):
    # Reading such a file as data never ends: the third takes about a minute and
    # hundreds of MB if it is not caught first.
    assert read_yaml(content) == (None, _REFERS_TO_ITSELF)
