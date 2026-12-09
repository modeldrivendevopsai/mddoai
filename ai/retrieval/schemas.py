"""Finding and fetching a CI/CD platform's JSON Schema: the machine-readable form
of the configuration syntax reference this service fetches.

SchemaStore's catalog has one entry per kind of file, with the URL of its schema.
An entry points either to a copy SchemaStore hosts or to a schema hosted
elsewhere, usually by the project whose files it describes, so one lookup finds
both. A lookup works like the crawl's link ranking: shared words make a
shortlist, free, and a model picks the pipeline file's schemas from it,
preferring the platform's own. The model's answer is final, so it can find none.
Only when the model call fails does the word order stand.

Every download is checked like a page fetch: a public http(s) address only, on
every redirect too. It stops at a size limit.
"""
import json
import logging
import re
from typing import Literal, TypedDict
from urllib.parse import urljoin, urlparse

import httpx

import retrieval
from clients import ai_layer_client

logger = logging.getLogger(__name__)

# The settings, from the service's one config file (see config.yaml).
_CATALOG_URL = str(retrieval._config["SCHEMA_CATALOG_URL"])
_SCHEMASTORE_PREFIXES = tuple(str(prefix) for prefix in retrieval._config["SCHEMASTORE_URL_PREFIXES"])
_GENERIC_WORDS = frozenset(str(word) for word in retrieval._config["SCHEMA_GENERIC_WORDS"])
_SHORTLIST_SIZE = int(retrieval._config["SCHEMA_SHORTLIST_SIZE"])
_MAX_CANDIDATES = int(retrieval._config["MAX_SCHEMA_CANDIDATES"])
_RANKING_TIMEOUT = float(retrieval._config["SCHEMA_RANKING_TIMEOUT"])
_RANKING_PROMPT = str(retrieval._config["SCHEMA_RANKING_PROMPT"])
_MAX_BYTES = int(retrieval._config["MAX_SCHEMA_BYTES"])
_TIMEOUT = float(retrieval._config["SCHEMA_FETCH_TIMEOUT"])
_MAX_REFERENCE_HOPS = int(retrieval._config["MAX_SCHEMA_REFERENCE_HOPS"])
_MAX_REDIRECTS = int(retrieval._config["MAX_SCHEMA_REDIRECTS"])

_WORD = re.compile(r"[a-z0-9]+")
_VERSION = re.compile(r"v?\d+")


class SchemaCandidate(TypedDict):
    name: str
    description: str
    url: str
    # "schemastore" for SchemaStore's own copy, "external" for a schema hosted
    # anywhere else: usually by the platform's own project, not always.
    source: Literal["external", "schemastore"]


class PlatformSchema(TypedDict):
    # The file the schema was read from: the given URL, or the file its root
    # points to. A redirect does not change it.
    url: str
    # The schema as compact JSON text.
    content: str


class SchemaDownloadError(Exception):
    """A download did not succeed: the host answered with an error, or could not
    be reached. The message names the address and what happened."""


def _words(text: str) -> set[str]:
    """The words of `text` as they are compared: lowercase, without version
    numbers, and without a plural s, so "Actions" matches "Action"."""
    words = {word.removesuffix("s") for word in _WORD.findall(text.lower()) if not _VERSION.fullmatch(word)}
    return words - {""}


def _source(url: str) -> Literal["external", "schemastore"]:
    return "schemastore" if url.startswith(_SCHEMASTORE_PREFIXES) else "external"


def shortlist(catalog: dict, platform_name: str) -> list[SchemaCandidate]:
    """The catalog entries that share words with `platform_name`, best first:
    the most of its words in an entry's name, then in its description, then an
    external schema before SchemaStore's copy, as the platform's own is external,
    then the shorter name. An
    entry has to share at least one word that is not generic."""
    wanted = _words(platform_name)
    distinctive = wanted - _GENERIC_WORDS
    ranked = []
    for entry in catalog.get("schemas") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not isinstance(entry.get("url"), str):
            continue
        name, url = entry["name"], entry["url"]
        description = entry["description"] if isinstance(entry.get("description"), str) else ""
        in_name = wanted & _words(name)
        in_description = wanted & _words(description)
        if not distinctive & (in_name | in_description):
            continue
        candidate: SchemaCandidate = {"name": name, "description": description, "url": url, "source": _source(url)}
        order = (-len(in_name), -len(in_description), candidate["source"] != "external", len(name))
        ranked.append((order, candidate))
    ranked.sort(key=lambda pair: pair[0])
    return [candidate for _, candidate in ranked[:_SHORTLIST_SIZE]]


