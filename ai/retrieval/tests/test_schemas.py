"""schemas.py: finding a platform's JSON Schema in SchemaStore's catalog and
fetching it. No real network: every download goes to an httpx.MockTransport, and
DNS answers with a fixed address. The catalog entries are copied from the real
catalog (2026-12)."""
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import retrieval
import safe_download
import schemas

_CATALOG = {
    "schemas": [
        {"name": "gitlab-ci", "description": "configuring Gitlab CI",
         "url": "https://gitlab.com/gitlab-org/gitlab-foss/-/raw/master/app/assets/javascripts/editor/schema/ci.json"},
        {"name": "GitLab Duo Workflow", "description": "GitLab Duo Workflow flow configuration",
         "url": "https://gitlab.com/gitlab-org/modelops/flow_config.schema.json"},
        {"name": "Woodpecker pipeline config", "description": "Woodpecker CI pipeline configuration",
         "url": "https://raw.githubusercontent.com/woodpecker-ci/woodpecker/main/pipeline/frontend/yaml/linter/schema/schema.json"},
        {"name": "Travis CI (.travis.yml)", "description": "Travis CI configuration file",
         "url": "https://www.schemastore.org/travis.json"},
        {"name": "bamboo-spec", "description": "Bamboo Specs configuration", "url": "https://www.schemastore.org/bamboo-spec.json"},
        {"name": "GitHub Workflow", "description": "YAML GitHub Workflow", "url": "https://www.schemastore.org/github-workflow.json"},
        {"name": "not an entry"},
    ]
}


@pytest.fixture(autouse=True)
def _public_dns():
    with patch.object(retrieval.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]):
        yield


