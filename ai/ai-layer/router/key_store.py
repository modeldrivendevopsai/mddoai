"""Where ai-layer keeps its provider keys and its chain.

A key is one secret for one provider (any provider LiteLLM supports). A chain
entry puts a key to work with one model; the chain is the entries in position
order, and ai-layer tries the enabled ones from top to bottom. One key can back
several entries, such as one Google key for two Gemini models.

Secrets are encrypted with Fernet before they are written, and nothing this
module returns to a caller holds one, except enabled_chain(), which the router
needs to build its deployments.
"""
import secrets
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

# Shortest secret that gets a hint. Showing the last 4 characters of a very
# short secret would give away too much of it. Engineering guess: real provider
# keys are 30+ characters.
_MIN_SECRET_LENGTH_FOR_HINT = 12
_HINT_LENGTH = 4

_SCHEMA = """
CREATE TABLE IF NOT EXISTS keys (
    id         TEXT PRIMARY KEY,
    provider   TEXT NOT NULL,
    label      TEXT NOT NULL,
    added_by   TEXT NOT NULL DEFAULT '',
    secret     BLOB NOT NULL,
    hint       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chain_entries (
    id       TEXT PRIMARY KEY,
    key_id   TEXT NOT NULL REFERENCES keys(id) ON DELETE CASCADE,
    model    TEXT NOT NULL,
    enabled  INTEGER NOT NULL DEFAULT 1,
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS store_info (
    name  TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Set once the store has held keys, so the .env import never runs again, even
# after every key has been deleted from the Settings screen.
_ENV_IMPORT_DONE = "env_import_done"


class NotFound(LookupError):
    """No key or chain entry has that id."""


class SecretUnreadable(RuntimeError):
    """A stored secret can't be decrypted: the encryption key changed or was lost."""


def generate_encryption_key() -> str:
    """A new value for MDDOAI_KEYS_ENCRYPTION_KEY."""
    return Fernet.generate_key().decode()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(4)}"


def _hint(secret: str) -> str:
    if len(secret) < _MIN_SECRET_LENGTH_FOR_HINT:
        return ""
    return "..." + secret[-_HINT_LENGTH:]


def _provider_of(model: str) -> str:
    # LiteLLM model strings are "<provider>/<model>", e.g. "groq/openai/gpt-oss-120b".
    return model.split("/", 1)[0]


def _without_secret(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys() if k != "secret"}


def _check_provider(db: sqlite3.Connection, key_id: str, model: str) -> None:
    # A key works only with its own provider's models: a groq model sent with an
    # openai key fails on every call, so it is refused before it reaches the chain.
    row = db.execute("SELECT provider FROM keys WHERE id = ?", (key_id,)).fetchone()
    if row is None:
        raise NotFound(f"No key with id '{key_id}'.")
    if _provider_of(model) != row[0]:
        raise ValueError(
            f"This is a {row[0]} key, so the model must be a {row[0]} one, starting with '{row[0]}/'."
        )


