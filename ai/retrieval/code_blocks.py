"""Keeping code blocks whole between a documentation page and the model: their
lines survive the HTML conversion, and no later step cuts one apart."""
import logging

from crawl4ai.content_scraping_strategy import LXMLWebScrapingStrategy, unwrap_orphaned_noscript
from crawl4ai.models import ScrapingResult
from lxml import etree
from lxml import html as lxml_html

logger = logging.getLogger(__name__)

CODE_FENCE = "```"

# Inside <pre>, syntax highlighters put one line of code in each of these.
_LINE_TAGS = ("div", "p", "li", "tr")
# A browser does not show the text of these, so it is not part of the code.
_UNSHOWN_TAGS = ("script", "style", "template", "noscript")
# A link starting like this does not lead to another page.
_NOT_ANOTHER_PAGE = ("#", "javascript:")


def _code_text(pre) -> str:
    """The code as a browser shows it: a <br> or a line element ends a line."""
    parts: list[str] = []

    def add(text: str | None) -> None:
        if text:
            parts.append(text)

    def end_line() -> None:
        if parts and not parts[-1].endswith("\n"):
            parts.append("\n")

    def walk(element) -> None:
        if element.tag in _LINE_TAGS:
            end_line()
        if element.tag == "br":
            parts.append("\n")
        add(element.text)
        for child in element:
            # A comment's tag is not a str. Its text is not code, but what follows it is.
            if isinstance(child.tag, str) and child.tag not in _UNSHOWN_TAGS:
                walk(child)
            add(child.tail)
        if element.tag in _LINE_TAGS:
            end_line()

    walk(pre)
    return "".join(parts).rstrip("\n")


def _needs_flattening(pre) -> bool:
    """True when pre builds its lines out of elements and links to no other page.
    Such a link is how a crawl reaches that page, so it must not be flattened away."""
    builds_lines = next(pre.iter("br", *_LINE_TAGS), None) is not None
    return builds_lines and all(link.get("href", "#").startswith(_NOT_ANOTHER_PAGE) for link in pre.iter("a"))


def flatten_code_blocks(page_html: str) -> str:
    """page_html with each <pre> that builds its lines out of elements reduced to
    the plain text of its code. A <pre> with plain newlines, or with a link to
    another page, is left as it is."""
    try:
        document = lxml_html.document_fromstring(page_html)
        blocks = [pre for pre in document.iter("pre") if _needs_flattening(pre)]
        if not blocks:
            return page_html
        for pre in blocks:
            text = _code_text(pre)
            for child in list(pre):
                pre.remove(child)
            pre.text = text
        return lxml_html.tostring(document, encoding="unicode")
    except (ValueError, RecursionError, etree.LxmlError):  # the page is untrusted input
        logger.warning("flatten_code_blocks: could not rewrite the page, keeping it as fetched", exc_info=True)
        return page_html


class CodeKeepingScrapingStrategy(LXMLWebScrapingStrategy):
    """Crawl4AI's own scraper, given a page whose code blocks are flattened first.
    The scraper re-indents the HTML it hands to the Markdown converter, which
    puts blank lines inside a code block built out of elements."""

    def scrap(self, url: str, html: str, **kwargs) -> ScrapingResult:
        # The scraper repairs a noscript tag that was never closed. Parsing the page
        # here first would hide that damage from it, so the repair runs before.
        return super().scrap(url, flatten_code_blocks(unwrap_orphaned_noscript(html)), **kwargs)


def count_fence_lines(text: str) -> int:
    return sum(line.lstrip().startswith(CODE_FENCE) for line in text.splitlines())


def split_paragraphs(markdown: str) -> list[str]:
    """markdown split at blank lines, except that a fenced code block with blank
    lines in it stays in one piece. Joining the pieces with a blank line gives
    markdown back. Fences are paired by counting them, so a line of code that
    itself starts with a fence shifts the pairing."""
    paragraphs: list[str] = []
    pieces: list[str] = []
    fences = 0
    for piece in markdown.split("\n\n"):
        pieces.append(piece)
        fences += count_fence_lines(piece)
        if fences % 2 == 0:
            paragraphs.append("\n\n".join(pieces))
            pieces = []
    return paragraphs + pieces  # after a fence that never closes, split at every blank line
