"""Key and chain store tests. A real SQLite file in a temp folder, no mocks."""
import sqlite3

import pytest

from router.key_store import KeyStore, NotFound, SecretUnreadable, generate_encryption_key

SECRET = "gsk_test_secret_value_1234"


@pytest.fixture
def enc_key():
    return generate_encryption_key()


@pytest.fixture
def store(tmp_path, enc_key):
    return KeyStore(tmp_path / "keys.db", enc_key)


def test_secret_is_encrypted_on_disk_and_never_listed(store, tmp_path):
    key = store.add_key("groq", "Murad's key", SECRET, added_by="murad")

    assert key["hint"] == "...1234"
    assert "secret" not in key
    assert all("secret" not in k for k in store.list_keys())
    raw = sqlite3.connect(tmp_path / "keys.db").execute("SELECT secret FROM keys").fetchone()[0]
    assert SECRET.encode() not in raw


def test_short_secret_gets_no_hint(store):
    assert store.add_key("groq", "short", "abc")["hint"] == ""


def test_empty_secret_is_refused(store):
    with pytest.raises(ValueError):
        store.add_key("groq", "empty", "")


def test_entries_are_appended_in_order_and_chain_has_no_secrets(store):
    k = store.add_key("gemini", "google", SECRET)
    a = store.add_entry(k["id"], "gemini/gemini-3.5-flash-lite")
    b = store.add_entry(k["id"], "gemini/gemini-3.1-flash-lite")

    chain = store.list_chain()
    assert [e["id"] for e in chain] == [a["id"], b["id"]]
    assert [e["position"] for e in chain] == [0, 1]
    assert chain[0]["key_label"] == "google"
    assert all("api_key" not in e and "secret" not in e for e in chain)


def test_add_entry_at_position_inserts(store):
    k = store.add_key("groq", "g", SECRET)
    a = store.add_entry(k["id"], "groq/a")
    b = store.add_entry(k["id"], "groq/b")
    c = store.add_entry(k["id"], "groq/c", position=0)

    assert [e["id"] for e in store.list_chain()] == [c["id"], a["id"], b["id"]]


def test_add_entry_for_unknown_key_is_not_found(store):
    with pytest.raises(NotFound):
        store.add_entry("k_missing", "groq/a")


def test_enabled_chain_skips_disabled_and_decrypts(store):
    k = store.add_key("groq", "g", SECRET)
    a = store.add_entry(k["id"], "groq/a")
    b = store.add_entry(k["id"], "groq/b")
    store.update_entry(a["id"], enabled=False)

    assert store.enabled_chain() == [{"id": b["id"], "model": "groq/b", "api_key": SECRET}]


def test_reorder_sets_whole_order(store):
    k = store.add_key("groq", "g", SECRET)
    ids = [store.add_entry(k["id"], f"groq/{n}")["id"] for n in "abc"]

    chain = store.reorder([ids[2], ids[0], ids[1]])

    assert [e["id"] for e in chain] == [ids[2], ids[0], ids[1]]
    assert [e["position"] for e in chain] == [0, 1, 2]


@pytest.mark.parametrize("bad", [lambda ids: ids[:2], lambda ids: ids + [ids[0]], lambda ids: ids[:2] + ["c_x"]])
def test_reorder_refuses_incomplete_or_duplicate_lists(store, bad):
    k = store.add_key("groq", "g", SECRET)
    ids = [store.add_entry(k["id"], f"groq/{n}")["id"] for n in "abc"]

    with pytest.raises(ValueError):
        store.reorder(bad(ids))
    assert [e["id"] for e in store.list_chain()] == ids


def test_replace_secret_changes_what_router_gets(store):
    k = store.add_key("groq", "g", SECRET)
    store.add_entry(k["id"], "groq/a")

    updated = store.update_key(k["id"], secret="gsk_new_secret_value_9999", label="renamed")

    assert updated["hint"] == "...9999"
    assert updated["label"] == "renamed"
    assert store.enabled_chain()[0]["api_key"] == "gsk_new_secret_value_9999"


def test_delete_key_removes_its_entries_and_closes_gaps(store):
    k1 = store.add_key("groq", "g", SECRET)
    k2 = store.add_key("mistral", "m", SECRET)
    store.add_entry(k1["id"], "groq/a")
    m = store.add_entry(k2["id"], "mistral/a")
    store.add_entry(k1["id"], "groq/b")

    store.delete_key(k1["id"])

    chain = store.list_chain()
    assert [e["id"] for e in chain] == [m["id"]]
    assert chain[0]["position"] == 0


def test_delete_entry_closes_gaps(store):
    k = store.add_key("groq", "g", SECRET)
    ids = [store.add_entry(k["id"], f"groq/{n}")["id"] for n in "abc"]

    store.delete_entry(ids[1])

    assert [(e["id"], e["position"]) for e in store.list_chain()] == [(ids[0], 0), (ids[2], 1)]


