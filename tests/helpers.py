"""Shared base for the tests: a temporary data folder, a fixed clock, and a way to run commands."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_FOLDER = Path(__file__).resolve().parents[1] / "skills" / "negotiator"
TOOL = TOOL_FOLDER / "mocher.py"
sys.dont_write_bytecode = True
if str(TOOL_FOLDER) not in sys.path:
    sys.path.insert(0, str(TOOL_FOLDER))

from mocher_lib import cli  # noqa: E402

LONG_DASHES = "\u2012\u2013\u2014\u2015"
FULL_SETUP = ("מקום=הכניסה לקניון", "שעות=א-ה 18:00-21:00, ו 9:00-13:00", "תשלום=ביט, מזומן",
              "משלוח=לא", "שבת=כן")


class ToolCase(unittest.TestCase):
    """Runs the tool in this process, against a fresh data folder."""

    now = "2026-12-28 10:00"  # a Monday

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "data"
        saved = {key: os.environ.get(key) for key in ("MOCHER_HOME", "MOCHER_NOW")}
        self.addCleanup(self._restore, saved)
        os.environ["MOCHER_HOME"] = str(self.home)
        self.at(self.now)

    @staticmethod
    def _restore(saved):
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def at(self, moment):
        os.environ["MOCHER_NOW"] = moment

    def text(self, *arguments, code=0, stdin=""):
        """Run a command, check the exit code, return the text for people."""
        actual, output = cli.run(list(arguments), lambda: stdin)
        self.assertEqual(actual, code, output)
        self.assertNotIn("Traceback", output)
        for dash in LONG_DASHES:
            self.assertNotIn(dash, output)
        return output

    def json(self, *arguments, code=0, stdin=""):
        """Run a command with --json at the end and return the object."""
        return json.loads(self.text(*arguments, "--json", code=code, stdin=stdin))

    def full_setup(self, *extra):
        self.text("setup", *(FULL_SETUP + extra))

    def product(self, name="ספה אפורה", price=600, floor=500, state="פורסם"):
        arguments = ["product", "save", name, "--price", str(price), "--state", state]
        if floor is not None:
            arguments += ["--floor", str(floor)]
        self.text(*arguments)
        return name

    def talk(self, product, buyer, kind, **flags):
        extra = [part for key, value in flags.items() for part in ("--" + key, str(value))]
        return self.json("talk", product, buyer, "--kind", kind, *extra)

    def send(self, answer, reply=None):
        """Check and mark a reply as sent, the tool's own draft by default."""
        reply = answer["draft"] if reply is None else reply
        self.json("talk-check", answer["id"], stdin=reply)
        return self.json("talk-sent", answer["id"])

    def offer(self, product, buyer, amount, send=True):
        answer = self.talk(product, buyer, "הצעה", offer=amount)
        if send and answer["draft"]:
            self.send(answer)
        return answer
