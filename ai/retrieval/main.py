import asyncio
import logging

from fastapi import FastAPI, HTTPException, UploadFile
from pydantic import BaseModel, Field, HttpUrl

from clients.required_env import required_env
from pdf_reader import PdfDocument, convert_pdf
from retrieval import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_MAX_PAGES,
    MAX_DEPTH_LIMIT,
    MAX_PAGES_LIMIT,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    MIN_USABLE_CONTENT_CHARS,
    FetchResult,
    Page,
    fetch_documentation,
    fetch_single_page,
)
from schemas import PlatformSchema, SchemaCandidate, SchemaDownloadError, fetch_schema, find_schemas

# retrieval.py only calls logger.info/.warning; basicConfig here is what
# actually makes those calls visible. LOG_LEVEL is operator-tunable.
logging.basicConfig(
    level=required_env("LOG_LEVEL").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(title="MDDOAI Retrieval")

# The longest hint a request may carry (engineering guess: far longer than a sentence
# typed into the start form).
MAX_HINT_LENGTH = 500
# The longest platform name a schema lookup takes. The generation stage looks up
# a run's platform description, which can be a sentence or two typed into the chat
# (engineering guess: far longer than that).
MAX_PLATFORM_NAME_LENGTH = 1000
# The longest documentation URL a schema lookup passes on to the model
# (engineering guess: far longer than any real documentation link).
MAX_DOCUMENTATION_URL_LENGTH = 2000


class FetchRequest(BaseModel):
    url: HttpUrl
    max_pages: int = Field(default=DEFAULT_MAX_PAGES, ge=1, le=MAX_PAGES_LIMIT)
    max_depth: int = Field(default=DEFAULT_MAX_DEPTH, ge=1, le=MAX_DEPTH_LIMIT)
    # Pages are always fetched anew. This also redoes the content cleanup instead
    # of reusing its cached result.
    force_refresh: bool = False
    # Retry lever: free text folded into both the statistical pass and the LLM
    # ranking call, for a caller that noticed a gap and wants the next attempt
    # steered toward it.
    hint: str | None = Field(default=None, max_length=MAX_HINT_LENGTH)
    # The other retry lever: rule out a specific URL already known to be wrong.
    exclude_urls: list[str] | None = None
    # Picks which ai-layer provider handles the ranking/cleanup LLM calls (see
    # AVAILABLE in ai-layer's router/config.py). Omitted lets ai-layer's own
    # default provider chain run.
    model: str | None = None


class FetchPageRequest(BaseModel):
    url: HttpUrl
    force_refresh: bool = False
    model: str | None = None


class SchemaFindRequest(BaseModel):
    platform_name: str = Field(..., min_length=1, max_length=MAX_PLATFORM_NAME_LENGTH)
    # Helps the model tell the platform's pipeline file from its other files. Only
    # shown to the model, never fetched, so any text is accepted.
    documentation_url: str | None = Field(None, max_length=MAX_DOCUMENTATION_URL_LENGTH)


class SchemaFindResult(BaseModel):
    candidates: list[SchemaCandidate]


class SchemaFetchRequest(BaseModel):
    url: HttpUrl


def _fail_with_500(context: str, url, e: Exception) -> HTTPException:
    """Logs the real exception server-side (exc_info captures the full traceback)
    but never echoes internal exception text back to the HTTP caller."""
    logger.error("%s failed url=%s: %s", context, url, e, exc_info=True)
    return HTTPException(status_code=500, detail=f"{context} failed, see server logs for details")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/fetch", response_model=FetchResult)
async def fetch_endpoint(request: FetchRequest) -> FetchResult:
    logger.info(
        "POST /fetch url=%s max_pages=%d max_depth=%d force_refresh=%s hint=%r exclude_urls=%s model=%r",
        request.url, request.max_pages, request.max_depth, request.force_refresh, request.hint,
        request.exclude_urls, request.model,
    )
    try:
        result = await fetch_documentation(
            str(request.url),
            max_pages=request.max_pages,
            force_refresh=request.force_refresh,
            hint=request.hint,
            max_depth=request.max_depth,
            exclude_urls=request.exclude_urls,
            model=request.model,
        )
    except ValueError as e:
        # A rejected URL (SSRF guard, bad scheme, unresolvable host) is a real,
        # actionable answer for the caller, not an internal failure to hide.
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        raise _fail_with_500("POST /fetch", request.url, e)
    logger.info(
        "POST /fetch done url=%s pages=%d confidence=%.2f pending_links=%d",
        request.url, len(result["pages"]), result["meta"]["confidence"], len(result["meta"]["pending_links"]),
    )
    return result


@app.post("/fetch/page", response_model=Page)
async def fetch_page_endpoint(request: FetchPageRequest) -> Page:
    """Fetches and cleans exactly one URL, no crawling. The targeted half of the
    retry story: a caller who already knows a specific page is missing can pull
    it in directly rather than re-running a full crawl."""
    logger.info("POST /fetch/page url=%s force_refresh=%s model=%r", request.url, request.force_refresh, request.model)
    try:
        page = await fetch_single_page(str(request.url), force_refresh=request.force_refresh, model=request.model)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        raise _fail_with_500("POST /fetch/page", request.url, e)
    logger.info("POST /fetch/page done url=%s success=%s", request.url, page["success"])
    return page


@app.post("/convert/pdf", response_model=PdfDocument)
async def convert_pdf_endpoint(file: UploadFile) -> PdfDocument:
    """Reads an uploaded PDF as markdown, with its headings, code blocks and
    tables rebuilt: documentation that is a file rather than a website. No crawl
    and no LLM call. 413 over MAX_PDF_BYTES; 422 for a file that is not a PDF or
    has no text to read."""
    # One byte past the limit is enough to know the file is too large, without
    # reading the rest of it.
    content = await file.read(MAX_PDF_BYTES + 1)
    logger.info("POST /convert/pdf filename=%r bytes=%d", file.filename, len(content))
    if len(content) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail=f"The PDF is over the {MAX_PDF_BYTES // (1024 * 1024)} MB limit.")
    try:
        # The reader is synchronous and CPU-bound: off the event loop, so a long
        # PDF does not hold up a crawl running at the same time.
        document = await asyncio.to_thread(convert_pdf, content, MAX_PDF_PAGES, MIN_USABLE_CONTENT_CHARS)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"{file.filename or 'The file'}: {e}")
    logger.info(
        "POST /convert/pdf done filename=%r pages=%d/%d chars=%d",
        file.filename, document["page_count"], document["total_pages"], len(document["markdown"]),
    )
    return document


