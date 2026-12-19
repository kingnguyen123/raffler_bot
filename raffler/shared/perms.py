"""Who counts as admin or staff, and the server roles the bot uses."""
import discord

from raffler import config


def is_admin(member) -> bool:
    if member.id in config.ADMIN_IDS:
        return True
    if not isinstance(member, discord.Member):
        return False
    if member.guild.owner_id == member.id:
        return True
    perms = getattr(member, "resolved_permissions", None) or member.guild_permissions
    return perms.administrator or member.guild_permissions.administrator


def is_staff(member) -> bool:
    if is_admin(member):
        return True
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.manage_guild:
        return True
    return any(r.name == config.STAFF_ROLE for r in member.roles)


def staff_role(guild: discord.Guild) -> discord.Role | None:
    return discord.utils.get(guild.roles, name=config.STAFF_ROLE)


def alert_role(guild: discord.Guild) -> discord.Role | None:
    return discord.utils.get(guild.roles, name=config.ALERT_ROLE)