def test_unknown_ids_are_not_found(store):
    for call in (
        lambda: store.get_key("k_x"),
        lambda: store.update_key("k_x", label="x"),
        lambda: store.delete_key("k_x"),
        lambda: store.update_entry("c_x", enabled=False),
        lambda: store.delete_entry("c_x"),
    ):
        with pytest.raises(NotFound):
            call()


def test_store_survives_restart(tmp_path, enc_key):
    first = KeyStore(tmp_path / "keys.db", enc_key)
    k = first.add_key("groq", "g", SECRET)
    first.add_entry(k["id"], "groq/a")

    second = KeyStore(tmp_path / "keys.db", enc_key)

    assert second.enabled_chain()[0]["api_key"] == SECRET


def test_wrong_encryption_key_skips_those_entries_and_marks_them(tmp_path, enc_key):
    first = KeyStore(tmp_path / "keys.db", enc_key)
    old = first.add_key("groq", "g", SECRET)
    first.add_entry(old["id"], "groq/a")

    second = KeyStore(tmp_path / "keys.db", generate_encryption_key())
    readable_key = second.add_key("groq", "new", "gsk_other_secret_5678")
    second.add_entry(readable_key["id"], "groq/b")

    assert [e["model"] for e in second.enabled_chain()] == ["groq/b"]
    assert {k["label"]: k["readable"] for k in second.list_keys()} == {"g": False, "new": True}
    assert [e["readable"] for e in second.list_chain()] == [False, True]
    with pytest.raises(SecretUnreadable):
        second.secret_for(old["id"])


def test_replacing_an_unreadable_secret_brings_its_entries_back(tmp_path, enc_key):
    first = KeyStore(tmp_path / "keys.db", enc_key)
    key = first.add_key("groq", "g", SECRET)
    first.add_entry(key["id"], "groq/a")
    second = KeyStore(tmp_path / "keys.db", generate_encryption_key())

    second.update_key(key["id"], secret="gsk_replaced_secret_9999")

    assert second.get_key(key["id"])["readable"] is True
    assert second.enabled_chain()[0]["api_key"] == "gsk_replaced_secret_9999"


def test_malformed_encryption_key_is_a_clear_error(tmp_path):
    with pytest.raises(RuntimeError, match="MDDOAI_KEYS_ENCRYPTION_KEY"):
        KeyStore(tmp_path / "keys.db", "not-a-fernet-key")


def test_entry_model_must_match_its_keys_provider(store):
    key = store.add_key("openai", "o", SECRET)

    with pytest.raises(ValueError, match="openai"):
        store.add_entry(key["id"], "groq/openai/gpt-oss-120b")
    entry = store.add_entry(key["id"], "openai/gpt-4o-mini")
    with pytest.raises(ValueError, match="openai"):
        store.update_entry(entry["id"], model="groq/llama")
    assert store.get_entry(entry["id"])["model"] == "openai/gpt-4o-mini"


ENV_MODELS = [
    {"name": "gemini-flash", "model": "gemini/gemini-3.5-flash-lite", "key": "google-secret-aaaa"},
    {"name": "gemini-3.1-flash-lite", "model": "gemini/gemini-3.1-flash-lite", "key": "google-secret-aaaa"},
    {"name": "cerebras-120b", "model": "cerebras/gpt-oss-120b", "key": None},
    {"name": "groq-oss-120b", "model": "groq/openai/gpt-oss-120b", "key": "groq-secret-bbbb"},
]


def test_import_from_env_keeps_order_and_shares_keys(store):
    added = store.import_from_env(ENV_MODELS)

    assert added == 3
    chain = store.list_chain()
    assert [e["model"] for e in chain] == [
        "gemini/gemini-3.5-flash-lite",
        "gemini/gemini-3.1-flash-lite",
        "groq/openai/gpt-oss-120b",
    ]
    assert chain[0]["key_id"] == chain[1]["key_id"]
    assert sorted(k["provider"] for k in store.list_keys()) == ["gemini", "groq"]


def test_import_from_env_does_nothing_once_store_has_keys(store):
    store.import_from_env(ENV_MODELS)

    assert store.import_from_env(ENV_MODELS) == 0
    assert len(store.list_chain()) == 3


def test_import_from_env_never_runs_again_after_every_key_is_deleted(store):
    store.import_from_env(ENV_MODELS)
    for key in store.list_keys():
        store.delete_key(key["id"])

    assert store.import_from_env(ENV_MODELS) == 0
    assert store.list_keys() == []


def test_import_from_env_skips_a_store_filled_before_the_marker_existed(store):
    store.add_key("groq", "added in Settings", SECRET)

    assert store.import_from_env(ENV_MODELS) == 0
    for key in store.list_keys():
        store.delete_key(key["id"])
    assert store.import_from_env(ENV_MODELS) == 0
