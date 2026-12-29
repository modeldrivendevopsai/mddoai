"""stages/docs/uploads.py and the docs stage's uploaded-PDF path, with the real
journal (in process) keeping the text. Only retrieval's HTTP call is mocked.

Tests verify:
  1. save_pdf() sends the PDF to retrieval, keeps the markdown it returns under a
     safe, unique name, and reports the name a person uploaded and the page count.
  2. Two uploads of the same file get two names, so neither replaces the other.
  3. A file name with folders or unsafe characters cannot reach the journal as is.
  4. docs_stage() with context["document_upload"] returns the kept text and never
     crawls, even when a seed_url is also there, and adds the platform schema
     after it when the run asks for the schema in the documentation.
  5. docs_stage() fails with a clear reason when the upload is no longer kept.
  6. Mock names the uploaded file, not an empty URL.
  7. A refusal from retrieval (4xx) propagates, and nothing is kept.
  8. A rerun reads the same PDF again; a rerun with a URL crawls it instead, and
     one with another uploaded PDF reads that PDF, even in a run that crawled a URL.
"""
from unittest.mock import MagicMock, patch

import httpx
import pytest

from clients import journal_client, retrieval_client
from cicd_platform_builder.stages.docs import agent as docs_stage
from cicd_platform_builder.stages.docs import uploads

MARKDOWN = "## Keywords\n\nstages: the order jobs run in.\n\nrules: when a job runs."


def _retrieval_returns(markdown: str = MARKDOWN, page_count: int = 3) -> MagicMock:
    response = MagicMock()
    response.json.return_value = {"markdown": markdown, "page_count": page_count, "total_pages": page_count}
    response.raise_for_status.return_value = None
    return response


def test_save_pdf_keeps_the_markdown_and_reports_the_upload():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _retrieval_returns()
        saved = uploads.save_pdf("TeamCity Manual.pdf", b"%PDF-1.4 bytes")

    sent = mock_httpx.post.call_args
    assert sent.args[0].endswith("/convert/pdf")
    assert sent.kwargs["files"]["file"][:2] == ("TeamCity Manual.pdf", b"%PDF-1.4 bytes")
    assert saved["filename"] == "TeamCity_Manual.pdf"
    assert saved["page_count"] == 3
    assert saved["document_upload"].endswith("-TeamCity_Manual.md")
    assert journal_client.get_upload(uploads.AGENT, saved["document_upload"]) == MARKDOWN


def test_two_uploads_of_one_file_are_kept_apart():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _retrieval_returns()
        first = uploads.save_pdf("manual.pdf", b"%PDF-")
        second = uploads.save_pdf("manual.pdf", b"%PDF-")
    assert first["document_upload"] != second["document_upload"]
    assert sorted(journal_client.list_uploads(uploads.AGENT)) == sorted(
        [first["document_upload"], second["document_upload"]]
    )


@pytest.mark.parametrize("filename", ["../../etc/passwd.pdf", "a;rm -rf.pdf", ".pdf", "..."])
def test_an_unsafe_file_name_is_made_safe(filename):
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _retrieval_returns()
        saved = uploads.save_pdf(filename, b"%PDF-")
    name = saved["document_upload"]
    assert "/" not in name and ";" not in name and " " not in name
    assert journal_client.get_upload(uploads.AGENT, name) == MARKDOWN


def test_a_refused_pdf_propagates_and_nothing_is_kept():
    refused = httpx.Response(422, json={"detail": "scan.pdf: the PDF has no text to read"},
                             request=httpx.Request("POST", "http://retrieval/convert/pdf"))
    with patch.object(retrieval_client.httpx, "post", return_value=refused):
        with pytest.raises(httpx.HTTPStatusError):
            uploads.save_pdf("scan.pdf", b"%PDF-")
    assert journal_client.list_uploads(uploads.AGENT) == []


def test_docs_stage_reads_the_uploaded_pdf_instead_of_crawling():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _retrieval_returns()
        saved = uploads.save_pdf("gitlab.pdf", b"%PDF-")
        mock_httpx.post.reset_mock()
        result = docs_stage.docs_stage(
            {"seed_url": "https://example.com/docs", "document_upload": saved["document_upload"]}
        )

    mock_httpx.post.assert_not_called()
    assert result.startswith("Read the uploaded PDF gitlab.pdf.")
    assert MARKDOWN in result


