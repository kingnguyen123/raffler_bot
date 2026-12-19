"""Start the bot: python -m raffler [--sync]"""
import argparse

from raffler import config, logging_setup
from raffler.bot import run

p = argparse.ArgumentParser(prog="python -m raffler")
p.add_argument("--sync", action="store_true", help="sync slash commands once at start-up")
args = p.parse_args()
config.check()
logging_setup.setup(config.LOG_LEVEL)
run(sync=args.sync)
