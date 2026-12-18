"""pdf_reader unit tests, against real PDFs read by the real reader (no mock).

Tests verify:
  1. Every page's text comes back, in page order, with the page count.
  2. Only the first max_pages pages are read.
  3. Bytes that are not a PDF are refused before the reader runs.
  4. A PDF with no text (a scanned or blank one) is refused, not returned empty.
  5. A file that starts like a PDF but is broken is refused with a ValueError.
"""
import pytest

from pdf_reader import convert_pdf
from tests.pdf_samples import text_pdf

LINE_ONE = "stages: build test deploy, each job runs in one stage of the pipeline"
LINE_TWO = "rules: decide when a job is added to the pipeline, evaluated in order"


def test_reads_every_page_in_order():
    document = convert_pdf(text_pdf([LINE_ONE, LINE_TWO]), max_pages=10, min_chars=20)
    assert document["page_count"] == 2
    assert LINE_ONE in document["text"]
    assert LINE_TWO in document["text"]
    assert document["text"].index(LINE_ONE) < document["text"].index(LINE_TWO)


def test_reads_only_the_first_max_pages():
    document = convert_pdf(text_pdf([LINE_ONE, LINE_TWO]), max_pages=1, min_chars=20)
    assert document["page_count"] == 1
    assert document["total_pages"] == 2
    assert LINE_TWO not in document["text"]


def test_refuses_a_file_that_is_not_a_pdf():
    with pytest.raises(ValueError, match="not a PDF"):
        convert_pdf(b"<html>docs</html>", max_pages=10, min_chars=20)


def test_refuses_a_pdf_with_no_text():
    with pytest.raises(ValueError, match="no text"):
        convert_pdf(text_pdf(["", ""]), max_pages=10, min_chars=20)


def test_refuses_a_broken_pdf():
    with pytest.raises(ValueError):
        convert_pdf(b"%PDF-1.4\nthis is not really a pdf", max_pages=10, min_chars=20)


def test_keeps_backslashes_as_written():
    # Crawl4AI's own PDF-to-markdown step decodes escapes, turning \\n into a newline.
    line = r"script: echo a\\nb, a Windows path C:\\new\\tools, more words to pass the floor"
    document = convert_pdf(text_pdf([line]), max_pages=10, min_chars=20)
    assert r"a\nb" in document["text"]
    assert r"C:\new\tools" in document["text"]
