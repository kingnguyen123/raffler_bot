"""The running Discord client, set by bot.py at start-up, so shared code can look up channels."""
import discord

client: discord.Client | None = None
