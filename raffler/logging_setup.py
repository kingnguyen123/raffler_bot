"""Logging to logs/raffler.log (rotated) and the console.

Every line carries the id of the Discord interaction that caused it, so one
button press can be followed through the log: set it with
`logging_setup.interaction_id.set(str(interaction.id))` at the start of a handler.
"""
import contextvars
import logging
import logging.handlers
import os

interaction_id: contextvars.ContextVar[str] = contextvars.ContextVar("interaction_id", default="-")


class _AddInteraction(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.iid = interaction_id.get()
        return True


def setup(level: str) -> None:
    root = logging.getLogger("raffler")
    if root.handlers:  # already set up; don't add a second copy of every line
        return

    os.makedirs("logs", exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(iid)s] %(message)s")
    file = logging.handlers.RotatingFileHandler("logs/raffler.log", maxBytes=5_000_000,
                                                backupCount=10, encoding="utf-8")
    console = logging.StreamHandler()
    for h in (file, console):
        h.setFormatter(fmt)
        h.addFilter(_AddInteraction())
        root.addHandler(h)

    if level not in logging.getLevelNamesMapping():
        root.setLevel(logging.INFO)
        root.warning("unknown LOG_LEVEL=%s, using INFO", level)
    else:
        root.setLevel(level)
    logging.getLogger("discord").setLevel(logging.WARNING)
