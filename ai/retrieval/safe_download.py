"""Downloading a URL a person typed, without reaching an internal address.

The host is resolved once, every address is checked, and the connection goes to
that checked address, so a DNS record that changes between the check and the
connection cannot redirect it. A redirect gets the same treatment, hop by hop.
The body stops at a size limit.
"""
import asyncio
from urllib.parse import urljoin, urlparse

import httpx

import retrieval


class SchemaDownloadError(Exception):
    """A download did not succeed: the host answered with an error, or could not
    be reached. The message names the address and what happened."""


async def download(url: str, *, max_bytes: int, timeout: float, max_redirects: int) -> bytes:
    """The body of `url`, following redirects. Raises ValueError for an address
    that is not public or a body over `max_bytes`, SchemaDownloadError otherwise."""
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        for _ in range(max_redirects + 1):
            body, redirect = await _request(client, url, max_bytes)
            if body is not None:
                return body
            url = redirect
    raise SchemaDownloadError(f"{url} redirected more than {max_redirects} times.")


async def _request(client: httpx.AsyncClient, url: str, max_bytes: int) -> tuple[bytes | None, str]:
    """(body, "") for an answer, (None, next address) for a redirect."""
    address = await asyncio.to_thread(retrieval.resolve_public_address, url)
    try:
        pinned_url, options = _pinned(url, address)
        async with client.stream("GET", pinned_url, **options) as response:
            if response.is_redirect:
                return None, urljoin(url, response.headers["location"])
            if not response.is_success:
                raise SchemaDownloadError(f"{url} answered {response.status_code}.")
            return await _read_limited(response, url, max_bytes), ""
    except httpx.HTTPError as e:
        raise SchemaDownloadError(f"{url} could not be read ({type(e).__name__}).") from e


def _pinned(url: str, address: str) -> tuple[str, dict]:
    """The request's address and options to connect to `address` while the server
    still sees the host name: Host header, and the name for TLS."""
    parsed = urlparse(url)
    host = f"[{address}]" if ":" in address else address
    port = f":{parsed.port}" if parsed.port else ""
    pinned = parsed._replace(netloc=f"{host}{port}").geturl()
    name = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    options = {"headers": {"Host": name + port}}
    if name == parsed.hostname:
        options["extensions"] = {"sni_hostname": name}
    return pinned, options


async def _read_limited(response: httpx.Response, url: str, max_bytes: int) -> bytes:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > max_bytes:
            raise ValueError(f"{url} is larger than {max_bytes} bytes.")
    return bytes(body)
