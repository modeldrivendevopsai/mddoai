"""One row per attempt ai-layer makes through a chain entry, success or
failure, kept in the same SQLite file as the keys, for the Settings screen's
usage statistics. Nothing here holds a secret."""
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

# How long the usage is kept: the one place this is set. Older rows are pruned
# on startup, GET /usage takes at most this many days, and asked with no range
# it covers all of them (the Settings screen's "Everything kept"). Engineering
# guess at what is worth keeping.
KEEP_DAYS = 30
# Provider error texts can run to pages; the screen shows one line of it.
MAX_ERROR_LENGTH = 300

RATE_LIMIT, AUTH, OTHER = "rate_limit", "auth", "other"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    time          TEXT NOT NULL,
    entry_id      TEXT NOT NULL,
    model         TEXT NOT NULL,
    ok            INTEGER NOT NULL,
    error_type    TEXT,
    error         TEXT,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS usage_time ON usage (time);
"""


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def error_type_of(exception: Exception | None) -> str:
    # By LiteLLM's exception class, not by its message text, which differs per provider.
    name = type(exception).__name__ if exception is not None else ""
    if name == "RateLimitError":
        return RATE_LIMIT
    if name == "AuthenticationError":
        return AUTH
    return OTHER


class UsageLog:
    def __init__(self, db_path: Path):
        self._db_path = Path(db_path)
        self._lock = threading.Lock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._db_path)) as db:
            db.executescript(_SCHEMA)

    def record(self, entry_id: str, model: str, *, ok: bool, error_type: str | None = None,
               error: str | None = None, input_tokens: int = 0, output_tokens: int = 0,
               latency_ms: int = 0, at: datetime | None = None) -> None:
        row = (
            _iso(at or datetime.now(timezone.utc)), entry_id, model, int(ok), error_type,
            (error or "")[:MAX_ERROR_LENGTH] or None, int(input_tokens or 0), int(output_tokens or 0), int(latency_ms),
        )
        with self._lock, closing(sqlite3.connect(self._db_path)) as db, db:
            db.execute("INSERT INTO usage VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", row)

    def summary(self, hours: int = KEEP_DAYS * 24) -> list[dict]:
        """Per chain entry over the last `hours` (by default all that is
        kept): calls, successes, failures by type, tokens, and the latest
        error. Entries with no calls are left out."""
        since = _iso(datetime.now(timezone.utc) - timedelta(hours=hours))
        with closing(sqlite3.connect(self._db_path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT entry_id, MAX(model) AS model, COUNT(*) AS calls, SUM(ok) AS succeeded,
                          SUM(IFNULL(error_type, '') = 'rate_limit') AS rate_limited, SUM(IFNULL(error_type, '') = 'auth') AS auth_failed,
                          SUM(IFNULL(error_type, '') = 'other') AS other_failed, COALESCE(SUM(input_tokens), 0) AS input_tokens,
                          COALESCE(SUM(output_tokens), 0) AS output_tokens, CAST(AVG(CASE WHEN ok THEN latency_ms END) AS INTEGER) AS avg_latency_ms
                   FROM usage WHERE time >= ? GROUP BY entry_id""",
                (since,),
            ).fetchall()
            last_errors = {
                r["entry_id"]: {"last_error_at": r["time"], "last_error": r["error"]}
                for r in db.execute(
                    """SELECT entry_id, time, error FROM usage u WHERE ok = 0 AND time >= ? AND time =
                       (SELECT MAX(time) FROM usage WHERE entry_id = u.entry_id AND ok = 0)""",
                    (since,),
                )
            }
        return [{**dict(r), **last_errors.get(r["entry_id"], {"last_error_at": None, "last_error": None})} for r in rows]

    def prune(self, keep_days: int = KEEP_DAYS) -> int:
        cutoff = _iso(datetime.now(timezone.utc) - timedelta(days=keep_days))
        with self._lock, closing(sqlite3.connect(self._db_path)) as db, db:
            return db.execute("DELETE FROM usage WHERE time < ?", (cutoff,)).rowcount
