"""pdf_reader unit tests, against real PDFs read by the real reader (no mock).

Tests verify:
  1. Every page's text comes back, in page order, with the page count.
  2. Only the first max_pages pages are read, and the total is still reported.
  3. Bytes that are not a PDF, a broken PDF, and a PDF with no text are refused.
  4. Lines larger than the body text become markdown headings, one level per
     size, and a heading that wraps onto two lines stays one heading.
  5. A short bold line at the body size becomes a heading below the sized ones.
  6. A run of monospace lines becomes one fenced code block whose indentation
     comes from where each line starts, even with no spaces written in the PDF
     (the YAML case from the review of the first version).
  7. A table with borders becomes a markdown table, each row's cells together,
     and one that runs onto the next page, its header repeated, stays one table.
  8. Backslashes in code are kept as written.
  9. A header or footer repeated on every page (a title, a page number) is left
     out, so it does not become a heading on every page; a line of code that
     only happens to repeat in the margins is kept.
 10. Two separate headings of one size, one under the other, stay two headings.
 11. A bold label run into the text ("Example") is not a heading.
 12. Body text that starts like markdown ("# ...") is escaped, so it cannot
     start a section.
"""
import pytest

from pdf_reader import convert_pdf
from tests.pdf_samples import BODY, BOLD, MONO, pdf, text_pdf

LINE_ONE = "stages: build test deploy, each job runs in one stage of the pipeline"
LINE_TWO = "rules: decide when a job is added to the pipeline, evaluated in order"
# Courier at 10 pt is 6 pt per character.
MONO_SIZE, MONO_WIDTH = 10, 6


def _markdown(pages, rules=None) -> str:
    return convert_pdf(pdf(pages, rules), max_pages=10, min_chars=20)["markdown"]


def test_reads_every_page_in_order():
    document = convert_pdf(text_pdf([LINE_ONE, LINE_TWO]), max_pages=10, min_chars=20)
    assert document["page_count"] == 2
    assert document["markdown"].index(LINE_ONE) < document["markdown"].index(LINE_TWO)


def test_reads_only_the_first_max_pages():
    document = convert_pdf(text_pdf([LINE_ONE, LINE_TWO]), max_pages=1, min_chars=20)
    assert document["page_count"] == 1
    assert document["total_pages"] == 2
    assert LINE_TWO not in document["markdown"]


def test_refuses_a_file_that_is_not_a_pdf():
    with pytest.raises(ValueError, match="not a PDF"):
        convert_pdf(b"<html>docs</html>", max_pages=10, min_chars=20)


def test_refuses_a_pdf_with_no_text():
    with pytest.raises(ValueError, match="no text"):
        convert_pdf(text_pdf(["", ""]), max_pages=10, min_chars=20)


def test_refuses_a_broken_pdf():
    with pytest.raises(ValueError):
        convert_pdf(b"%PDF-1.4\nthis is not really a pdf", max_pages=10, min_chars=20)


def test_larger_lines_become_headings_one_level_per_size():
    markdown = _markdown([[
        (BODY, 24, 72, 60, "Tutorial: Create and run your first"),
        (BODY, 24, 72, 90, "GitLab CI/CD pipeline"),
        (BODY, 11, 72, 130, LINE_ONE),
        (BODY, 17, 72, 170, "Prerequisites"),
        (BODY, 11, 72, 200, LINE_TWO),
        (BODY, 13, 72, 240, "If you have no runner"),
        (BODY, 11, 72, 270, LINE_ONE),
    ]])
    lines = markdown.splitlines()
    assert "# Tutorial: Create and run your first GitLab CI/CD pipeline" in lines
    assert "## Prerequisites" in lines
    assert "### If you have no runner" in lines
    assert LINE_ONE in lines and LINE_TWO in lines


def test_a_short_bold_line_at_body_size_becomes_a_heading():
    markdown = _markdown([[
        (BODY, 11, 72, 60, LINE_ONE),
        (BOLD, 11, 72, 100, "Variable availability"),
        (BODY, 11, 72, 130, LINE_TWO),
        (BOLD, 11, 72, 160, "Note: this bold sentence is emphasis, not a heading."),
    ]])
    lines = markdown.splitlines()
    assert "# Variable availability" in lines
    assert "Note: this bold sentence is emphasis, not a heading." in lines


def test_monospace_lines_become_a_fenced_block_indented_by_position():
    code = [(0, "build-job:"), (1, "stage: build"), (1, "script:"), (2, '- echo "Hello"'), (0, "test-job:")]
    lines = [(BODY, 11, 72, 60, "Paste this sample code into .gitlab-ci.yml, at the root of the repository:")]
    lines += [
        (MONO, MONO_SIZE, 72 + 2 * depth * MONO_WIDTH, 90 + 14 * n, text) for n, (depth, text) in enumerate(code)
    ]
    lines += [(BODY, 11, 72, 90 + 14 * len(code) + 20, LINE_ONE)]
    markdown = _markdown([lines])
    assert '```\nbuild-job:\n  stage: build\n  script:\n    - echo "Hello"\ntest-job:\n```' in markdown
    assert markdown.index("```") > markdown.index("Paste this") and markdown.rindex("```") < markdown.index(LINE_ONE)


