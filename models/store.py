"""SQLite persona store.

Fixes over the original:

* the database lived at a stale temporary path from an unrelated project,
  was wiped on reboot, and was unwritable for other users. It now lives under
  ``$FPSPOOF_HOME`` (default ``~/.fp-spoof``);
* ``init_db()`` was called on *every* insert, opening and closing three
  connections per profile;
* there was no unique constraint, so re-running the CLI duplicated every row;
* ``created`` was hardcoded to ``2026-10-01T00:00:00Z``;
* rows came back as anonymous tuples and the persona itself was never stored.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_HOME = Path.home() / ".fp-spoof"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL UNIQUE,
    pool         TEXT NOT NULL DEFAULT 'default',
    browser      TEXT NOT NULL,
    platform     TEXT NOT NULL,
    persona      TEXT NOT NULL,
    entropy_bits REAL NOT NULL,
    score        REAL NOT NULL,
    hits         INTEGER NOT NULL DEFAULT 0,
    created      TEXT NOT NULL,
    updated      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_profiles_pool ON profiles(pool, platform, browser);
"""

BUSY_TIMEOUT_MS = 5000
_BUSY_RETRIES = 4
_BUSY_BACKOFF = 0.05

_lock = threading.RLock()
_connections: Dict[str, sqlite3.Connection] = {}
_initialised: set = set()


def home() -> Path:
    return Path(os.environ.get("FPSPOOF_HOME") or DEFAULT_HOME).expanduser()


def db_path() -> Path:
    override = os.environ.get("FPSPOOF_DB")
    if override:
        return Path(override).expanduser()
    return home() / "pools" / "profiles.db"


def _under_home(path: Path) -> bool:
    try:
        path.resolve().relative_to(home().resolve())
    except (OSError, ValueError):
        return False
    return True


