"""Just enough fake Discord to run the real buttons, modals and cards offline.

Every call the bot makes is recorded, so a test can check what a buyer or staff member would see.
"""
import itertools

import discord

_ids = itertools.count(10_000)


class _Resp:
    status, reason = 404, "Not Found"


def not_found() -> discord.NotFound:
    return discord.NotFound(_Resp(), "Unknown")


class FakeMessage:
    def __init__(self, channel, content=None, view=None):
        self.id = next(_ids)
        self.channel, self.content, self.view = channel, content, view
        self.jump_url = f"https://discord.com/channels/1/{channel.id}/{self.id}"

    async def edit(self, view=None, **kw):
        self.view = view
        if "content" in kw:
            self.content = kw["content"]
            self.allowed_mentions = kw.get("allowed_mentions")
        self.channel.edits.append(self)

    async def delete(self):
        self.channel.messages.pop(self.id, None)


class FakeChannel:
    """A text channel or a thread."""

    def __init__(self, guild, name="chan", cid=None, is_thread=False):
        self.id = cid or next(_ids)
        self.guild, self.name, self.is_thread = guild, name, is_thread
        self.messages: dict[int, FakeMessage] = {}
        self.sent: list[FakeMessage] = []
        self.edits: list[FakeMessage] = []
        self.members: list[int] = []
        self.threads: list[FakeChannel] = []
        self.archived = False
        self.mention = f"<#{self.id}>"
        guild.channels[self.id] = self

    async def send(self, content=None, view=None, allowed_mentions=None):
        m = FakeMessage(self, content, view)
        self.messages[m.id] = m
        self.sent.append(m)
        return m

    def get_partial_message(self, mid):
        if mid not in self.messages:
            class _Gone:
                async def edit(self, **kw):
                    raise not_found()

                async def delete(self):
                    raise not_found()
            return _Gone()
        return self.messages[mid]

    async def create_thread(self, name, type=None, invitable=True, auto_archive_duration=None):
        t = FakeChannel(self.guild, name, is_thread=True)
        self.threads.append(t)
        return t

    async def add_user(self, member):
        self.members.append(member.id)

    async def archived_threads(self, private=False, limit=None):
        for t in []:
            yield t

    async def delete(self, reason=None):
        self.guild.channels.pop(self.id, None)

    async def edit(self, **kw):
        """Threads: archived, locked, applied_tags, pinned. Channels: name, topic, ..."""
        for k, v in kw.items():
            setattr(self, k, v)
        self.edit_log = getattr(self, "edit_log", []) + [kw]
        return self


class FakeTag:
    def __init__(self, name, emoji=None):
        self.id, self.name, self.emoji = next(_ids), name, emoji


class FakeForum(FakeChannel):
    """A forum: create_thread makes a post (a thread plus its first message) with tags."""

    def __init__(self, guild, name="forum", tags=()):
        super().__init__(guild, name)
        self.available_tags = [FakeTag(n, e) for n, e in tags]

    def get_tag(self, tag_id):
        return next((t for t in self.available_tags if t.id == tag_id), None)

    async def create_thread(self, name, view=None, applied_tags=(), allowed_mentions=None, content=None, **kw):
        t = FakeChannel(self.guild, name, is_thread=True)
        t.applied_tags, t.locked, t.pinned = list(applied_tags), False, False
        self.threads.append(t)
        m = await t.send(content, view=view)

        class _Made:
            thread, message = t, m
        return _Made()


class FakeMember:
    def __init__(self, guild, uid, name="Buyer"):
        self.id, self.guild, self.display_name = uid, guild, name
        self.mention = f"<@{uid}>"
        self.roles = []


