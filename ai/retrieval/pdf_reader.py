"""Turns an uploaded PDF into markdown for the docs stage, for a platform whose
documentation is a file rather than a website.

A PDF holds positioned glyphs, not paragraphs, headings or code blocks, so this
rebuilds them from what each character carries: its font, size and position
(read with pdfplumber, on pdfminer.six). Plain text extraction is not enough for
two things the later stages need:

- Headings. Serialization cuts the docs into sections at markdown headings, so
  text with none is filed as one section under one concept. A line set larger
  than the body text becomes a heading, one level per size, largest first.
- Code. YAML means nothing without its indentation, and many PDFs place an
  indented line by moving it right rather than by writing spaces. A run of lines
  set wholly in a monospace font becomes a fenced code block, each line indented
  by how far right of the block's leftmost line it starts.

Some PDFs set headings in bold at the body size instead; a short line wholly in
bold becomes a heading one level below the sized ones. A table pdfplumber finds
(from its ruling lines and cell borders) becomes a markdown table at its place
on the page, so a row's cells stay together. A scanned PDF (pages that are
images) has no text to read and is refused rather than returned empty.
"""
import io
import re
import statistics
from collections import Counter
from typing import TypedDict

import pdfplumber
from pdfplumber.utils import extract_text
from pdfminer.pdfparser import PDFSyntaxError
from pdfplumber.utils.exceptions import PdfminerException

# Every PDF file starts with this marker (ISO 32000-1, 7.5.2). Checked before the
# reader runs, so a renamed file is refused with a clear reason.
_PDF_MAGIC = b"%PDF-"

# A line counts as a heading when its text is at least this much larger than the
# body text. Engineering guess: body text and its bold or italic runs share one
# size, while documentation headings are set 20% or more larger (GitLab's printed
# pages: 11 pt body, 13 to 24 pt headings).
_HEADING_SIZE_RATIO = 1.15
# Markdown has six heading levels; any smaller heading sizes share the last one.
_MAX_HEADING_LEVEL = 6
# A heading longer than this is a large-print paragraph, not a heading (a guess
# well above any real title).
_MAX_HEADING_CHARS = 200
# Font names that mark a monospace (code) font. PDF font names carry the family
# (often after a "ABCDEF+" subset prefix), so a substring test is enough, kept
# narrow where a short word is also part of other names ("Monotype", "EncodeSans").
_MONOSPACE_FONT = re.compile(
    r"mono(?!type)|courier|consol|codepro|firacode|\bcode\b|menlo|monaco|cousine|fixed|typewriter",
    re.IGNORECASE,
)
# Characters on one visual line differ in top position by less than this many
# points (sub- and superscripts, mixed fonts on one baseline). pdfplumber's own
# default tolerance.
_LINE_TOLERANCE = 3
# A bold line longer than this, or ending like a sentence, is emphasis in the
# text, not a heading (a guess, well above any real section title).
_MAX_BOLD_HEADING_CHARS = 80
_SENTENCE_END = (".", ":", ",", ";")
# A bold heading may be set a little smaller than the body text: in GitLab's
# printed variables page, 10.0 pt bold headings sit in 10.7 pt body text. Below
# this share of the body size, bold text is a caption or a footnote.
_BOLD_HEADING_MIN_RATIO = 0.9
# A bold heading stands apart from the line above it by more than this share of
# its size; a bold label run into the text ("Note", "Example") does not.
_BOLD_HEADING_MIN_GAP_RATIO = 0.6
# Two heading lines of one size are one wrapped heading when the second starts
# within this share of the first one's size below it.
_WRAPPED_HEADING_MAX_GAP_RATIO = 0.6
# A line in this share of the page at its top or bottom that repeats on at least
# this share of the pages is a running header or footer (a title, a page number).
_MARGIN_RATIO = 0.1
_RUNNING_LINE_PAGE_RATIO = 0.5
# A running header or footer sits at the same height on every page, give or take
# this many points; a line of text that only happens to repeat does not.
_RUNNING_LINE_POSITION_TOLERANCE = 3
# Body text that starts like markdown (a heading, a quote, a rule, a fence) is
# escaped, so it cannot change the document's structure.
_MARKDOWN_START = re.compile(r"^(#|>|`{3}|~{3}|[-*_=]{3,}\s*$)")
# A "table" pdfplumber finds with fewer rows or columns than this is a box drawn
# around text (a note, a code block's background), not a table.
_MIN_TABLE_ROWS = 2
_MIN_TABLE_COLUMNS = 2


class PdfDocument(TypedDict):
    markdown: str
    # Pages read, and pages in the file: fewer were read when the file is over the
    # page limit.
    page_count: int
    total_pages: int


class _Line(TypedDict):
    text: str
    size: float
    x0: float
    top: float
    bottom: float
    page: int
    # Distance from the line above on the same page; None for a page's first line.
    gap: float | None
    # In the page's top or bottom margin, where running headers and footers sit.
    margin: bool
    # Characters of text, a table's cells included, for the body size.
    weight: int
    monospace: bool
    bold: bool
    char_width: float
    # A table, already written as markdown, stands in the flow as one item.
    table: str | None


