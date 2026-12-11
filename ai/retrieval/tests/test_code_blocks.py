"""
Unit tests for code_blocks.py, and for how cleanup treats a code block too long for one
call. No network and no browser: the pages are literal HTML, run through the service's
real scraper, content filter and Markdown converter.
"""
from unittest.mock import AsyncMock, patch

import pytest
from lxml import html as lxml_html

import code_blocks
import retrieval

_URL = "https://docs.example.com/"

# The shape a syntax highlighter renders: one element per line, an empty line
# included, and the comment a front-end framework leaves between two texts.
_HIGHLIGHTED_PAGE = """<html><body><main><article>
<h2>Workflow syntax</h2>
<p>A workflow file lists the steps to run, one after another, in the order given here.</p>
<pre><code><div class="token-line"><span>steps</span><span>:</span><span></span><br></div><div class="token-line"><span>  </span><span>-</span><!-- --> name: backend<br></div><div class="token-line"><span></span><br></div><div class="token-line">    image: golang<br></div></code></pre>
</article></main></body></html>"""

_CODE = "steps:\n  - name: backend\n\n    image: golang"


def _first_pre(page_html: str):
    return lxml_html.document_fromstring(page_html).find(".//pre")


def test_the_converted_page_has_the_code_lines_and_no_others():
    config = retrieval._base_run_config_kwargs()
    cleaned = config["scraping_strategy"].scrap(_URL, _HIGHLIGHTED_PAGE).cleaned_html
    markdown = config["markdown_generator"].generate_markdown(input_html=cleaned, base_url=_URL)
    for text in (markdown.raw_markdown, markdown.fit_markdown):
        assert f"```\n{_CODE}\n```" in text


def test_a_noscript_tag_with_no_closing_tag_does_not_cost_the_page_its_content():
    # A browser can hand back nested noscript tags with one closing tag missing.
    page = ("<html><body><noscript><noscript></noscript><main><p>Text after the broken tag.</p>"
            "<pre><div>stage: build</div></pre></main></body></html>")
    cleaned = code_blocks.CodeKeepingScrapingStrategy().scrap(_URL, page).cleaned_html
    assert "Text after the broken tag." in cleaned
    assert "stage: build" in cleaned


def test_flatten_turns_br_into_line_ends():
    page = "<html><body><pre>stage: build<br>script: make<br><br>image: golang</pre></body></html>"
    pre = _first_pre(code_blocks.flatten_code_blocks(page))
    assert pre.text == "stage: build\nscript: make\n\nimage: golang"
    assert len(pre) == 0


@pytest.mark.parametrize("page", [
    "<html><body><pre><code><span>stage</span>: build\n  script: make\n</code></pre></body></html>",
    "<html><body><div><p>no code here</p></div></body></html>",
    "",
])
def test_flatten_leaves_a_page_without_line_elements_in_code_as_it_is(page):
    assert code_blocks.flatten_code_blocks(page) == page


def test_flatten_leaves_out_what_a_browser_does_not_show():
    page = ("<html><body><pre><style>.x{color:red}</style><div>a: 1</div><script>copy()</script>"
            "<div>b: 2</div><template><div>hidden: 3</div></template></pre></body></html>")
    assert _first_pre(code_blocks.flatten_code_blocks(page)).text == "a: 1\nb: 2"


def test_flatten_keeps_code_with_a_link_to_another_page_so_a_crawl_can_follow_it():
    page = '<html><body><pre><div><a href="/ref/needs">needs</a>: []</div></pre></body></html>'
    assert code_blocks.flatten_code_blocks(page) == page


def test_flatten_still_flattens_code_whose_links_lead_to_no_other_page():
    page = ('<html><body><pre><div><a href="#L1"></a>stage: build</div>'
            '<div><a href="javascript:void(0)"></a>x: 1</div></pre></body></html>')
    assert _first_pre(code_blocks.flatten_code_blocks(page)).text == "stage: build\nx: 1"


def test_split_paragraphs_keeps_a_code_block_with_blank_lines_in_one_piece():
    block = "```yaml\nstage: build\n\nscript: make\n```"
    assert code_blocks.split_paragraphs(f"Before.\n\n{block}\n\nAfter.") == ["Before.", block, "After."]


def test_split_paragraphs_splits_normally_after_a_fence_that_never_closes():
    markdown = "Before.\n\n```\nstage: build\n\nAfter."
    assert code_blocks.split_paragraphs(markdown) == ["Before.", "```\nstage: build", "After."]


@pytest.mark.asyncio
async def test_a_piece_too_long_for_one_call_that_holds_code_is_kept_without_a_call():
    markdown = "Intro to the reference.\n```yaml\n" + "key: value\n" * 20 + "```"
    no_call = AsyncMock(side_effect=AssertionError("no call expected"))
    with patch.object(retrieval, "_CLEAN_CHUNK_SIZE", 100), patch.object(retrieval.ai_layer_client, "achat", no_call):
        assert await retrieval.clean_page_content(markdown) == markdown
    no_call.assert_not_called()