def test_a_bordered_table_becomes_a_markdown_table():
    columns = [72, 250, 340, 540]
    rows = [("Variable", "Availability", "Description"),
            ("CI_COMMIT_SHA", "Pre-pipeline", "The commit revision the project is built for."),
            ("CI_JOB_ID", "Job-only", "The internal ID of the job.")]
    tops = [100, 120, 140, 160]
    lines = [(BODY, 11, 72, 60, LINE_ONE)]
    lines += [(BODY, 9, x + 4, top + 14, cell) for top, row in zip(tops, rows) for x, cell in zip(columns, row)]
    rules = [(columns[0], top, columns[-1], top) for top in tops]
    rules += [(x, tops[0], x, tops[-1]) for x in columns]
    markdown = _markdown([lines], [rules])
    assert "| Variable | Availability | Description |" in markdown
    assert "| CI_COMMIT_SHA | Pre-pipeline | The commit revision the project is built for. |" in markdown
    assert markdown.index(LINE_ONE) < markdown.index("| Variable")


def _bordered_table(rows, tops, columns=(72, 250, 540)):
    lines = [(BODY, 9, x + 4, top + 14, cell) for top, row in zip(tops, rows) for x, cell in zip(columns, row)]
    rules = [(columns[0], top, columns[-1], top) for top in tops]
    rules += [(x, tops[0], x, tops[-1]) for x in columns]
    return lines, rules


def test_a_table_that_runs_onto_the_next_page_stays_one_table():
    header = ("Runner executor", "Default path of the cache")
    first, first_rules = _bordered_table([header, ("Shell", "Locally, in the home directory.")], [100, 120, 140])
    second, second_rules = _bordered_table([header, ("Docker", "Locally, in Docker volumes.")], [100, 120, 140])
    markdown = _markdown([[(BODY, 11, 72, 60, LINE_ONE)] + first, second + [(BODY, 11, 72, 200, LINE_TWO)]],
                         [first_rules, second_rules])
    assert markdown.count("| Runner executor |") == 1
    assert "| Shell | Locally, in the home directory. |\n| Docker | Locally, in Docker volumes. |" in markdown


def test_keeps_backslashes_as_written():
    line = r"script: echo a\nb, a Windows path C:\new\tools"
    markdown = _markdown([[(BODY, 11, 72, 60, LINE_ONE), (MONO, MONO_SIZE, 72, 90, line)]])
    assert line in markdown


def test_leaves_out_a_header_and_footer_repeated_on_every_page():
    pages = [
        [
            (BOLD, 9, 72, 30, "GitLab Docs"),
            (BODY, 11, 72, 144, text),
            # A footer's height can differ by a fraction of a point between pages.
            (BODY, 9, 300, 769.0 + 0.6 * number, f"Page {number}"),
        ]
        for number, text in enumerate([LINE_ONE, LINE_TWO, LINE_ONE], start=1)
    ]
    markdown = _markdown(pages)
    assert "GitLab Docs" not in markdown
    assert "Page" not in markdown
    assert markdown.count(LINE_ONE) == 2 and LINE_TWO in markdown


def test_keeps_a_code_line_that_happens_to_repeat_in_the_margins():
    # "paths:" falls at the foot of one page and the top of the next ones, as in
    # GitLab's caching page: it is YAML, not a footer.
    pages = [
        [(BODY, 11, 72, 144, LINE_ONE), (MONO, MONO_SIZE, 72, 740, "cache:"), (MONO, MONO_SIZE, 84, 754, "paths:")],
        [(MONO, MONO_SIZE, 84, 40, "paths:"), (MONO, MONO_SIZE, 96, 54, "- vendor/ruby"), (BODY, 11, 72, 144, LINE_TWO)],
        [(MONO, MONO_SIZE, 84, 60, "paths:"), (MONO, MONO_SIZE, 96, 74, "- .yarn-cache/"), (BODY, 11, 72, 144, LINE_ONE)],
    ]
    assert _markdown(pages).count("paths:") == 3


def test_two_headings_of_one_size_apart_stay_two_headings():
    markdown = _markdown([[
        (BODY, 17, 72, 100, "Variables"),
        (BODY, 17, 72, 150, "Predefined variables"),
        (BODY, 11, 72, 190, LINE_ONE),
    ]])
    lines = markdown.splitlines()
    assert "# Variables" in lines and "# Predefined variables" in lines


def test_a_bold_label_run_into_the_text_is_not_a_heading():
    markdown = _markdown([[
        (BODY, 11, 72, 100, LINE_ONE),
        (BOLD, 11, 72, 114, "Example"),
        (BODY, 11, 72, 128, LINE_TWO),
    ]])
    assert "Example" in markdown.splitlines()


def test_body_text_that_looks_like_markdown_is_escaped():
    markdown = _markdown([[
        (BODY, 11, 72, 100, LINE_ONE),
        (BODY, 11, 72, 114, "# Install the runner before the first job"),
    ]])
    assert "\\# Install the runner before the first job" in markdown.splitlines()