class FakeGuild:
    def __init__(self, gid=1):
        self.id = gid
        self.channels: dict[int, FakeChannel] = {}
        self.members: dict[int, FakeMember] = {}
        self.roles = []
        self.default_role = type("Everyone", (), {"id": gid, "mention": "@everyone"})()

    @property
    def forums(self):
        return [c for c in self.channels.values() if isinstance(c, FakeForum)]

    async def create_forum(self, name, category=None, overwrites=None, topic=None, reason=None, available_tags=()):
        f = FakeForum(self, name, [(t.name, t.emoji) for t in available_tags])
        f.topic, f.overwrites = topic, overwrites
        return f

    def get_channel(self, cid):
        return self.channels.get(cid)

    def get_thread(self, cid):
        ch = self.channels.get(cid)
        return ch if ch is not None and ch.is_thread else None

    async def fetch_channel(self, cid):
        if cid in self.channels:
            return self.channels[cid]
        raise not_found()

    def get_member(self, uid):
        return self.members.get(uid)

    async def fetch_member(self, uid):
        if uid in self.members:
            return self.members[uid]
        raise not_found()

    def member(self, uid, name="Buyer") -> FakeMember:
        self.members[uid] = FakeMember(self, uid, name)
        return self.members[uid]


class FakeClient:
    def __init__(self, guild: FakeGuild):
        self.guild = guild

    def get_guild(self, gid):
        return self.guild

    def get_channel(self, cid):
        return self.guild.get_channel(cid)


class FakeResponse:
    def __init__(self, inter):
        self.inter, self._done = inter, False

    def is_done(self):
        return self._done

    def _answer(self, kind, **kw):
        assert not self._done, f"answered twice ({kind})"
        self._done = True
        self.inter.answers.append((kind, kw))

    async def send_message(self, content=None, view=None, ephemeral=False, **kw):
        self._answer("send", content=content, view=view, ephemeral=ephemeral)

    async def edit_message(self, view=None, **kw):
        self._answer("edit", view=view)
        if self.inter.message is not None:
            self.inter.message.view = view

    async def defer(self, ephemeral=False, thinking=False):
        self._answer("defer", ephemeral=ephemeral)

    async def send_modal(self, modal):
        self._answer("modal", modal=modal)


class FakeFollowup:
    def __init__(self, inter):
        self.inter = inter

    async def send(self, content=None, view=None, ephemeral=False, wait=False, **kw):
        self.inter.answers.append(("followup", {"content": content, "view": view, "ephemeral": ephemeral}))
        return FakeFollowupMessage(self.inter, content)


class FakeFollowupMessage:
    """A followup message (ephemeral ones too) that can be edited later."""

    def __init__(self, inter, content):
        self.inter, self.content = inter, content

    async def edit(self, content=None, **kw):
        self.content = content
        self.inter.answers.append(("followup_edit", {"content": content}))


class FakeInteraction:
    def __init__(self, user, custom_id="", message=None, kind=discord.InteractionType.component):
        self.id = next(_ids)
        self.user, self.guild = user, user.guild
        self.type = kind
        self.data = {"custom_id": custom_id}
        self.message = message
        self.channel_id = message.channel.id if message else None
        self.response = FakeResponse(self)
        self.followup = FakeFollowup(self)
        self.answers: list[tuple[str, dict]] = []

    async def edit_original_response(self, view=None, **kw):
        self.answers.append(("edit_original", {"view": view}))
        if self.message is not None:
            self.message.view = view

    def last(self):
        return self.answers[-1]

    def texts(self) -> str:
        """Every piece of text shown in answers, for simple checks."""
        out = []
        for _, kw in self.answers:
            if kw.get("content"):
                out.append(kw["content"])
            if kw.get("view") is not None:
                out.append(view_text(kw["view"]))
        return "\n".join(out)


def view_text(view) -> str:
    """All the text in a card layout."""
    out = []

    def walk(item):
        if isinstance(item, discord.ui.TextDisplay):
            out.append(item.content)
        elif isinstance(item, discord.ui.Button):
            out.append(f"[{item.label}|{item.custom_id}]")
        for child in getattr(item, "children", []) or []:
            walk(child)
        acc = getattr(item, "accessory", None)
        if acc is not None:
            walk(acc)

    for child in view.children:
        walk(child)
    return "\n".join(out)


def custom_ids(view) -> list[str]:
    """custom_ids of the buttons in a layout (link buttons have none)."""
    ids = [c.split("|")[1].rstrip("]") for c in view_text(view).split("\n") if c.startswith("[") and "|" in c]
    return [i for i in ids if i != "None"]
