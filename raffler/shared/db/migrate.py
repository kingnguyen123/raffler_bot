"""Upgrade the database to the newest schema.

Each file in migrations/ is named NNN_name.sql or NNN_name.py and runs once,
in number order, in its own transaction. The number of the last one applied is
kept in the schema_version table. Never edit a migration after it has run on
the live server: add a new one.
"""
import importlib.util
import logging
import re
import sqlite3
import time
from pathlib import Path

log = logging.getLogger("raffler.db")

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_NAME = re.compile(r"^(\d{3})_(\w+)\.(sql|py)$")


class MigrationError(RuntimeError):
    pass


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version(version INTEGER NOT NULL)")
    return conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]


def _files() -> list[tuple[int, str, Path]]:
    found = {}
    for path in MIGRATIONS_DIR.iterdir():
        m = _NAME.match(path.name)
        if not m:
            continue
        n = int(m.group(1))
        if n in found:
            raise MigrationError(f"two migrations numbered {n:03d}: {found[n][2].name} and {path.name}")
        found[n] = (n, m.group(2), path)
    return [found[n] for n in sorted(found)]


def _run_sql(conn: sqlite3.Connection, n: int, path: Path) -> None:
    # executescript commits on its own, so BEGIN/COMMIT have to be inside the script.
    sql = path.read_text(encoding="utf-8")
    conn.executescript(f"BEGIN;\n{sql}\nDELETE FROM schema_version; INSERT INTO schema_version VALUES({n});\nCOMMIT;")


def _run_py(conn: sqlite3.Connection, n: int, path: Path) -> None:
    spec = importlib.util.spec_from_file_location(f"raffler_migration_{n:03d}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    conn.execute("BEGIN IMMEDIATE")
    module.up(conn)
    conn.execute("DELETE FROM schema_version")
    conn.execute("INSERT INTO schema_version VALUES(?)", (n,))
    conn.execute("COMMIT")


def run(conn: sqlite3.Connection) -> int:
    """Apply every migration above the stored version. Returns the new version."""
    version = current_version(conn)
    for n, name, path in _files():
        if n <= version:
            continue
        start = time.perf_counter()
        try:
            (_run_sql if path.suffix == ".sql" else _run_py)(conn, n, path)
        except Exception as e:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            log.exception("migration failed n=%03d name=%s", n, name)
            raise MigrationError(f"migration {path.name} failed: {e}. The database was not changed by it.") from e
        version = n
        log.info("migration applied n=%03d name=%s ms=%d", n, name, (time.perf_counter() - start) * 1000)
    log.info("schema version=%d", version)
    return version