def _serve(routes: dict):
    """Makes every download answer from `routes`: url -> httpx.Response, or a
    callable that builds one from the request."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"
        seen.append(url)
        answer = routes.get(url)
        if answer is None:
            return httpx.Response(404)
        return answer(request) if callable(answer) else answer

    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    return patch.object(safe_download.httpx, "AsyncClient", client), seen


def _names(candidates):
    return [candidate["name"] for candidate in candidates]


def test_rank_prefers_the_entry_with_more_of_the_name():
    assert _names(schemas.shortlist(_CATALOG, "GitLab CI"))[:2] == ["gitlab-ci", "GitLab Duo Workflow"]


def test_rank_marks_where_each_schema_lives():
    candidates = schemas.shortlist(_CATALOG, "Woodpecker CI") + schemas.shortlist(_CATALOG, "Bamboo")
    assert [(c["name"], c["source"]) for c in candidates] == [
        ("Woodpecker pipeline config", "external"),
        ("bamboo-spec", "schemastore"),
    ]


def test_rank_never_matches_on_generic_words_alone():
    assert schemas.shortlist(_CATALOG, "TeamCity CI v0.9") == []


def test_rank_puts_an_external_schema_first_on_a_tie():
    catalog = {"schemas": [
        {"name": "Acme", "description": "", "url": "https://www.schemastore.org/acme.json"},
        {"name": "Acme", "description": "", "url": "https://acme.example/schema.json"},
    ]}
    assert [c["source"] for c in schemas.shortlist(catalog, "Acme")] == ["external", "schemastore"]


def test_shortlist_holds_at_most_the_configured_number():
    catalog = {"schemas": [{"name": f"Acme {i}", "url": f"https://acme.example/{i}.json"} for i in range(50)]}
    assert len(schemas.shortlist(catalog, "Acme")) == schemas._SHORTLIST_SIZE


def _model_answers(content=None, error=None):
    """Makes the ranking model answer `content`, or fail with `error`."""
    call = AsyncMock(return_value={"content": content}) if error is None else AsyncMock(side_effect=error)
    return patch.object(schemas.ai_layer_client, "achat", call), call


_GITHUB = {"schemas": [
    {"name": "GitHub Action", "description": "YAML GitHub Actions", "url": "https://www.schemastore.org/github-action.json"},
    {"name": "GitHub Actions typing", "description": "Describe types of GitHub Actions", "url": "https://raw.githubusercontent.com/typing.json"},
    {"name": "GitHub Workflow", "description": "YAML GitHub Workflow", "url": "https://www.schemastore.org/github-workflow.json"},
]}


async def test_find_schemas_returns_only_the_models_picks():
    served, seen = _serve({schemas._CATALOG_URL: httpx.Response(200, json=_GITHUB)})
    model, call = _model_answers('Here: ["https://www.schemastore.org/github-workflow.json", "https://unknown.example/x.json"]')
    with served, model:
        candidates = await schemas.find_schemas("GitHub Actions", "https://docs.github.com/en/actions")
    assert seen == [schemas._CATALOG_URL]
    assert _names(candidates) == ["GitHub Workflow"]
    question = call.call_args.args[1][1]["content"]
    assert "Platform: GitHub Actions" in question and "https://docs.github.com/en/actions" in question


async def test_find_schemas_keeps_the_word_order_without_a_model_answer():
    for model in (_model_answers(error=RuntimeError("quota"))[0], _model_answers("no idea")[0]):
        served, _ = _serve({schemas._CATALOG_URL: httpx.Response(200, json=_GITHUB)})
        with served, model:
            candidates = await schemas.find_schemas("GitHub Actions")
        assert _names(candidates) == ["GitHub Actions typing", "GitHub Action", "GitHub Workflow"]


async def test_find_schemas_finds_none_when_the_model_rejects_every_candidate():
    served, _ = _serve({schemas._CATALOG_URL: httpx.Response(200, json=_GITHUB)})
    model, _ = _model_answers("[]")
    with served, model:
        assert await schemas.find_schemas("GitHub Actions") == []


async def test_find_schemas_returns_at_most_the_configured_number():
    catalog = {"schemas": [{"name": f"Acme {i}", "url": f"https://acme.example/{i}.json"} for i in range(50)]}
    served, _ = _serve({schemas._CATALOG_URL: httpx.Response(200, json=catalog)})
    model, _ = _model_answers(json.dumps([entry["url"] for entry in catalog["schemas"]]))
    with served, model:
        assert len(await schemas.find_schemas("Acme")) == schemas._MAX_CANDIDATES


async def test_find_schemas_asks_no_model_when_nothing_matches():
    served, _ = _serve({schemas._CATALOG_URL: httpx.Response(200, json=_CATALOG)})
    model, call = _model_answers("[]")
    with served, model:
        assert await schemas.find_schemas("TeamCity") == []
    call.assert_not_called()


async def test_fetch_schema_returns_compact_json():
    url = "https://schemas.example/ci.json"
    served, _ = _serve({url: httpx.Response(200, text='{\n  "type": "object",\n  "title": "Ci é"\n}')})
    with served:
        schema = await schemas.fetch_schema(url)
    assert schema == {"url": url, "content": '{"type":"object","title":"Ci é"}'}


async def test_fetch_schema_follows_a_root_that_points_to_another_file():
    stub = {"$schema": "http://json-schema.org/draft-07/schema#", "$ref": "https://vendor.example/schema.json", "type": "object"}
    served, seen = _serve({
        "https://www.schemastore.org/circleciconfig.json": httpx.Response(200, json=stub),
        "https://vendor.example/schema.json": httpx.Response(200, json={"type": "object", "required": ["jobs"]}),
    })
    with served:
        schema = await schemas.fetch_schema("https://www.schemastore.org/circleciconfig.json")
    assert schema["url"] == "https://vendor.example/schema.json"
    assert json.loads(schema["content"]) == {"type": "object", "required": ["jobs"]}
    assert seen == ["https://www.schemastore.org/circleciconfig.json", "https://vendor.example/schema.json"]


async def test_fetch_schema_keeps_a_reference_inside_the_file():
    content = {"$ref": "#/definitions/root", "definitions": {"root": {"type": "object"}}}
    served, _ = _serve({"https://schemas.example/a.json": httpx.Response(200, json=content)})
    with served:
        schema = await schemas.fetch_schema("https://schemas.example/a.json")
    assert json.loads(schema["content"]) == content


async def test_fetch_schema_stops_following_after_the_configured_hops():
    routes = {f"https://schemas.example/{i}.json": httpx.Response(200, json={"$ref": f"https://schemas.example/{i + 1}.json"}) for i in range(10)}
    served, _ = _serve(routes)
    with served, pytest.raises(ValueError, match="points to another file"):
        await schemas.fetch_schema("https://schemas.example/0.json")


async def test_fetch_schema_follows_redirects():
    served, seen = _serve({
        "https://old.example/s.json": httpx.Response(301, headers={"location": "https://new.example/s.json"}),
        "https://new.example/s.json": httpx.Response(200, json={"type": "object"}),
    })
    with served:
        schema = await schemas.fetch_schema("https://old.example/s.json")
    assert seen == ["https://old.example/s.json", "https://new.example/s.json"]
    assert schema["url"] == "https://old.example/s.json"


async def test_fetch_schema_checks_every_redirect_address():
    served, seen = _serve({"https://old.example/s.json": httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})})

    def resolve(host, *_):
        address = "169.254.169.254" if host == "169.254.169.254" else "93.184.216.34"
        return [(2, 1, 6, "", (address, 0))]

    with served, patch.object(retrieval.socket, "getaddrinfo", side_effect=resolve), pytest.raises(ValueError, match="non-public"):
        await schemas.fetch_schema("https://old.example/s.json")
    assert seen == ["https://old.example/s.json"]


async def test_fetch_schema_refuses_a_private_address():
    with patch.object(retrieval.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.5", 0))]):
        with pytest.raises(ValueError, match="non-public"):
            await schemas.fetch_schema("https://internal.example/s.json")


async def test_fetch_schema_refuses_what_is_not_a_json_object():
    served, _ = _serve({
        "https://schemas.example/list.json": httpx.Response(200, json=[1, 2]),
        "https://schemas.example/page.html": httpx.Response(200, text="<html></html>"),
    })
    with served:
        with pytest.raises(ValueError, match="not a JSON object"):
            await schemas.fetch_schema("https://schemas.example/list.json")
        with pytest.raises(ValueError, match="not JSON"):
            await schemas.fetch_schema("https://schemas.example/page.html")


async def test_fetch_schema_stops_at_the_size_limit():
    big = b'{"description": "' + b"x" * (schemas._MAX_BYTES + 10) + b'"}'
    served, _ = _serve({"https://schemas.example/big.json": httpx.Response(200, content=big)})
    with served, pytest.raises(ValueError, match="larger than"):
        await schemas.fetch_schema("https://schemas.example/big.json")


async def test_fetch_schema_reports_an_error_answer():
    served, _ = _serve({})
    with served, pytest.raises(schemas.SchemaDownloadError, match="answered 404"):
        await schemas.fetch_schema("https://schemas.example/missing.json")


async def test_fetch_schema_reports_a_host_that_cannot_be_reached():
    def fail(request):
        raise httpx.ConnectError("refused", request=request)

    served, _ = _serve({"https://schemas.example/down.json": fail})
    with served, pytest.raises(schemas.SchemaDownloadError, match="could not be read"):
        await schemas.fetch_schema("https://schemas.example/down.json")


async def test_fetch_schema_connects_to_the_address_it_checked():
    """The request goes to the checked IP, with the host name kept for the server
    and for TLS, so a DNS record that changes afterward is never asked again."""
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"type": "object"})

    real_client = httpx.AsyncClient
    with patch.object(safe_download.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)):
        await schemas.fetch_schema("https://schemas.example/s.json")
    assert requests[0].url.host == "93.184.216.34"
    assert requests[0].headers["host"] == "schemas.example"
    assert requests[0].extensions["sni_hostname"] == "schemas.example"


async def test_fetch_schema_refuses_an_ipv4_address_inside_an_ipv6_one():
    with patch.object(retrieval.socket, "getaddrinfo", return_value=[(10, 1, 6, "", ("::ffff:127.0.0.1", 0, 0, 0))]):
        with pytest.raises(ValueError, match="non-public"):
            await schemas.fetch_schema("https://rebinding.example/s.json")