class KeyStore:
    def __init__(self, db_path: Path, encryption_key: str):
        self._db_path = Path(db_path)
        try:
            self._fernet = Fernet(encryption_key.encode())
        except ValueError as e:
            raise RuntimeError(
                "MDDOAI_KEYS_ENCRYPTION_KEY is not a valid key. See .env.example for how to make one."
            ) from e
        # sqlite3 connections are opened per call; the lock keeps a
        # read-modify-write (like reordering) from interleaving with another.
        self._lock = threading.Lock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._db_path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    # Keys

    def add_key(self, provider: str, label: str, secret: str, added_by: str = "") -> dict:
        if not secret:
            raise ValueError("A key needs a secret.")
        key_id = _new_id("k")
        with self._lock, closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO keys (id, provider, label, added_by, secret, hint, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key_id, provider, label, added_by, self._fernet.encrypt(secret.encode()), _hint(secret), _now()),
            )
        return self.get_key(key_id)

    def get_key(self, key_id: str) -> dict:
        key = next((k for k in self.list_keys() if k["id"] == key_id), None)
        if key is None:
            raise NotFound(f"No key with id '{key_id}'.")
        return key

    def list_keys(self) -> list[dict]:
        """Every key, without its secret. `readable` is False for a key saved
        under another MDDOAI_KEYS_ENCRYPTION_KEY: it stays listed so its secret
        can be replaced, and the router leaves its entries out."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT id, provider, label, added_by, hint, created_at, secret FROM keys ORDER BY created_at, id"
            ).fetchall()
        return [{**_without_secret(r), "readable": self._readable(r["secret"])} for r in rows]

    def update_key(self, key_id: str, *, label: str | None = None, secret: str | None = None) -> dict:
        if secret == "":
            raise ValueError("A key needs a secret.")
        with self._lock, closing(self._connect()) as db, db:
            if db.execute("SELECT 1 FROM keys WHERE id = ?", (key_id,)).fetchone() is None:
                raise NotFound(f"No key with id '{key_id}'.")
            if label is not None:
                db.execute("UPDATE keys SET label = ? WHERE id = ?", (label, key_id))
            if secret is not None:
                db.execute(
                    "UPDATE keys SET secret = ?, hint = ? WHERE id = ?",
                    (self._fernet.encrypt(secret.encode()), _hint(secret), key_id),
                )
        return self.get_key(key_id)

    def delete_key(self, key_id: str) -> None:
        """Deletes the key and every chain entry that uses it."""
        with self._lock, closing(self._connect()) as db, db:
            if db.execute("DELETE FROM keys WHERE id = ?", (key_id,)).rowcount == 0:
                raise NotFound(f"No key with id '{key_id}'.")
            self._compact_positions(db)

    # Chain

    def add_entry(self, key_id: str, model: str, position: int | None = None, enabled: bool = True) -> dict:
        """Adds a chain entry. position counts from 0; None puts it at the bottom."""
        entry_id = _new_id("c")
        with self._lock, closing(self._connect()) as db, db:
            _check_provider(db, key_id, model)
            ids = [r["id"] for r in db.execute("SELECT id FROM chain_entries ORDER BY position")]
            at = len(ids) if position is None else max(0, min(position, len(ids)))
            db.execute(
                "INSERT INTO chain_entries (id, key_id, model, enabled, position) VALUES (?, ?, ?, ?, ?)",
                (entry_id, key_id, model, int(enabled), len(ids)),
            )
            ids.insert(at, entry_id)
            self._write_order(db, ids)
        return self.get_entry(entry_id)

    def get_entry(self, entry_id: str) -> dict:
        entry = next((e for e in self.list_chain() if e["id"] == entry_id), None)
        if entry is None:
            raise NotFound(f"No chain entry with id '{entry_id}'.")
        return entry

    def list_chain(self) -> list[dict]:
        """Every entry, top to bottom, with its key's label and provider. No secrets."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT c.id, c.key_id, c.model, c.enabled, c.position, k.label AS key_label,"
                " k.provider, k.hint, k.secret FROM chain_entries c JOIN keys k ON k.id = c.key_id"
                " ORDER BY c.position"
            ).fetchall()
        return [
            {**_without_secret(r), "enabled": bool(r["enabled"]), "readable": self._readable(r["secret"])} for r in rows
        ]

    def update_entry(self, entry_id: str, *, enabled: bool | None = None, model: str | None = None) -> dict:
        with self._lock, closing(self._connect()) as db, db:
            row = db.execute("SELECT key_id FROM chain_entries WHERE id = ?", (entry_id,)).fetchone()
            if row is None:
                raise NotFound(f"No chain entry with id '{entry_id}'.")
            if model is not None:
                _check_provider(db, row["key_id"], model)
            if enabled is not None:
                db.execute("UPDATE chain_entries SET enabled = ? WHERE id = ?", (int(enabled), entry_id))
            if model is not None:
                db.execute("UPDATE chain_entries SET model = ? WHERE id = ?", (model, entry_id))
        return self.get_entry(entry_id)

    def delete_entry(self, entry_id: str) -> None:
        with self._lock, closing(self._connect()) as db, db:
            if db.execute("DELETE FROM chain_entries WHERE id = ?", (entry_id,)).rowcount == 0:
                raise NotFound(f"No chain entry with id '{entry_id}'.")
            self._compact_positions(db)

    def reorder(self, entry_ids: list[str]) -> list[dict]:
        """Sets the whole order at once. entry_ids must name every entry exactly once,
        so a reorder sent from a stale page can't silently drop or duplicate one."""
        with self._lock, closing(self._connect()) as db, db:
            current = {r["id"] for r in db.execute("SELECT id FROM chain_entries")}
            if len(entry_ids) != len(set(entry_ids)) or set(entry_ids) != current:
                raise ValueError("The new order must list every chain entry exactly once.")
            self._write_order(db, entry_ids)
        return self.list_chain()

    def enabled_chain(self) -> list[dict]:
        """The enabled entries, top to bottom, each with its decrypted api_key: what the router is built from.
        An entry whose key can't be decrypted is left out, so a changed
        MDDOAI_KEYS_ENCRYPTION_KEY costs those entries, not the whole service."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT c.id, c.model, k.secret FROM chain_entries c JOIN keys k ON k.id = c.key_id"
                " WHERE c.enabled = 1 ORDER BY c.position"
            ).fetchall()
        chain = []
        for r in rows:
            try:
                chain.append({"id": r["id"], "model": r["model"], "api_key": self._decrypt(r["secret"])})
            except SecretUnreadable:
                print(f"Chain entry {r['id']} ({r['model']}) is skipped: its key can't be decrypted. Replace it in Settings.")
        return chain

    def check_entry(self, key_id: str, model: str) -> None:
        """Raises NotFound or ValueError if this key can't back an entry for this model."""
        with closing(self._connect()) as db:
            _check_provider(db, key_id, model)

    def secret_for(self, key_id: str) -> str:
        """One key's decrypted secret, for checking it. Never sent to a caller."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT secret FROM keys WHERE id = ?", (key_id,)).fetchone()
        if row is None:
            raise NotFound(f"No key with id '{key_id}'.")
        return self._decrypt(row["secret"])

    # First start

    def is_empty(self) -> bool:
        with closing(self._connect()) as db:
            return db.execute("SELECT COUNT(*) FROM keys").fetchone()[0] == 0

    def import_from_env(self, models: list[dict]) -> int:
        """Fills an empty store from the old env-var model list (dicts with
        "name", "model" and "key"), in that list's order. Entries sharing one
        secret share one key. Does nothing if the store already has keys, so it
        is safe to call on every start. Once the store has held keys it never
        imports again, so deleting every key in Settings doesn't bring the
        .env ones back on the next restart. Returns how many entries were added."""
        if self._env_import_done():
            return 0
        if not self.is_empty():
            # A store from before this marker existed, already filled.
            self._mark_env_import_done()
            return 0
        key_ids: dict[str, str] = {}
        added = 0
        for m in models:
            secret = m.get("key")
            if not secret:
                continue
            if secret not in key_ids:
                label = f"{m['name']} (imported from .env)"
                key_ids[secret] = self.add_key(_provider_of(m["model"]), label, secret, added_by="env")["id"]
            self.add_entry(key_ids[secret], m["model"])
            added += 1
        if added:
            self._mark_env_import_done()
        return added

    def _env_import_done(self) -> bool:
        with closing(self._connect()) as db:
            return db.execute("SELECT 1 FROM store_info WHERE name = ?", (_ENV_IMPORT_DONE,)).fetchone() is not None

    def _mark_env_import_done(self) -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO store_info (name, value) VALUES (?, ?)", (_ENV_IMPORT_DONE, _now()))

    # Internals

    def _readable(self, token: bytes) -> bool:
        try:
            self._fernet.decrypt(token)
        except InvalidToken:
            return False
        return True

    def _decrypt(self, token: bytes) -> str:
        try:
            return self._fernet.decrypt(token).decode()
        except InvalidToken as e:
            raise SecretUnreadable(
                "This key was saved under a different MDDOAI_KEYS_ENCRYPTION_KEY, so it can't be read. Replace it under Keys."
            ) from e

    @staticmethod
    def _write_order(db: sqlite3.Connection, ids: list[str]) -> None:
        db.executemany("UPDATE chain_entries SET position = ? WHERE id = ?", [(i, eid) for i, eid in enumerate(ids)])

    def _compact_positions(self, db: sqlite3.Connection) -> None:
        ids = [r["id"] for r in db.execute("SELECT id FROM chain_entries ORDER BY position")]
        self._write_order(db, ids)
