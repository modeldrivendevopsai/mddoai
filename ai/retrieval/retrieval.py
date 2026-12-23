import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import socket
from collections.abc import Sequence
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlparse

import httpx
import yaml
from crawl4ai import AsyncWebCrawler, CacheMode, CrawlerRunConfig
from crawl4ai.adaptive_crawler import AdaptiveConfig, AdaptiveCrawler, CrawlState, LinkPreviewConfig, StatisticalStrategy
from crawl4ai.content_filter_strategy import PruningContentFilter
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator
from crawl4ai.models import CrawlResult, Link
from crawl4ai.utils import normalize_url

from clients import ai_layer_client
from code_blocks import CODE_FENCE, CodeKeepingScrapingStrategy, count_fence_lines, split_paragraphs

# retrieval runs in its own container (needs a real browser via Playwright), so
# LLM calls go through ai-layer's shared /chat over HTTP, via
# clients/ai_layer_client.py's achat() — the async counterpart to that
# module's synchronous chat(), since this module's crawl is async top to
# bottom (concurrent page fetches via AsyncWebCrawler) and a synchronous
# call would block the whole event loop for every ranking/cleanup call, not
# just this one.

logger = logging.getLogger(__name__)


# --- Configuration -----------------------------------------------------------
# Every tuning value lives in config.yaml, checked in next to this module, and
# nowhere else: an environment does not override it. These are operational
# tuning knobs, not per-request params, unlike hint/max_depth/exclude_urls (see
# fetch_documentation) a caller has no principled basis to pick a different
# value per call.

with open(Path(__file__).with_name("config.yaml"), encoding="utf-8") as _f:
    _config = yaml.safe_load(_f)

_MAX_LINKS = int(_config["MAX_LINKS"])
_LINK_PREVIEW_CONCURRENCY = int(_config["LINK_PREVIEW_CONCURRENCY"])
_SHORTLIST_SIZE = int(_config["SHORTLIST_SIZE"])

_WAIT_FOR_MIN_CHARS = int(_config["WAIT_FOR_MIN_CHARS"])
_DELAY_BEFORE_RETURN_HTML = float(_config["DELAY_BEFORE_RETURN_HTML"])

_CONTENT_FILTER_THRESHOLD = float(_config["CONTENT_FILTER_THRESHOLD"])
_MIN_WORD_THRESHOLD = int(_config["MIN_WORD_THRESHOLD"])

_MIN_USABLE_CONTENT_CHARS = int(_config["MIN_USABLE_CONTENT_CHARS"])

_CLEAN_CHUNK_SIZE = int(_config["CLEAN_CHUNK_SIZE"])
_CLEAN_CONCURRENCY = int(_config["CLEAN_CONCURRENCY"])
_CLEAN_CACHE_MAX_SIZE = int(_config["CLEAN_CACHE_MAX_SIZE"])
_CLEAN_MAX_GROWTH_RATIO = float(_config["CLEAN_MAX_GROWTH_RATIO"])
_CLEAN_MIN_OUTPUT_CHARS = int(_config["CLEAN_MIN_OUTPUT_CHARS"])
_CLEAN_MIN_INPUT_CHARS_FOR_GUARD = int(_config["CLEAN_MIN_INPUT_CHARS_FOR_GUARD"])

_DEDUPE_MIN_PARAGRAPH_CHARS = int(_config["DEDUPE_MIN_PARAGRAPH_CHARS"])

_AI_LAYER_TIMEOUT = float(_config["AI_LAYER_TIMEOUT"])

_CONFIDENCE_THRESHOLD = float(_config["CONFIDENCE_THRESHOLD"])
_SATURATION_THRESHOLD = float(_config["SATURATION_THRESHOLD"])

# AdaptiveCrawler's own per-round tuning: how many links it fetches per round,
# the score below which it stops entirely, and the weights StatisticalStrategy
# scores candidates with. Previously left at the library's defaults while
# confidence/saturation were externalized; these are just as behaviorally
# significant, so they get the same treatment.
_TOP_K_LINKS = int(_config["TOP_K_LINKS"])
_MIN_GAIN_THRESHOLD = float(_config["MIN_GAIN_THRESHOLD"])
_RELEVANCE_WEIGHT = float(_config["RELEVANCE_WEIGHT"])
_NOVELTY_WEIGHT = float(_config["NOVELTY_WEIGHT"])
_AUTHORITY_WEIGHT = float(_config["AUTHORITY_WEIGHT"])
_LINK_PREVIEW_TIMEOUT = float(_config["LINK_PREVIEW_TIMEOUT"])

