"""Documentation uploaded as a PDF, instead of a URL to crawl.

The PDF is read once, at upload: retrieval turns it into markdown and the journal
keeps that as an upload under the docs stage's name. A run carries
only the kept file's name (context["document_upload"]), so a draft sent back for
another try reads the same text again without the PDF being uploaded twice.
"""
import re
import uuid
from pathlib import Path

from clients import journal_client, retrieval_client

# The name the journal keeps docs uploads under, as psm/atl/acceleo keep theirs.
AGENT = "docs"
# The journal's own rule for a file name, and a cap well inside its 255 characters.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
_MAX_STEM_CHARS = 100
# The random part that keeps two uploads of "manual.pdf" apart: uuid4().hex.
_PREFIX_CHARS = 32


def _stored_name(filename: str) -> str:
    stem = _UNSAFE.sub("_", Path(filename).stem)[:_MAX_STEM_CHARS].strip("._") or "document"
    return f"{uuid.uuid4().hex}-{stem}.md"


def display_name(stored_name: str) -> str:
    """The name a person uploaded, as far as it survives: "manual.pdf" for a
    file kept as "<random>-manual.md"."""
    return f"{stored_name[_PREFIX_CHARS + 1:].removesuffix('.md')}.pdf"


def save_pdf(filename: str, content: bytes) -> dict:
    """Reads the PDF's text and keeps it for a run to start from. Returns
    {"document_upload": the name to start a run with, "filename", "page_count",
    "total_pages"}: page_count is below total_pages when only the first pages were
    read. Raises httpx.HTTPStatusError when retrieval refuses the file."""
    document = retrieval_client.convert_pdf(filename, content)
    name = _stored_name(filename)
    journal_client.save_upload(AGENT, name, document["markdown"])
    return {
        "document_upload": name,
        "filename": display_name(name),
        "page_count": document["page_count"],
        "total_pages": document["total_pages"],
    }


def read_document(name: str) -> str | None:
    """The kept text of an uploaded PDF, or None when there is no such upload."""
    return journal_client.get_upload(AGENT, name)