def test_docs_stage_adds_the_platform_schema_after_the_uploaded_pdf():
    schema = {"url": "https://schemas.example/ci.json", "content": '{"type":"object"}'}
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _retrieval_returns()
        saved = uploads.save_pdf("gitlab.pdf", b"%PDF-")
    with patch.object(retrieval_client, "fetch_schema", return_value=schema):
        result = docs_stage.docs_stage({
            "seed_url": "", "document_upload": saved["document_upload"],
            "schema_url": schema["url"], "schema_in_docs": True,
        })

    assert result.startswith("Read the uploaded PDF gitlab.pdf. Added the platform schema from")
    assert result.index(MARKDOWN) < result.index('{"type":"object"}')


def test_docs_stage_fails_clearly_when_the_upload_is_gone():
    with pytest.raises(ValueError, match="no longer kept"):
        docs_stage.docs_stage({"seed_url": "", "document_upload": f"{'0' * 32}-gone.md"})


def test_mock_names_the_uploaded_file():
    result = docs_stage.docs_stage({"seed_url": "", "document_upload": f"{'0' * 32}-manual.md", "mock": True})
    assert "[MOCKED]" in result and "manual.pdf" in result


def _run_started_from_a_pdf(mock_httpx):
    from cicd_platform_builder import pipeline

    mock_httpx.post.return_value = _retrieval_returns()
    saved = uploads.save_pdf("manual.pdf", b"%PDF-")
    run = pipeline.IntegrationRun()
    run.run_stage({"platform_description": "TeamCity", "seed_url": "", "document_upload": saved["document_upload"]})
    return run


def test_a_rerun_with_no_url_reads_the_same_pdf_again():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        run = _run_started_from_a_pdf(mock_httpx)
        mock_httpx.post.reset_mock()
        run.rerun()
        run._last_thread.join(timeout=5)

    mock_httpx.post.assert_not_called()
    assert run.last_output.startswith("Read the uploaded PDF manual.pdf.")


def test_a_rerun_with_a_url_crawls_it_instead_of_the_pdf():
    from helpers import _fake_fetch_response

    with patch.object(retrieval_client, "httpx") as mock_httpx:
        run = _run_started_from_a_pdf(mock_httpx)
        mock_httpx.post.return_value = _fake_fetch_response(confidence=0.75)
        run.rerun({"seed_url": "https://example.com/docs"})
        run._last_thread.join(timeout=5)

    assert mock_httpx.post.call_args.kwargs["json"]["url"] == "https://example.com/docs"
    assert run.last_output.startswith("Fetched 1 page(s) from https://example.com/docs")
    assert "document_upload" not in run.last_context


def test_a_rerun_with_another_pdf_reads_that_one():
    with patch.object(retrieval_client, "httpx") as mock_httpx:
        run = _run_started_from_a_pdf(mock_httpx)
        mock_httpx.post.return_value = _retrieval_returns("## Variables\n\nCI_COMMIT_SHA: the commit.")
        replacement = uploads.save_pdf("variables.pdf", b"%PDF-")
        run.rerun({"document_upload": replacement["document_upload"]})
        run._last_thread.join(timeout=5)

    assert run.last_output.startswith("Read the uploaded PDF variables.pdf.")
    assert "CI_COMMIT_SHA" in run.last_output


def test_a_rerun_with_another_pdf_replaces_a_crawled_url():
    from cicd_platform_builder import pipeline
    from helpers import _fake_fetch_response

    with patch.object(retrieval_client, "httpx") as mock_httpx:
        mock_httpx.post.return_value = _fake_fetch_response(confidence=0.75)
        run = pipeline.IntegrationRun()
        run.run_stage({"platform_description": "TeamCity", "seed_url": "https://example.com/docs"})
        mock_httpx.post.return_value = _retrieval_returns()
        saved = uploads.save_pdf("manual.pdf", b"%PDF-")
        mock_httpx.post.reset_mock()
        run.rerun({"document_upload": saved["document_upload"]})
        run._last_thread.join(timeout=5)

    mock_httpx.post.assert_not_called()
    assert run.last_output.startswith("Read the uploaded PDF manual.pdf.")