def _is_monospace(fontname: str) -> bool:
    return bool(_MONOSPACE_FONT.search(fontname or ""))


def _cell(text: str | None) -> str:
    # A cell wraps a long path or name after a hyphen: rejoin those without a space.
    text = re.sub(r"-\n(?=\S)", "-", text or "")
    return " ".join(text.split()).replace("|", "\\|")


def _markdown_table(rows: list[list[str | None]]) -> str:
    width = max(len(row) for row in rows)
    rows = [[_cell(c) for c in row] + [""] * (width - len(row)) for row in rows]
    header, *body = rows
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(row) + " |" for row in body if any(row)]
    return "\n".join(lines)


def _tables(page) -> list[tuple[tuple[float, float, float, float], str]]:
    found = []
    for table in page.find_tables():
        rows = table.extract()
        if len(rows) >= _MIN_TABLE_ROWS and max(len(r) for r in rows) >= _MIN_TABLE_COLUMNS:
            found.append((table.bbox, _markdown_table(rows)))
    return found


def _main_size(chars: list[dict]) -> float:
    sizes = Counter(round(c["size"], 1) for c in chars if not _is_monospace(c["fontname"]))
    return sizes.most_common(1)[0][0] if sizes else 0.0


def _inside(char: dict, bbox: tuple[float, float, float, float]) -> bool:
    x0, top, x1, bottom = bbox
    middle_x = (char["x0"] + char["x1"]) / 2
    middle_y = (char["top"] + char["bottom"]) / 2
    return x0 <= middle_x <= x1 and top <= middle_y <= bottom


def _lines(page, number: int) -> list[_Line]:
    """The page's visual lines and tables, top to bottom. Each line has the size
    of its largest character, where it starts, and whether it is set wholly in a
    monospace or a bold font."""
    tables = _tables(page)
    margin = page.height * _MARGIN_RATIO
    items: list[_Line] = []
    for bbox, markdown in tables:
        chars = [c for c in page.chars if _inside(c, bbox) and c["text"].strip()]
        # A table's size is that of most of its text, so that text counts toward
        # the body size: a document that is mostly tables has its body text in them.
        items.append({
            "text": "", "size": _main_size(chars), "x0": bbox[0], "top": bbox[1], "bottom": bbox[3],
            "page": number, "gap": None, "margin": False, "weight": len(chars),
            "monospace": False, "bold": False, "char_width": 0.0, "table": markdown,
        })
    for line in page.extract_text_lines(layout=False, strip=False, return_chars=True, y_tolerance=_LINE_TOLERANCE):
        chars = [c for c in line["chars"] if c["text"].strip() and not any(_inside(c, t[0]) for t in tables)]
        if not chars:
            continue
        # A line partly over a table keeps only its text outside the table.
        text = line["text"] if len(chars) == len([c for c in line["chars"] if c["text"].strip()]) else extract_text(chars)
        top = min(c["top"] for c in chars)
        bottom = max(c["bottom"] for c in chars)
        items.append({
            "text": text.strip(),
            "size": max(c["size"] for c in chars),
            "x0": chars[0]["x0"],
            "top": top,
            "bottom": bottom,
            "page": number,
            "gap": None,
            "margin": top < margin or bottom > page.height - margin,
            "weight": len(chars),
            "monospace": all(_is_monospace(c["fontname"]) for c in chars),
            "bold": all("bold" in (c["fontname"] or "").lower() for c in chars),
            "char_width": statistics.median(c["x1"] - c["x0"] for c in chars),
            "table": None,
        })
    items.sort(key=lambda item: item["top"])
    for above, item in zip(items, items[1:]):
        item["gap"] = item["top"] - above["bottom"]
    return items


def _without_running_lines(lines: list[_Line], page_count: int) -> list[_Line]:
    """The lines less running headers and footers: margin lines whose text, its
    digits aside (page numbers), repeats at the same height on many pages. Code
    is never one: a short line such as "paths:" can repeat in a margin."""
    if page_count < 2:
        return lines

    def candidate(line: _Line) -> bool:
        return line["margin"] and not line["table"] and not line["monospace"]

    def text(line: _Line) -> str:
        return re.sub(r"\d+", "#", line["text"])

    same_text: dict[str, list[_Line]] = {}
    for line in lines:
        if candidate(line):
            same_text.setdefault(text(line), []).append(line)
    needed = max(2, page_count * _RUNNING_LINE_PAGE_RATIO)

    def running(line: _Line) -> bool:
        pages = {
            other["page"]
            for other in same_text[text(line)]
            if abs(other["top"] - line["top"]) <= _RUNNING_LINE_POSITION_TOLERANCE
        }
        return len(pages) >= needed

    return [l for l in lines if not (candidate(l) and running(l))]


def _body_size(lines: list[_Line]) -> float:
    """The text size most characters outside code are set in."""
    sizes = Counter()
    for line in lines:
        if not line["monospace"] and line["size"] > 0:
            sizes[round(line["size"], 1)] += line["weight"]
    if not sizes:
        return max((line["size"] for line in lines), default=0.0)
    return sizes.most_common(1)[0][0]