@app.post("/schemas/find", response_model=SchemaFindResult)
async def find_schemas_endpoint(request: SchemaFindRequest) -> SchemaFindResult:
    """The JSON Schemas SchemaStore's catalog lists for a platform, best first:
    the platform's own before SchemaStore's copy. 502 when the catalog cannot be
    read, which is no fault of the caller's."""
    logger.info("POST /schemas/find platform_name=%r documentation_url=%s", request.platform_name, request.documentation_url)
    documentation_url = request.documentation_url or None
    try:
        candidates = await find_schemas(request.platform_name, documentation_url)
    except (ValueError, SchemaDownloadError) as e:
        logger.error("POST /schemas/find failed: %s", e)
        raise HTTPException(status_code=502, detail=f"The schema catalog could not be read: {e}")
    except Exception as e:
        raise _fail_with_500("POST /schemas/find", request.platform_name, e)
    logger.info("POST /schemas/find done candidates=%d", len(candidates))
    return SchemaFindResult(candidates=candidates)


@app.post("/schemas/fetch", response_model=PlatformSchema)
async def fetch_schema_endpoint(request: SchemaFetchRequest) -> PlatformSchema:
    """The JSON Schema at a URL, as compact JSON text. 422 when the URL cannot
    give one (not a public address, not reachable, not a JSON Schema), with the
    reason."""
    logger.info("POST /schemas/fetch url=%s", request.url)
    try:
        schema = await fetch_schema(str(request.url))
    except (ValueError, SchemaDownloadError) as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        raise _fail_with_500("POST /schemas/fetch", request.url, e)
    logger.info("POST /schemas/fetch done url=%s chars=%d", schema["url"], len(schema["content"]))
    return schema
