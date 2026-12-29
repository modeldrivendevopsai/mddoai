"""The keys and chain endpoints. A real store in a fresh temp folder and the
real router rebuild; only the one-token provider check is mocked."""
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from conftest import reload_router_modules
from router.usage import KEEP_DAYS

SECRET = "gsk_route_test_secret_0001"
NEW_SECRET = "gsk_route_test_secret_0002"


@pytest.fixture
def app():
    # A fresh, empty data folder and fresh modules: these tests change the chain,
    # and must not see or leave behind another test module's entries.
    reload_router_modules()
    for name in [m for m in sys.modules if m == "main" or m.startswith("routes")]:
        del sys.modules[name]
    with patch("dotenv.load_dotenv"):
        import main
    import router.router as router_module
    for key in router_module.store.list_keys():  # drop what conftest's env keys imported
        router_module.store.delete_key(key["id"])
    router_module.reload_chain()
    import routes.settings as settings
    return TestClient(main.app), router_module, settings


def _ok(*args, **kwargs):
    return {"ok": True}


def _add_key(client, secret=SECRET, provider="groq", label="Murad's key"):
    response = client.post("/keys", json={"provider": provider, "label": label, "secret": secret, "added_by": "murad"})
    assert response.status_code == 201
    return response.json()


def _add_entry(client, settings, key_id, model="groq/openai/gpt-oss-120b", **extra):
    with patch.object(settings, "try_entry", side_effect=_ok):
        response = client.post("/chain", json={"key_id": key_id, "model": model, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def test_store_starts_empty_here(app):
    client, router_module, _ = app
    assert client.get("/chain").json() == []
    assert router_module.chain_names() == []


def test_added_key_is_masked_and_never_returned(app):
    client, _, _ = app
    key = _add_key(client)

    assert key["hint"] == "...0001"
    assert SECRET not in client.get("/keys").text
    assert SECRET not in str(key)


def test_added_entry_is_used_at_once_without_restart(app):
    client, router_module, settings = app
    key = _add_key(client)
    entry = _add_entry(client, settings, key["id"])

    assert router_module.chain_names() == [entry["id"]]
    providers = client.get("/providers").json()
    assert providers[0]["name"] == entry["id"] and providers[0]["available"] is True
    deployment = router_module._router.get_model_list()[0]
    assert deployment["litellm_params"]["api_key"] == SECRET


def test_entry_that_fails_its_check_is_refused(app):
    client, router_module, settings = app
    key = _add_key(client)
    with patch.object(settings, "try_entry", return_value={"ok": False, "error": "invalid api key"}):
        response = client.post("/chain", json={"key_id": key["id"], "model": "groq/nope"})

    assert response.status_code == 422
    assert "invalid api key" in response.json()["detail"]
    assert client.get("/chain").json() == []
    assert router_module.chain_names() == []


def test_check_can_be_skipped(app):
    client, _, settings = app
    key = _add_key(client)
    with patch.object(settings, "try_entry") as check:
        response = client.post("/chain", json={"key_id": key["id"], "model": "groq/x", "test_first": False})

    assert response.status_code == 201
    check.assert_not_called()


def test_switch_off_and_on(app):
    client, router_module, settings = app
    key = _add_key(client)
    a = _add_entry(client, settings, key["id"], "groq/a")
    b = _add_entry(client, settings, key["id"], "groq/b")

    assert client.patch(f"/chain/{a['id']}", json={"enabled": False}).status_code == 200
    assert router_module.chain_names() == [b["id"]]

    client.patch(f"/chain/{a['id']}", json={"enabled": True})
    assert router_module.chain_names() == [a["id"], b["id"]]


def test_reorder_and_insert_at_position(app):
    client, router_module, settings = app
    key = _add_key(client)
    a = _add_entry(client, settings, key["id"], "groq/a")
    b = _add_entry(client, settings, key["id"], "groq/b")
    top = _add_entry(client, settings, key["id"], "groq/top", position=0)
    assert router_module.chain_names() == [top["id"], a["id"], b["id"]]

    response = client.put("/chain/order", json={"entry_ids": [b["id"], a["id"], top["id"]]})

    assert response.status_code == 200
    assert router_module.chain_names() == [b["id"], a["id"], top["id"]]


def test_reorder_that_drops_an_entry_is_refused(app):
    client, router_module, settings = app
    key = _add_key(client)
    a = _add_entry(client, settings, key["id"], "groq/a")
    b = _add_entry(client, settings, key["id"], "groq/b")

    response = client.put("/chain/order", json={"entry_ids": [b["id"]]})

    assert response.status_code == 422
    assert router_module.chain_names() == [a["id"], b["id"]]


def test_replaced_secret_is_used_at_once(app):
    client, router_module, settings = app
    key = _add_key(client)
    _add_entry(client, settings, key["id"])

    response = client.patch(f"/keys/{key['id']}", json={"secret": NEW_SECRET})

    assert response.json()["hint"] == "...0002"
    assert router_module._router.get_model_list()[0]["litellm_params"]["api_key"] == NEW_SECRET


def test_deleting_a_key_removes_its_entries_from_the_chain(app):
    client, router_module, settings = app
    groq = _add_key(client)
    other = _add_key(client, secret="AIza_route_test_0003", provider="gemini", label="google")
    _add_entry(client, settings, groq["id"], "groq/a")
    kept = _add_entry(client, settings, other["id"], "gemini/b")

    assert client.delete(f"/keys/{groq['id']}").status_code == 204
    assert router_module.chain_names() == [kept["id"]]


def test_deleting_an_entry(app):
    client, router_module, settings = app
    key = _add_key(client)
    entry = _add_entry(client, settings, key["id"])

    assert client.delete(f"/chain/{entry['id']}").status_code == 204
    assert router_module.chain_names() == []


def test_test_endpoint_checks_one_entry_with_its_real_secret(app):
    client, _, settings = app
    key = _add_key(client)
    entry = _add_entry(client, settings, key["id"], "groq/a")
    with patch.object(settings, "try_entry", return_value={"ok": False, "error": "rate limited"}) as check:
        response = client.post(f"/chain/{entry['id']}/test")

    check.assert_called_once_with(SECRET, "groq/a")
    assert response.json() == {"ok": False, "error": "rate limited"}


@pytest.mark.parametrize("method,path,body", [
    ("patch", "/keys/k_missing", {"label": "x"}),
    ("delete", "/keys/k_missing", None),
    ("post", "/chain", {"key_id": "k_missing", "model": "groq/a"}),
    ("patch", "/chain/c_missing", {"enabled": False}),
    ("delete", "/chain/c_missing", None),
    ("post", "/chain/c_missing/test", None),
])
def test_unknown_ids_are_404(app, method, path, body):
    client, _, _ = app
    kwargs = {"json": body} if body is not None else {}
    assert getattr(client, method)(path, **kwargs).status_code == 404


def test_empty_secret_or_label_is_refused(app):
    client, _, _ = app
    assert client.post("/keys", json={"provider": "groq", "label": "x", "secret": ""}).status_code == 422
    assert client.post("/keys", json={"provider": "groq", "label": "", "secret": SECRET}).status_code == 422


def test_provider_types_and_model_suggestions_come_from_litellm(app):
    client, _, _ = app
    providers = client.get("/provider-types").json()
    assert {"groq", "gemini", "anthropic", "openai"} <= set(providers)

    models = client.get("/provider-types/groq/models").json()
    assert models and all(m.startswith("groq/") for m in models)


def test_check_scrubs_the_secret_from_provider_errors():
    from router import entry_check

    with patch.object(entry_check.litellm, "completion", side_effect=RuntimeError(f"bad key {SECRET} rejected")):
        result = entry_check.try_entry(SECRET, "groq/a")

    assert result == {"ok": False, "error": "bad key [key] rejected"}


def test_check_passes_when_the_provider_answers():
    from router import entry_check

    with patch.object(entry_check.litellm, "completion") as completion:
        assert entry_check.try_entry(SECRET, "groq/a") == {"ok": True}

    assert completion.call_args.kwargs["api_key"] == SECRET
    assert completion.call_args.kwargs["model"] == "groq/a"


def test_usage_endpoint_names_each_entry(app):
    client, router_module, settings = app
    key = _add_key(client)
    entry = _add_entry(client, settings, key["id"], "groq/a")
    router_module.usage.record(entry["id"], "groq/a", ok=False, error_type="rate_limit", error="429")
    router_module.usage.record("c_gone", "groq/old", ok=True)

    rows = {r["entry_id"]: r for r in client.get("/usage?hours=24").json()}

    assert rows[entry["id"]]["rate_limited"] == 1
    assert rows[entry["id"]]["key_label"] == "Murad's key" and rows[entry["id"]]["in_chain"] is True
    assert rows["c_gone"]["in_chain"] is False
    assert client.get("/usage?hours=0").status_code == 422


def test_usage_endpoint_covers_all_that_is_kept_and_no_more(app):
    client, router_module, _ = app
    router_module.usage.record("c_old", "groq/a", ok=True, at=datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS - 1))

    assert "c_old" not in {r["entry_id"] for r in client.get("/usage?hours=24").json()}
    assert "c_old" in {r["entry_id"] for r in client.get("/usage").json()}
    assert client.get(f"/usage?hours={KEEP_DAYS * 24}").status_code == 200
    assert client.get(f"/usage?hours={KEEP_DAYS * 24 + 1}").status_code == 422


def test_entry_for_another_providers_model_is_refused_before_any_test_call(app):
    client, _, settings = app
    key = _add_key(client, provider="openai", secret="sk-route-test-openai-0004")

    with patch.object(settings, "try_entry") as check:
        response = client.post("/chain", json={"key_id": key["id"], "model": "groq/openai/gpt-oss-120b"})

    assert response.status_code == 422
    assert "openai" in response.json()["detail"]
    check.assert_not_called()


def test_changing_an_entry_to_another_providers_model_is_refused(app):
    client, _, settings = app
    entry = _add_entry(client, settings, _add_key(client)["id"])

    response = client.patch(f"/chain/{entry['id']}", json={"model": "openai/gpt-4o-mini"})

    assert response.status_code == 422
    assert client.get("/chain").json()[0]["model"] == "groq/openai/gpt-oss-120b"


def test_a_key_saved_under_another_encryption_key_is_marked_and_skipped(app):
    client, router_module, settings = app
    key = _add_key(client)
    entry = _add_entry(client, settings, key["id"])
    # As if MDDOAI_KEYS_ENCRYPTION_KEY changed after this key was saved.
    foreign = Fernet(Fernet.generate_key()).encrypt(SECRET.encode())
    with closing(sqlite3.connect(router_module.store._db_path)) as db, db:
        db.execute("UPDATE keys SET secret = ? WHERE id = ?", (foreign, key["id"]))
    router_module.reload_chain()

    assert client.get("/keys").json()[0]["readable"] is False
    assert client.get("/chain").json()[0]["readable"] is False
    assert entry["id"] not in router_module.chain_names()
    check = client.post(f"/chain/{entry['id']}/test").json()
    assert check["ok"] is False and "Replace it" in check["error"]
