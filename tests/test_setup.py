"""/setup when a category already holds Discord's maximum of 50 channels (old shop channels)."""
import itertools

from raffler.shared.db import repo
from raffler.staff import setup

_ids = itertools.count(1000)


class Category:
    def __init__(self, name):
        self.id, self.name, self.channels = next(_ids), name, []

    @property
    def text_channels(self):
        return self.channels

    async def edit(self, **kw):
        pass


class Channel:
    def __init__(self, name, category):
        self.id, self.name, self.category = next(_ids), name, category
        category.channels.append(self)

    @property
    def category_id(self):
        return self.category.id

    async def edit(self, category=None, **kw):
        if category is not self.category:
            assert len(category.channels) < 50, "Discord: maximum number of channels in category reached"
            self.category.channels.remove(self)
            category.channels.append(self)
            self.category = category


class Guild:
    def __init__(self):
        self.categories, self.all = [], {}

    def get_channel(self, cid):
        return self.all.get(cid)

    async def create_category(self, name, **kw):
        cat = Category(name)
        self.categories.append(cat)
        self.all[cat.id] = cat
        return cat

    async def create_text_channel(self, name, category, **kw):
        assert len(category.channels) < 50, "Discord: maximum number of channels in category reached"
        ch = Channel(name, category)
        self.all[ch.id] = ch
        return ch


async def test_full_category_gets_a_second_one(conn):
    guild = Guild()
    old = await guild.create_category("🎫 YOUR ORDERS")
    for i in range(50):
        Channel(f"shop-{i}", old)

    ch = await setup.get_or_create_channel(guild, "orders", "🎫┃my-orders", old, {}, "topic")
    assert ch.category is not old and ch.category.name == "🎫 YOUR ORDERS ➕"
    assert repo.get_setting("ch:orders") == str(ch.id) or repo.get_setting("ch:orders") == ch.id

    # running /setup again finds it by its saved id and leaves it where it is
    again = await setup.get_or_create_channel(guild, "orders", "🎫┃my-orders", old, {}, "topic")
    assert again is ch and ch.category.name == "🎫 YOUR ORDERS ➕"
    assert len(guild.categories) == 2


async def test_room_in_category_uses_it(conn):
    guild = Guild()
    cat = await guild.create_category("🎫 YOUR ORDERS")
    ch = await setup.get_or_create_channel(guild, "orders", "🎫┃my-orders", cat, {}, "topic")
    assert ch.category is cat and len(guild.categories) == 1