def _heading_levels(lines: list[_Line], body: float) -> dict[float, int]:
    sizes = sorted({round(line["size"], 1) for line in lines if _is_heading_size(line, body)}, reverse=True)
    return {size: min(level, _MAX_HEADING_LEVEL) for level, size in enumerate(sizes, start=1)}


def _is_heading_size(line: _Line, body: float) -> bool:
    return (
        not line["table"]
        and not line["monospace"]
        and line["size"] >= body * _HEADING_SIZE_RATIO
        and len(line["text"]) <= _MAX_HEADING_CHARS
    )


def _is_bold_heading(line: _Line, body: float) -> bool:
    return (
        not line["table"]
        and not line["monospace"]
        and line["bold"]
        and line["size"] >= body * _BOLD_HEADING_MIN_RATIO
        and len(line["text"]) <= _MAX_BOLD_HEADING_CHARS
        and not line["text"].endswith(_SENTENCE_END)
        and (line["gap"] is None or line["gap"] > line["size"] * _BOLD_HEADING_MIN_GAP_RATIO)
    )


def _continues_heading(above: _Line, line: _Line) -> bool:
    return (
        line["page"] == above["page"]
        and line["gap"] is not None
        and line["gap"] <= above["size"] * _WRAPPED_HEADING_MAX_GAP_RATIO
    )


def _escaped(text: str) -> str:
    return "\\" + text if _MARKDOWN_START.match(text) else text


def _code_block(lines: list[_Line]) -> str:
    """Monospace lines as one fenced block, each indented by its distance from
    the block's leftmost line, in character widths."""
    left = min(line["x0"] for line in lines)
    width = statistics.median(line["char_width"] for line in lines) or 1.0
    body = "\n".join(" " * round((line["x0"] - left) / width) + line["text"] for line in lines)
    # A fence longer than any backtick run inside, so the code cannot close it.
    longest = max((len(run) for run in re.findall(r"`+", body)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{body}\n{fence}"


def _to_markdown(lines: list[_Line]) -> str:
    body = _body_size(lines)
    levels = _heading_levels(lines, body)
    bold_level = min(len(levels) + 1, _MAX_HEADING_LEVEL)

    def plain(item: _Line) -> bool:
        return not (item["table"] or item["monospace"] or _is_heading_size(item, body) or _is_bold_heading(item, body))

    blocks: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line["table"]:
            # A table that runs onto the next page, its header row repeated
            # there, is one table.
            previous = blocks[-1].split("\n") if blocks else []
            rows = line["table"].split("\n")
            if lines[i - 1]["table"] and lines[i - 1]["page"] < line["page"] and previous[:2] == rows[:2]:
                blocks[-1] += "\n" + "\n".join(rows[2:])
            else:
                blocks.append(line["table"])
            i += 1
        elif line["monospace"]:
            end = i
            while end < len(lines) and lines[end]["monospace"]:
                end += 1
            blocks.append(_code_block(lines[i:end]))
            i = end
        elif _is_heading_size(line, body):
            # A heading that wraps onto more lines of the same size is one heading.
            level = levels[round(line["size"], 1)]
            parts = [line["text"]]
            i += 1
            while (
                i < len(lines)
                and _is_heading_size(lines[i], body)
                and levels[round(lines[i]["size"], 1)] == level
                and _continues_heading(lines[i - 1], lines[i])
            ):
                parts.append(lines[i]["text"])
                i += 1
            blocks.append(f"{'#' * level} {' '.join(parts)}")
        elif _is_bold_heading(line, body):
            blocks.append(f"{'#' * bold_level} {line['text']}")
            i += 1
        else:
            # Consecutive body lines stay one block, each on its own line.
            end = i
            while end < len(lines) and plain(lines[end]):
                end += 1
            blocks.append("\n".join(_escaped(l["text"]) for l in lines[i:end]))
            i = end
    return "\n\n".join(blocks)


def convert_pdf(content: bytes, max_pages: int, min_chars: int) -> PdfDocument:
    """The PDF as markdown, with its headings and code blocks rebuilt. Raises
    ValueError for bytes that are not a PDF, a PDF that cannot be read, or one with
    fewer than `min_chars` characters of text (a scanned or empty document). Only
    the first `max_pages` pages are read."""
    if not content.startswith(_PDF_MAGIC):
        raise ValueError("the file is not a PDF")
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            total_pages = len(pdf.pages)
            pages = pdf.pages[:max_pages]
            # Body size and heading levels are decided over the whole document, so
            # a page with one heading and little text cannot read it as body text.
            lines = [line for number, page in enumerate(pages) for line in _lines(page, number)]
    except (PdfminerException, PDFSyntaxError, ValueError, KeyError, TypeError) as e:
        raise ValueError("the PDF could not be read") from e
    markdown = _to_markdown(_without_running_lines(lines, len(pages)))
    if len(markdown) < min_chars:
        raise ValueError("the PDF has no text to read (a scanned PDF needs OCR first)")
    return {"markdown": markdown, "page_count": len(pages), "total_pages": total_pages}
