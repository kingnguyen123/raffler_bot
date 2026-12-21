import pytest

from raffler.shared import db, util
from raffler.shared.db import migrate, repo


@pytest.fixture
def conn():
    """A fresh in-memory database with every migration applied."""
    c = db.connect(":memory:")
    migrate.run(c)
    repo.load_settings()
    yield c
    c.close()


@pytest.fixture
def clock(monkeypatch):
    """A fake clock. Tests move time with clock["now"] += 3600."""
    t = {"now": 1_800_000_000}
    monkeypatch.setattr(util, "now", lambda: t["now"])
    return t


@pytest.fixture
def discord_env(conn, clock, monkeypatch):
    """A fake server with #my-orders, #order-queue and #drops set up, and the card layouts registered."""
    import discord

    import fake_discord as fd
    from raffler.buyer import views as buyer_views
    from raffler.shared import cards, perms, runtime
    from raffler.staff import views as staff_views

    guild = fd.FakeGuild()
    env = type("Env", (), {})()
    env.guild = guild
    env.my_orders = fd.FakeChannel(guild, "my-orders")
    env.queue = fd.FakeChannel(guild, "order-queue")
    env.drops = fd.FakeChannel(guild, "drops")
    env.buyer = guild.member(42, "Alex")
    env.staff = guild.member(7, "Kiet")
    for key, ch in (("orders", env.my_orders), ("queue", env.queue), ("drops", env.drops)):
        repo.set_setting(f"ch:{key}", ch.id)
    monkeypatch.setattr(runtime, "client", fd.FakeClient(guild))
    monkeypatch.setattr(cards, "render_order_card", buyer_views.order_view)
    monkeypatch.setattr(cards, "render_queue_card", staff_views.staff_view)
    monkeypatch.setattr(cards, "render_stock_card", buyer_views.stock_view)
    monkeypatch.setattr(discord, "Member", fd.FakeMember)
    monkeypatch.setattr(perms, "is_staff", lambda m: m.id == 7)
    monkeypatch.setattr(perms, "is_admin", lambda m: m.id == 7)
    return env


@pytest.fixture
def manual_login(monkeypatch):
    """Staff press Send login themselves (AUTO_SEND_LOGIN off), like before auto-send existed."""
    from raffler import config
    monkeypatch.setattr(config, "AUTO_SEND_LOGIN", False)