async def find_schemas(platform_name: str, documentation_url: str | None = None) -> list[SchemaCandidate]:
    """The schemas SchemaStore's catalog lists for a platform, best first: the
    shortlist entries the model chose, in its order. Raises SchemaDownloadError or
    ValueError when the catalog cannot be read."""
    catalog = _parse_json(await _download(_CATALOG_URL), _CATALOG_URL)
    if not isinstance(catalog, dict):
        raise ValueError(f"{_CATALOG_URL} is not a schema catalog")
    candidates = shortlist(catalog, platform_name)
    if not candidates:
        return []
    return (await _model_order(candidates, platform_name, documentation_url))[:_MAX_CANDIDATES]


async def _model_order(candidates: list[SchemaCandidate], platform_name: str, documentation_url: str | None) -> list[SchemaCandidate]:
    """The candidates the model names, in its order; none when it names none.
    When the call fails or its answer has no JSON array, all of `candidates` in
    word order, so a lookup still offers something to pick from."""
    listing = "\n".join(
        f"{c['url']} | name: {c['name']!r} | description: {c['description']!r} | source: {c['source']}" for c in candidates
    )
    messages = [
        {"role": "system", "content": _RANKING_PROMPT},
        {"role": "user", "content": f"Platform: {platform_name}\nDocumentation: {documentation_url or 'not given'}\n\nCandidates:\n{listing}"},
    ]
    try:
        async with httpx.AsyncClient(timeout=_RANKING_TIMEOUT) as client:
            content = (await ai_layer_client.achat(client, messages))["content"]
        match = re.search(r"\[.*\]", content, re.DOTALL)
        chosen = json.loads(match.group(0)) if match else None
    except Exception:
        logger.warning("schema ranking call failed, keeping the word order", exc_info=True)
        return candidates
    if not isinstance(chosen, list):
        logger.warning("schema ranking answer has no JSON array: %r", content[:300])
        return candidates
    by_url = {c["url"]: c for c in candidates}
    picked = [by_url[url] for url in dict.fromkeys(chosen) if isinstance(url, str) and url in by_url]
    logger.info("schema ranking chose %d of %d candidates", len(picked), len(candidates))
    return picked


async def fetch_schema(url: str) -> PlatformSchema:
    """The JSON Schema at `url`, as compact JSON text. A schema whose root only
    points to another file is followed there. Raises ValueError when `url` is
    not a public address or does not hold a JSON Schema, and SchemaDownloadError
    when it cannot be downloaded."""
    for _ in range(_MAX_REFERENCE_HOPS + 1):
        schema = _parse_json(await _download(url), url)
        if not isinstance(schema, dict):
            raise ValueError(f"{url} is not a JSON Schema: it is not a JSON object.")
        target = _root_reference(schema, url)
        if target is None:
            return {"url": url, "content": json.dumps(schema, separators=(",", ":"), ensure_ascii=False)}
        logger.info("schema at %s points to %s, following it", url, target)
        url = target
    raise ValueError(f"The schema points to another file more than {_MAX_REFERENCE_HOPS} times.")


def _root_reference(schema: dict, base_url: str) -> str | None:
    """The address a schema's root points to when the whole schema is a pointer
    to another file, such as SchemaStore's CircleCI entry. None for a reference
    inside the file, or to a part of another file."""
    reference = schema.get("$ref")
    if not isinstance(reference, str) or reference.startswith("#"):
        return None
    target = urljoin(base_url, reference)
    parsed = urlparse(target)
    if parsed.scheme not in ("http", "https") or parsed.fragment not in ("", "/"):
        return None
    return target.split("#", 1)[0]


def _parse_json(data: bytes, url: str):
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ValueError(f"{url} is not JSON.") from None


async def _download(url: str) -> bytes:
    """The body of `url`, following redirects, each address checked first."""
    async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as client:
        for _ in range(_MAX_REDIRECTS + 1):
            retrieval._validate_fetchable_url(url)
            try:
                async with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers["location"])
                        continue
                    if not response.is_success:
                        raise SchemaDownloadError(f"{url} answered {response.status_code}.")
                    return await _read_limited(response, url)
            except httpx.HTTPError as e:
                raise SchemaDownloadError(f"{url} could not be read ({type(e).__name__}).") from e
    raise SchemaDownloadError(f"{url} redirected more than {_MAX_REDIRECTS} times.")


async def _read_limited(response: httpx.Response, url: str) -> bytes:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > _MAX_BYTES:
            raise ValueError(f"{url} is larger than {_MAX_BYTES} bytes.")
    return bytes(body)