def ensure_private_dir(path: Path) -> None:
    """Create an app-owned directory with owner-only permissions."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def ensure_private_file(path: Path) -> None:
    """Make a state or export file owner-readable only."""
    if not path.is_file():
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def ensure_parent(path: Path) -> None:
    """Create a parent directory and tighten it when it is app-owned."""
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    if _under_home(parent):
        ensure_private_dir(home())
        ensure_private_dir(parent)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_busy(exc: sqlite3.OperationalError) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def _busy_retry(action: Any) -> Any:
    """Run ``action``, waiting out another process's write lock.

    ``busy_timeout`` covers most of this inside SQLite itself. A few windows
    still surface immediately: the exclusive lock a ``journal_mode`` change
    needs, and the schema lock an ``executescript`` takes. Those are the cases
    that used to make the second of two ``fps`` processes fail outright.
    """
    for attempt in range(_BUSY_RETRIES):
        try:
            return action()
        except sqlite3.OperationalError as exc:
            if attempt == _BUSY_RETRIES - 1 or not _is_busy(exc):
                raise
            time.sleep(_BUSY_BACKOFF * (attempt + 1))
    raise AssertionError("unreachable")


def _connect() -> sqlite3.Connection:
    path = db_path()
    key = str(path)
    with _lock:
        conn = _connections.get(key)
        if conn is not None:
            return conn
        if _under_home(path):
            ensure_private_dir(home())
            ensure_private_dir(path.parent)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(key, check_same_thread=False,
                               timeout=BUSY_TIMEOUT_MS / 1000.0)
        conn.row_factory = sqlite3.Row
        # Two `fps` processes may write the same pool. The wait has to be armed
        # *before* the first statement, because switching the journal mode takes
        # an exclusive lock: with the pragma in the old order, the second
        # process got "database is locked" from the WAL switch itself, so the
        # timeout it had just configured never applied to the failure.
        _busy_retry(lambda: conn.execute("PRAGMA busy_timeout=%d" % BUSY_TIMEOUT_MS))
        _busy_retry(lambda: conn.execute("PRAGMA journal_mode=WAL"))
        _busy_retry(lambda: conn.execute("PRAGMA synchronous=NORMAL"))
        for suffix in ("", "-wal", "-shm"):
            ensure_private_file(Path(key + suffix))
        _connections[key] = conn
        return conn


def _write(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> sqlite3.Cursor:
    """Run one write and commit it, retrying while another writer holds the lock."""
    def attempt() -> sqlite3.Cursor:
        try:
            cursor = conn.execute(sql, params)
            conn.commit()
            return cursor
        except sqlite3.OperationalError:
            conn.rollback()
            raise

    return _busy_retry(attempt)


def init_db() -> None:
    """Create the schema once per database file."""
    key = str(db_path())
    with _lock:
        if key in _initialised:
            return
        conn = _connect()
        _busy_retry(lambda: conn.executescript(_SCHEMA))
        _busy_retry(conn.commit)
        _initialised.add(key)


def close() -> None:
    """Close cached connections (tests and CLI shutdown)."""
    with _lock:
        for conn in _connections.values():
            try:
                conn.close()
            except sqlite3.Error:
                pass
        _connections.clear()
        _initialised.clear()


def _encode(persona: Any) -> str:
    if persona is None:
        return "{}"
    if hasattr(persona, "to_dict"):
        persona = persona.to_dict()
    if isinstance(persona, dict):
        return json.dumps(persona, sort_keys=True, default=str)
    return json.dumps({"value": persona}, default=str)


def upsert(
    name: str,
    pool: str = "default",
    browser: str = "chrome",
    platform: str = "windows",
    entropy: float = 0.0,
    fpjs: float = 0.0,
    hits: int = 0,
    persona: Any = None,
) -> str:
    """Insert or replace a profile by name. Returns the profile name."""
    init_db()
    conn = _connect()
    now = _now()
    with _lock:
        _write(
            conn,
            """
            INSERT INTO profiles (name, pool, browser, platform, persona,
                                  entropy_bits, score, hits, created, updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                pool=excluded.pool,
                browser=excluded.browser,
                platform=excluded.platform,
                persona=excluded.persona,
                entropy_bits=excluded.entropy_bits,
                score=excluded.score,
                updated=excluded.updated
            """,
            (name, pool, browser, platform, _encode(persona),
             round(float(entropy), 4), round(float(fpjs), 4), int(hits), now, now),
        )
    return name


def insert(*args: Any, **kwargs: Any) -> str:
    """Backwards-compatible alias for :func:`upsert`."""
    return upsert(*args, **kwargs)


def get(name: str) -> Optional[Dict[str, Any]]:
    init_db()
    conn = _connect()
    with _lock:
        row = conn.execute("SELECT * FROM profiles WHERE name = ?", (name,)).fetchone()
    return _row(row) if row else None


def list_profiles(pool: Optional[str] = None) -> List[Dict[str, Any]]:
    """All profiles, newest last. Safe on an empty database."""
    init_db()
    conn = _connect()
    sql = "SELECT * FROM profiles"
    params: tuple = ()
    if pool:
        sql += " WHERE pool = ?"
        params = (pool,)
    sql += " ORDER BY id"
    with _lock:
        rows = conn.execute(sql, params).fetchall()
    return [_row(row) for row in rows]


def delete(name: str) -> bool:
    init_db()
    conn = _connect()
    with _lock:
        cur = _write(conn, "DELETE FROM profiles WHERE name = ?", (name,))
    return cur.rowcount > 0


def bump_hits(name: str) -> None:
    init_db()
    conn = _connect()
    with _lock:
        _write(
            conn,
            "UPDATE profiles SET hits = hits + 1, updated = ? WHERE name = ?",
            (_now(), name),
        )


def count() -> int:
    init_db()
    conn = _connect()
    with _lock:
        row = conn.execute("SELECT COUNT(*) AS n FROM profiles").fetchone()
    return int(row["n"]) if row else 0


def connection_info() -> Dict[str, Any]:
    """Durability settings of the cached connection, for diagnostics."""
    init_db()
    conn = _connect()
    with _lock:
        return {
            "path": str(db_path()),
            "journal_mode": conn.execute("PRAGMA journal_mode").fetchone()[0],
            "synchronous": int(conn.execute("PRAGMA synchronous").fetchone()[0]),
            "busy_timeout_ms": int(conn.execute("PRAGMA busy_timeout").fetchone()[0]),
        }


def unique_name(prefix: str = "profile") -> str:
    return "%s-%s" % (prefix, uuid.uuid4().hex[:8])


def _row(row: sqlite3.Row) -> Dict[str, Any]:
    out = dict(row)
    try:
        out["persona"] = json.loads(out.get("persona") or "{}")
    except ValueError:
        out["persona"] = {}
    return out
