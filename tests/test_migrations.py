import os
import shutil
import sqlite3

import pytest

import old_schema
from raffler.shared import db
from raffler.shared.db import migrate, repo

TABLES = ("products", "wins", "orders", "order_items", "credits", "shop_channels", "settings")
LIVE_COPY = os.path.join(os.path.dirname(__file__), "..", "dev", "raffler-live-copy.db")


def counts(conn) -> dict[str, int]:
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}


def newest() -> int:
    return migrate._files()[-1][0]


def test_fresh_database_gets_every_migration(conn):
    assert migrate.current_version(conn) == newest()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(TABLES) | {"carts", "events", "schema_version"} <= tables


@pytest.mark.parametrize("with_columns", [True, False])
def test_upgrade_old_database_keeps_data(tmp_path, with_columns):
    path = str(tmp_path / "old.db")
    old_schema.build(path, with_columns)
    before = counts(sqlite3.connect(path))

    c = db.connect(path)
    assert migrate.run(c) == newest()
    before_plus_sellers = {**before, "settings": before["settings"] + 2}  # seller:current and seller:since
    assert counts(c) == before_plus_sellers
    # orders from before sellers existed belong to the first seller
    assert c.execute("SELECT COUNT(*) FROM orders WHERE seller_id IS NULL").fetchone()[0] == 0
    cols = {r[1] for r in c.execute("PRAGMA table_info(orders)")}
    assert {"order_msg_id", "queue_msg_id", "tracking"} <= cols

    # The repo reads the old rows.
    repo.load_settings()
    o = repo.get_order("sh-old00001")
    assert o.status == "paid" and o.user_id == 42 and o.tracking is None
    assert repo.get_credit(42) == 500
    assert repo.get_setting("ch:drops") == "123"

    # Running again changes nothing.
    schema = c.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    assert migrate.run(c) == newest()
    assert c.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall() == schema
    assert counts(c) == before_plus_sellers
    assert c.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 1
    c.close()


def test_version_1_qty_becomes_wins(tmp_path):
    path = str(tmp_path / "v1.db")
    old_schema.build(path)
    raw = sqlite3.connect(path)
    raw.execute("UPDATE products SET qty=3, expires_at=1800009000 WHERE id=2")
    raw.commit()
    raw.close()

    c = db.connect(path)
    migrate.run(c)
    assert c.execute("SELECT qty FROM products WHERE id=2").fetchone()[0] == 0
    manual = c.execute("SELECT COUNT(*) FROM wins WHERE product_id=2 AND source='manual' "
                       "AND status='available' AND expires_at=1800009000").fetchone()[0]
    assert manual == 3
    c.close()


def test_failed_migration_changes_nothing(tmp_path, monkeypatch):
    mig = tmp_path / "migrations"
    mig.mkdir()
    for f in migrate.MIGRATIONS_DIR.iterdir():
        if f.suffix in (".sql", ".py"):
            shutil.copy(f, mig)
    (mig / "999_broken.sql").write_text("CREATE TABLE half_done(x);\nTHIS IS NOT SQL;")
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", mig)

    c = db.connect(":memory:")
    with pytest.raises(migrate.MigrationError):
        migrate.run(c)
    assert migrate.current_version(c) == 6
    assert c.execute("SELECT 1 FROM sqlite_master WHERE name='half_done'").fetchone() is None
    assert not c.in_transaction


def test_wins_by_order_uses_index(conn):
    plan = " ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN SELECT * FROM wins WHERE order_code='X'"))
    assert "USING INDEX wins_order" in plan


@pytest.mark.skipif(not os.path.exists(LIVE_COPY), reason="no dev/raffler-live-copy.db")
def test_live_copy_upgrades(tmp_path):
    path = str(tmp_path / "live.db")
    shutil.copy(LIVE_COPY, path)
    before = counts(sqlite3.connect(path))
    c = db.connect(path)
    migrate.run(c)
    assert counts(c) == before
    repo.load_settings()
    for row in c.execute("SELECT code FROM orders"):
        assert repo.get_order(row[0]) is not None  # every old order reads as a model
    c.close()
