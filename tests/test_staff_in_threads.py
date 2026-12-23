"""Staff are added to every buyer's private order thread, so it shows in their sidebar."""
import fake_discord as fd
from raffler import config
from raffler.shared import threads
from raffler.shared.db import repo


def staff_role(guild):
    role = type("Role", (), {"id": 900, "name": config.STAFF_ROLE, "mention": "<@&900>"})()
    guild.roles.append(role)
    return role


def staff_notes(thread):
    return [m for m in thread.edits if "<@&900>" in (m.content or "")]


async def test_new_thread_mentions_staff_by_edit_then_deletes_it(discord_env):
    role = staff_role(discord_env.guild)
    thread = await threads.get_or_create_thread(discord_env.buyer)
    (note,) = staff_notes(thread)
    assert note.allowed_mentions.roles == [role]
    assert thread.messages == {}  # the note was deleted
    assert thread.members == [42]


async def test_staff_added_once_per_thread(discord_env):
    staff_role(discord_env.guild)
    thread = await threads.get_or_create_thread(discord_env.buyer)
    await threads.add_staff(thread)
    assert await threads.add_staff_to_all() == 0
    assert len(staff_notes(thread)) == 1


async def test_setup_backfills_old_threads(discord_env):
    staff_role(discord_env.guild)
    old = await discord_env.my_orders.create_thread(name="orders-alex-42")
    other = await discord_env.my_orders.create_thread(name="something-else")
    assert await threads.add_staff_to_all() == 1
    assert len(staff_notes(old)) == 1 and staff_notes(other) == []
    assert repo.get_setting(f"staff_in:{old.id}") == "1"


async def test_no_staff_role_does_nothing(discord_env):
    thread = await threads.get_or_create_thread(discord_env.buyer)
    assert thread.sent == [] and not repo.get_setting(f"staff_in:{thread.id}")
