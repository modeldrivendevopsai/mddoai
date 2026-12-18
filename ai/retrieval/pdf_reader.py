"""Turns an uploaded PDF into text for the docs stage, for a platform whose
documentation is a file rather than a website.

Reads with pypdf, the reader Crawl4AI's own PDF support is built on, so no heavy
dependency comes in. Its text is kept as pypdf extracts it, line breaks and
indentation included: Crawl4AI's own PDF-to-markdown step is not used, because it
joins lines into paragraphs and decodes backslash escapes, which breaks the YAML
and shell examples a CI/CD reference is made of. A table's cells come out as
lines of text, not a markdown table. A scanned PDF (pages that are images) has no
text to read and is refused rather than returned empty.
"""
import io
from typing import TypedDict

from pypdf import PdfReader
from pypdf.errors import PdfReadError

# Every PDF file starts with this marker (ISO 32000-1, 7.5.2). Checked before the
# reader runs, so a renamed file is refused with a clear reason.
_PDF_MAGIC = b"%PDF-"


class PdfDocument(TypedDict):
    text: str
    # Pages read, and pages in the file: fewer were read when the file is over the
    # page limit.
    page_count: int
    total_pages: int


def convert_pdf(content: bytes, max_pages: int, min_chars: int) -> PdfDocument:
    """The PDF's text, pages separated by a blank line. Raises ValueError for bytes
    that are not a PDF, a PDF that cannot be read, or one with fewer than
    `min_chars` characters of text (a scanned or empty document). Only the first
    `max_pages` pages are read."""
    if not content.startswith(_PDF_MAGIC):
        raise ValueError("the file is not a PDF")
    try:
        reader = PdfReader(io.BytesIO(content))
        total_pages = len(reader.pages)
        pages = [reader.pages[i].extract_text() or "" for i in range(min(total_pages, max_pages))]
    except (PdfReadError, ValueError, KeyError, TypeError) as e:
        raise ValueError("the PDF could not be read") from e
    text = "\n\n".join(page.strip("\n") for page in pages if page.strip())
    if len(text) < min_chars:
        raise ValueError("the PDF has no text to read (a scanned PDF needs OCR first)")
    return {"text": text, "page_count": len(pages), "total_pages": total_pages}