DEFAULT_MAX_PAGES = int(_config["DEFAULT_MAX_PAGES"])
MAX_PAGES_LIMIT = int(_config["MAX_PAGES_LIMIT"])
DEFAULT_MAX_DEPTH = int(_config["DEFAULT_MAX_DEPTH"])
MAX_DEPTH_LIMIT = int(_config["MAX_DEPTH_LIMIT"])

# Uploaded PDFs (main.py's /convert/pdf). The same content floor as a fetched page
# decides whether a PDF had any text to read.
MAX_PDF_BYTES = int(_config["MAX_PDF_BYTES"])
MAX_PDF_PAGES = int(_config["MAX_PDF_PAGES"])
MIN_USABLE_CONTENT_CHARS = _MIN_USABLE_CONTENT_CHARS



def _require_positive(name: str, value: int | float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")


def _require_unit_interval(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1, got {value}")


# Catches misconfiguration at startup with a clear message instead of a silent
# runtime deadlock (CLEAN_CONCURRENCY=0 -> asyncio.Semaphore(0) never acquires)
# or an opaque AssertionError from deep inside crawl4ai's own config validation.
_require_positive("MAX_LINKS", _MAX_LINKS)
_require_positive("LINK_PREVIEW_CONCURRENCY", _LINK_PREVIEW_CONCURRENCY)
_require_positive("SHORTLIST_SIZE", _SHORTLIST_SIZE)
_require_positive("CLEAN_CHUNK_SIZE", _CLEAN_CHUNK_SIZE)
_require_positive("CLEAN_CONCURRENCY", _CLEAN_CONCURRENCY)
_require_positive("CLEAN_CACHE_MAX_SIZE", _CLEAN_CACHE_MAX_SIZE)
_require_positive("TOP_K_LINKS", _TOP_K_LINKS)
_require_positive("MAX_PDF_BYTES", MAX_PDF_BYTES)
_require_positive("MAX_PDF_PAGES", MAX_PDF_PAGES)
_require_unit_interval("CONTENT_FILTER_THRESHOLD", _CONTENT_FILTER_THRESHOLD)
_require_unit_interval("CONFIDENCE_THRESHOLD", _CONFIDENCE_THRESHOLD)
_require_unit_interval("SATURATION_THRESHOLD", _SATURATION_THRESHOLD)
_require_unit_interval("MIN_GAIN_THRESHOLD", _MIN_GAIN_THRESHOLD)

_WAIT_FOR = f"js:() => document.body && document.body.innerText.length > {_WAIT_FOR_MIN_CHARS}"

# Crawl4AI marks PruningContentFilter as deprecated. Its replacement takes no
# preserve_tags, which keeps code and tables from being filtered out.
_CONTENT_FILTER_KWARGS = dict(
    threshold=_CONTENT_FILTER_THRESHOLD,
    threshold_type="fixed",
    min_word_threshold=_MIN_WORD_THRESHOLD,
    preserve_tags=["pre", "code", "table"],
)

# html2text options for DefaultMarkdownGenerator, the actual HTML -> Markdown
# converter (see config.yaml's Markdown generation section for what each one
# does and why MARKDOWN_SINGLE_LINE_BREAK specifically needs care).
_MARKDOWN_OPTIONS = dict(
    body_width=int(_config["MARKDOWN_BODY_WIDTH"]),
    ignore_emphasis=bool(_config["MARKDOWN_IGNORE_EMPHASIS"]),
    ignore_links=bool(_config["MARKDOWN_IGNORE_LINKS"]),
    ignore_images=bool(_config["MARKDOWN_IGNORE_IMAGES"]),
    protect_links=bool(_config["MARKDOWN_PROTECT_LINKS"]),
    single_line_break=bool(_config["MARKDOWN_SINGLE_LINE_BREAK"]),
    mark_code=bool(_config["MARKDOWN_MARK_CODE"]),
    escape_snob=bool(_config["MARKDOWN_ESCAPE_SNOB"]),
)

# What AdaptiveCrawler's statistical strategy scores link/page relevance against:
# terms to overweight, not a chat prompt. Defined in config.yaml.
_QUERY = _config["QUERY"]


def _base_run_config_kwargs() -> dict:
    """Shared CrawlerRunConfig kwargs for every real page fetch (multi-hop and
    single-page), so the content filter/wait/robots policy can't drift between
    the two call sites."""
    return dict(
        scraping_strategy=CodeKeepingScrapingStrategy(),
        markdown_generator=DefaultMarkdownGenerator(
            content_filter=PruningContentFilter(**_CONTENT_FILTER_KWARGS),
            options=_MARKDOWN_OPTIONS,
        ),
        wait_for=_WAIT_FOR,
        delay_before_return_html=_DELAY_BEFORE_RETURN_HTML,
        # No page cache. Crawl4AI returns a cached page without applying the content
        # filter, and without the link previews a crawl needs to find more pages.
        cache_mode=CacheMode.BYPASS,
        check_robots_txt=True,
    )


# --- Types ---------------------------------------------------------------


class PendingLink(TypedDict):
    href: str
    text: str
    title: str


class Page(TypedDict):
    url: str
    success: bool
    status_code: int | None
    markdown: str
    links: list[str]


class FetchMeta(TypedDict):
    confidence: float
    pages_crawled: int
    depth_reached: int | None
    pending_links: list[PendingLink]


class FetchResult(TypedDict):
    seed_url: str
    pages: list[Page]
    meta: FetchMeta


def _validate_fetchable_url(url: str) -> None:
    """Raises ValueError unless url is a public http(s) address, blocking SSRF
    against internal services, localhost, and cloud metadata endpoints.

    This only checks. A page fetch resolves the hostname again afterward via a
    real browser, so a short-TTL DNS record (rebinding) or a redirect could
    still reach a target this check would have rejected. A caller that takes a
    URL from a person and downloads it itself must connect to the address
    resolve_public_address returns instead, so what it checked is what it
    reaches."""
    resolve_public_address(url)


def resolve_public_address(url: str) -> str:
    """The IP address to connect to for `url`. Raises ValueError unless `url` is
    http(s) and every address its host resolves to is public. Blocking: an async
    caller runs it in a thread."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"refusing to fetch non-http(s) URL: {url!r}")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError(f"refusing to fetch URL with no hostname: {url!r}")
    try:
        addrinfo = socket.getaddrinfo(hostname, None)
    except socket.gaierror as e:
        raise ValueError(f"could not resolve hostname {hostname!r}: {e}") from e
    addresses = [_unwrapped(ipaddress.ip_address(sockaddr[0])) for _, _, _, _, sockaddr in addrinfo]
    for ip in addresses:
        if not ip.is_global or ip.is_multicast:
            raise ValueError(f"refusing to fetch {url!r}: {hostname} resolves to non-public address {ip}")
    if not addresses:
        raise ValueError(f"could not resolve hostname {hostname!r}")
    # IPv4 first: a container network often has no route for IPv6.
    return str(next((ip for ip in addresses if ip.version == 4), addresses[0]))


def _unwrapped(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """The IPv4 address inside an IPv4-mapped IPv6 one (::ffff:127.0.0.1), so it
    is judged as the IPv4 address it reaches."""
    return ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip


_SCOPE_PREFIX_MAX_SEGMENTS = 3


def _scope_prefixes(seed_url: str) -> list[str]:
    """Progressively broader domain+path prefixes for seed_url, narrowest first,
    so a caller can find the narrowest prefix that actually has candidate links."""
    parsed = urlparse(seed_url)
    segments = [s for s in parsed.path.split("/") if s]
    if segments and "." in segments[-1]:
        segments = segments[:-1]
    base = f"{parsed.scheme}://{parsed.netloc}"
    prefixes = [f"{base}/" + "/".join(segments[:n]) for n in range(min(_SCOPE_PREFIX_MAX_SEGMENTS, len(segments)), 0, -1)]
    prefixes.append(base)
    seen: set[str] = set()
    result = []
    for p in prefixes:
        if p not in seen:
            seen.add(p)
            result.append(p)
    return result


# System prompt for _llm_rank_links. Defined in config.yaml, its final two
# sentences are load-bearing for _llm_rank_links's response parsing, see the
# comment above LINK_RANKING_PROMPT in that file before editing it.
_LINK_RANKING_PROMPT = _config["LINK_RANKING_PROMPT"]


async def _llm_rank_links(links: list[Link], hint: str | None = None, model: str | None = None) -> list[str]:
    """Asks ai-layer's /chat which candidate links look like real syntax/schema
    pages. hint, if given, is folded into the prompt to steer judgment. model,
    if given, picks which ai-layer provider handles the call (see AVAILABLE in
    ai-layer's router/config.py); omitted lets ai-layer's own default chain run."""
    if not links:
        return []
    candidates_text = "\n".join(f"{link.href} | text: {link.text!r} | title: {link.title!r}" for link in links)
    user_content = f"Candidate links:\n{candidates_text}"
    if hint:
        user_content = f"Extra guidance from the caller, weigh this heavily: {hint}\n\n{user_content}"
    messages = [
        {"role": "system", "content": _LINK_RANKING_PROMPT},
        {"role": "user", "content": user_content},
    ]
    try:
        async with httpx.AsyncClient(timeout=_AI_LAYER_TIMEOUT) as client:
            content = (await ai_layer_client.achat(client, messages, model=model))["content"]
    except Exception:
        logger.warning("_llm_rank_links: ranking call failed, falling back to statistical order", exc_info=True)
        return [link.href for link in links]
    match = re.search(r"\[.*\]", content, re.DOTALL)
    if not match:
        logger.warning("_llm_rank_links: no JSON array in LLM response: %r", content[:300])
        return [link.href for link in links]
    try:
        selected = json.loads(match.group(0))
    except json.JSONDecodeError:
        logger.warning("_llm_rank_links: unparseable JSON from LLM: %r", match.group(0)[:300])
        return [link.href for link in links]
    candidate_hrefs = {link.href for link in links}
    accepted = [href for href in selected if href in candidate_hrefs]
    if len(accepted) < len(selected):
        logger.warning(
            "_llm_rank_links: LLM returned %d href(s) not in the candidate list, dropped",
            len(selected) - len(accepted),
        )
    return accepted


class _LLMRankedStrategy(StatisticalStrategy):
    """Statistical term-frequency scoring narrows candidates to a shortlist,
    then ai-layer's /chat judges which of those actually look like real
    syntax/schema pages. Candidates the LLM doesn't mention are kept, not
    dropped, appended at the tail in their original statistical order."""

    def __init__(self, hint: str | None = None, model: str | None = None):
        super().__init__()
        self._hint = hint
        self._model = model

    async def rank_links(self, state: CrawlState, config: AdaptiveConfig) -> list[tuple[Link, float]]:
        statistically_ranked = await super().rank_links(state, config)
        shortlist = statistically_ranked[:_SHORTLIST_SIZE]
        if not shortlist:
            return shortlist
        by_href = {link.href: (link, score) for link, score in shortlist}
        max_score = max(score for _, score in shortlist)
        selected_hrefs = await _llm_rank_links([link for link, _ in shortlist], hint=self._hint, model=self._model)
        # LLM-selected links get the shortlist's own max statistical score, not
        # their original one: digest()'s min_gain_threshold stopping check reads
        # the top-ranked link's score, so a page the LLM promoted despite weak
        # term overlap must not look low-value to that gate, or the crawl can
        # stop early exactly when the LLM override matters most.
        ranked = [(by_href[href][0], max_score) for href in selected_hrefs if href in by_href]
        leftover = [pair for href, pair in by_href.items() if href not in selected_hrefs]
        return ranked + leftover


class _ConfiguredAdaptiveCrawler(AdaptiveCrawler):
    """AdaptiveCrawler with a custom CrawlerRunConfig injected into its internal
    fetch (content filtering, wait_for, cache mode, there is no public
    constructor param for this), plus scope and exclude_urls filtering on the
    candidate links it discovers."""

    def __init__(
        self,
        *args,
        scope_prefixes: Sequence[str] = (),
        exclude_urls: frozenset[str] = frozenset(),
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self._scope_prefix_candidates = list(scope_prefixes)
        self._scope_prefix: str | None = None
        self._exclude_urls = exclude_urls

    async def _crawl_with_preview(self, url: str, query: str):
        config = CrawlerRunConfig(
            link_preview_config=LinkPreviewConfig(
                include_internal=True,
                include_external=False,
                query=query,
                concurrency=_LINK_PREVIEW_CONCURRENCY,
                timeout=self.config.link_preview_timeout,
                max_links=_MAX_LINKS,
                verbose=False,
            ),
            score_links=True,
            **_base_run_config_kwargs(),
        )
        try:
            _validate_fetchable_url(url)
            result = await self.crawler.arun(url=url, config=config)
            if hasattr(result, "_results") and result._results:
                result = result._results[0]
            if hasattr(result, "links") and result.links:
                internal = [link for link in result.links["internal"] if link.get("head_data")]
                if self._scope_prefix is None:
                    # a page's own self-link (breadcrumb, canonical tag) doesn't
                    # count as real coverage when picking a scope prefix
                    others = [link for link in internal if link.get("href") != url]
                    for candidate in self._scope_prefix_candidates or [""]:
                        if any(link.get("href", "").startswith(candidate) for link in others):
                            self._scope_prefix = candidate
                            break
                    else:
                        self._scope_prefix = self._scope_prefix_candidates[-1] if self._scope_prefix_candidates else ""
                    logger.info("adaptive crawl: resolved scope_prefix=%r for seed %s", self._scope_prefix, url)
                # applied after scope resolution, so an excluded URL can't make a
                # prefix look empty and wrongly widen the whole crawl's scope
                result.links["internal"] = [
                    link for link in internal
                    if link.get("href", "").startswith(self._scope_prefix) and link.get("href") not in self._exclude_urls
                ]
            return result
        except Exception:
            logger.warning("adaptive crawl: fetch failed for %s", url, exc_info=True)
            return None


def _result_to_page(result: CrawlResult) -> Page:
    """Shapes a Crawl4AI CrawlResult into this service's page dict, marking a
    page unsuccessful if its usable content falls under the quality floor."""
    markdown = result.markdown
    text = (markdown.fit_markdown or markdown.raw_markdown) if markdown else ""
    links = result.links or {}
    success = result.success and len(text.strip()) >= _MIN_USABLE_CONTENT_CHARS
    if result.success and not success:
        logger.warning(
            "_result_to_page: %s reported success with only %d char(s) of content, marking unsuccessful",
            result.url, len(text.strip()),
        )
    return {
        "url": result.url,
        "success": success,
        "status_code": result.status_code,
        "markdown": text,
        "links": [link["href"] for link in links.get("internal", []) if link.get("href")],
    }


# System prompt for _clean_chunk. Defined in config.yaml, its byte-for-byte
# fidelity requirement is load-bearing, see the comment above
# CLEAN_CONTENT_PROMPT in that file before editing it.
_CLEAN_CONTENT_PROMPT = _config["CLEAN_CONTENT_PROMPT"]

# Keyed by a hash of the input markdown, not the URL: the same content is the
# same cleanup result regardless of which page it came from.
_clean_cache: dict[str, str] = {}

# A whole page that is one code block, which is how the converter returns a raw file.
_WHOLE_PAGE_CODE_BLOCK = re.compile(r"\A```[^\n]*\n(.*)\n```\Z", re.DOTALL)


def _is_json_document(markdown: str) -> bool:
    """True when the page as a whole is one JSON object or array, such as a
    published schema. Such a page has no site chrome to remove."""
    text = markdown.strip()
    code_block = _WHOLE_PAGE_CODE_BLOCK.match(text)
    try:
        document = json.loads(code_block.group(1) if code_block else text)
    except (ValueError, RecursionError):  # RecursionError: untrusted input nested too deeply to parse
        return False
    return isinstance(document, (dict, list))


_MARKDOWN_OPENERS = (f"{CODE_FENCE}markdown", f"{CODE_FENCE}md")


def _unwrap_reply(reply: str, chunk: str) -> str:
    """Removes a code fence the model put around its whole reply. Such a wrapper
    adds fence lines the chunk did not have, or opens as a markdown block the
    chunk did not have. A reply that only starts and ends with the page's own
    code blocks does neither, and keeps them."""
    lines = reply.split("\n")
    if not (lines[0].startswith(CODE_FENCE) and lines[-1].strip() == CODE_FENCE):
        return reply
    # The second sign holds when the model also dropped a code block of the chunk.
    new_markdown_block = lines[0].strip() in _MARKDOWN_OPENERS and lines[0] not in chunk.split("\n")
    wrapped = new_markdown_block or count_fence_lines(reply) > count_fence_lines(chunk)
    return "\n".join(lines[1:-1]) if wrapped else reply


async def _clean_chunk(client: httpx.AsyncClient, chunk: str, model: str | None = None) -> str:
    # Only a piece that could not be split is this long, here one that holds code.
    # A reply that long can come back cut short, so the piece is kept as it is.
    if len(chunk) > _CLEAN_CHUNK_SIZE and count_fence_lines(chunk):
        return chunk
    messages = [
        {"role": "system", "content": _CLEAN_CONTENT_PROMPT},
        {"role": "user", "content": chunk},
    ]
    try:
        cleaned = (await ai_layer_client.achat(client, messages, model=model))["content"].strip()
    except Exception:
        logger.warning("clean_page_content: chunk cleanup call failed, keeping chunk as-is", exc_info=True)
        return chunk
    cleaned = _unwrap_reply(cleaned, chunk)
    if len(cleaned) < _CLEAN_MIN_OUTPUT_CHARS and len(chunk) > _CLEAN_MIN_INPUT_CHARS_FOR_GUARD:
        logger.warning("clean_page_content: chunk cleanup returned near-empty result, keeping chunk as-is")
        return chunk
    if len(cleaned) > len(chunk) * _CLEAN_MAX_GROWTH_RATIO:
        logger.warning(
            "clean_page_content: chunk cleanup returned %d chars for a %d char input, "
            "longer than cleanup should ever produce, keeping chunk as-is",
            len(cleaned), len(chunk),
        )
        return chunk
    return cleaned


async def clean_page_content(markdown: str, force_refresh: bool = False, model: str | None = None) -> str:
    """LLM cleanup pass over already-filtered markdown, chunked and cached by
    content hash. force_refresh bypasses the cache for a truly fresh result.
    model, if given, picks which ai-layer provider handles the cleanup calls;
    the cache key doesn't include it, so switching models on a retry reuses a
    cached cleanup from a different model rather than recalling the LLM — the
    cleanup instruction (byte-for-byte fidelity) is deliberately model-agnostic.
    A JSON document is returned as fetched, with no LLM call: a model asked to
    repeat it can return it cut short or changed."""
    if not markdown.strip():
        return markdown
    if _is_json_document(markdown):
        logger.info("clean_page_content: JSON document (%d chars), kept as fetched", len(markdown))
        return markdown
    cache_key = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    if not force_refresh and cache_key in _clean_cache:
        logger.info("clean_page_content: cache hit (%d chars), skipping LLM cleanup call(s)", len(markdown))
        return _clean_cache[cache_key]
    chunks: list[str] = []
    current = ""
    for para in split_paragraphs(markdown):
        if current and len(current) + len(para) + 2 > _CLEAN_CHUNK_SIZE:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        chunks.append(current)

    semaphore = asyncio.Semaphore(_CLEAN_CONCURRENCY)

    async def _bounded_clean(client: httpx.AsyncClient, chunk: str) -> str:
        async with semaphore:
            return await _clean_chunk(client, chunk, model=model)

    async with httpx.AsyncClient(timeout=_AI_LAYER_TIMEOUT) as client:
        cleaned_chunks = await asyncio.gather(*[_bounded_clean(client, chunk) for chunk in chunks])
    result = "\n\n".join(cleaned_chunks)
    logger.info(
        "clean_page_content: cleaned %d chunk(s) (concurrency=%d), %d -> %d chars",
        len(chunks), _CLEAN_CONCURRENCY, len(markdown), len(result),
    )
    if len(_clean_cache) >= _CLEAN_CACHE_MAX_SIZE:
        _clean_cache.pop(next(iter(_clean_cache)))  # dicts preserve insertion order: evicts oldest
    _clean_cache[cache_key] = result
    return result


def dedupe_pages(pages: list[Page]) -> list[Page]:
    """Drops paragraphs (over DEDUPE_MIN_PARAGRAPH_CHARS) that already appeared
    on an earlier page, keeping the first occurrence. Short paragraphs are left
    alone since repeats there (headings, single lines) are usually legitimate.
    A paragraph that holds code is always kept, repeated or not."""
    seen: set[str] = set()
    deduped = []
    dropped = 0
    for page in pages:
        kept_paragraphs = []
        for para in split_paragraphs(page["markdown"]):
            key = para.strip()
            if len(key) > _DEDUPE_MIN_PARAGRAPH_CHARS and not count_fence_lines(para):
                if key in seen:
                    dropped += 1
                    continue
                seen.add(key)
            kept_paragraphs.append(para)
        deduped.append({**page, "markdown": "\n\n".join(kept_paragraphs)})
    if dropped:
        logger.info("dedupe_pages: dropped %d duplicate paragraph(s) across %d page(s)", dropped, len(pages))
    return deduped


async def fetch_documentation(
    seed_url: str,
    max_pages: int = DEFAULT_MAX_PAGES,
    force_refresh: bool = False,
    hint: str | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    exclude_urls: list[str] | None = None,
    model: str | None = None,
) -> FetchResult:
    """Crawls seed_url via AdaptiveCrawler for CI/CD pipeline syntax reference
    content, following links across pages (not just the seed). Stops on
    max_pages, max_depth, no in-scope candidates left, or AdaptiveCrawler's own
    confidence/saturation/min_gain_threshold gates. hint steers link ranking
    toward something specific; exclude_urls rules out known-bad pages; both are
    retry levers for a caller (human or orchestrator) that inspected a prior
    response and knows what to correct. model picks which ai-layer provider
    handles both the link-ranking and content-cleanup LLM calls (see AVAILABLE
    in ai-layer's router/config.py); omitted lets ai-layer's own default
    provider chain run, same as every other endpoint that talks to it.
    Returns pages plus a meta block (confidence, pending_links, ...): non-empty pending_links means real
    candidates are still available, but not necessarily because a budget ran
    out, min_gain_threshold can also stop the crawl with candidates left,
    where raising max_pages does nothing and hint/exclude_urls are the actual
    levers; compare pages_crawled/depth_reached against max_pages/max_depth to
    tell which case it is. Empty pending_links means it ran out of in-scope
    candidates entirely."""
    _validate_fetchable_url(seed_url)  # unguarded: an SSRF rejection here is a real error, not a
    # graceful failure. Without this, a rejected seed_url would only surface once digest() calls
    # _crawl_with_preview() for it internally, where the same check is caught by that method's
    # broad except (correct there, for hop-level candidate links, wrong for the one caller-supplied
    # URL) and silently turned into "zero pages crawled" instead of a real error.
    effective_query = f"{_QUERY} {hint}" if hint else _QUERY
    async with AsyncWebCrawler() as crawler:
        adaptive = _ConfiguredAdaptiveCrawler(
            crawler=crawler,
            config=AdaptiveConfig(
                strategy="statistical",
                max_pages=max_pages,
                max_depth=max_depth,
                confidence_threshold=_CONFIDENCE_THRESHOLD,
                saturation_threshold=_SATURATION_THRESHOLD,
                top_k_links=_TOP_K_LINKS,
                min_gain_threshold=_MIN_GAIN_THRESHOLD,
                relevance_weight=_RELEVANCE_WEIGHT,
                novelty_weight=_NOVELTY_WEIGHT,
                authority_weight=_AUTHORITY_WEIGHT,
                link_preview_timeout=_LINK_PREVIEW_TIMEOUT,
            ),
            strategy=_LLMRankedStrategy(hint=hint, model=model),
            scope_prefixes=_scope_prefixes(seed_url),
            exclude_urls=frozenset(exclude_urls or ()),
        )
        logger.info(
            "fetch_documentation: starting adaptive crawl seed=%s max_pages=%d max_depth=%d "
            "force_refresh=%s hint=%r exclude_urls=%s model=%r scope_prefix_candidates=%s",
            seed_url, max_pages, max_depth, force_refresh, hint,
            sorted(adaptive._exclude_urls), model, adaptive._scope_prefix_candidates,
        )
        state = await adaptive.digest(seed_url, query=effective_query)

    pages = [_result_to_page(r) for r in state.knowledge_base if r is not None]
    # Confirmed live against a real crawl: crawl4ai's own state.pending_links can
    # still list a URL after it's been crawled into knowledge_base, its internal
    # bookkeeping only prevents re-adding an already-crawled URL, it doesn't prune
    # pending_links once a queued link actually gets fetched. Without this filter,
    # meta.pending_links would tell a caller pages are still unexplored when full
    # data for them already exists in the pages list returned in this same response.
    #
    # Every discovered link href is normalized by crawl4ai (host lowercased,
    # tracking params dropped, query sorted) before it ever reaches pending_links,
    # but a page's own result.url is not, it's whatever string was passed to
    # arun(). For every non-seed page that's the same already-normalized href, so
    # it's a no-op; for the seed page specifically it's the caller's raw seed_url,
    # so without normalizing here too, a self-link back to a seed URL given in a
    # non-canonical form (tracking params, unsorted query, mixed-case host) could
    # still slip past this filter.
    crawled_urls = {normalize_url(p["url"], p["url"]) for p in pages}
    seen_hrefs: set[str] = set()
    pending_links: list[PendingLink] = []
    for link in state.pending_links:
        if link.href in seen_hrefs or link.href in crawled_urls:
            continue
        seen_hrefs.add(link.href)
        pending_links.append({"href": link.href, "text": link.text, "title": link.title})
    meta: FetchMeta = {
        "confidence": state.metrics.get("confidence", 0.0),
        # len(pages), not state.metrics["pages_crawled"] (== len(state.crawled_urls)
        # internally): crawl4ai's own crawled_urls bookkeeping can undercount on a
        # partial-batch fetch failure (a zip() of results against requested links
        # misaligns if a middle one fails), pages is what this response actually
        # returns, always the correct count for it.
        "pages_crawled": len(pages),
        "depth_reached": state.metrics.get("depth_reached"),
        "pending_links": pending_links,
    }
    logger.info(
        "fetch_documentation: adaptive crawl done pages=%d meta_confidence=%.2f meta_pending_links=%d urls=%s",
        len(pages), meta["confidence"], len(pending_links), [p["url"] for p in pages],
    )

    pages = dedupe_pages(pages)
    for page in pages:
        if page["success"]:
            page["markdown"] = await clean_page_content(page["markdown"], force_refresh=force_refresh, model=model)
    pages = dedupe_pages(pages)

    for page in pages:
        if page["success"] and len(page["markdown"].strip()) < _MIN_USABLE_CONTENT_CHARS:
            logger.info(
                "fetch_documentation: %s left with only %d char(s) after dedup (likely a near-total "
                "duplicate of an already-captured page), marking unsuccessful",
                page["url"], len(page["markdown"].strip()),
            )
            page["success"] = False

    return {"seed_url": seed_url, "pages": pages, "meta": meta}


async def fetch_single_page(url: str, force_refresh: bool = False, model: str | None = None) -> Page:
    """Fetches and cleans exactly one URL, no crawling or ranking, same content
    pipeline as every page inside fetch_documentation. For a caller that already
    knows the one specific URL missing from a prior result. model picks which
    ai-layer provider handles the cleanup call, same as fetch_documentation."""
    _validate_fetchable_url(url)  # unguarded: an SSRF rejection here is a real error, not a graceful failure
    config = CrawlerRunConfig(**_base_run_config_kwargs())
    logger.info("fetch_single_page: fetching url=%s force_refresh=%s", url, force_refresh)
    try:
        async with AsyncWebCrawler() as crawler:
            result = await crawler.arun(url=url, config=config)
    except Exception:
        logger.warning("fetch_single_page: fetch failed for %s", url, exc_info=True)
        return {"url": url, "success": False, "status_code": None, "markdown": "", "links": []}
    page = _result_to_page(result)
    if page["success"]:
        page["markdown"] = await clean_page_content(page["markdown"], force_refresh=force_refresh, model=model)
    logger.info("fetch_single_page: done url=%s success=%s len=%d", url, page["success"], len(page["markdown"]))
    return page
