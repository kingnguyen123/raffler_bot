"""10 buyers press "Get sign-in code" at the same moment, each for a different account, and Target's
emails reach Gmail at different speeds. Uses the REAL inbox watcher against a fake Gmail.

Time is simulated: every Gmail check moves the clock forward 5 seconds (like the real 5-second checks),
so the 3-minute wait runs instantly.
"""
import asyncio
import threading

import pytest

from helpers import T0, order_in, product
from raffler.buyer import buttons as bb, logic
from raffler.shared import mail_codes
from raffler.shared.db import repo
from test_flows import click
from test_mail_codes import headers

SECONDS_PER_CHECK = 5

# buyer number: seconds after the press when the code email reaches Gmail (None = never)
ARRIVES_AFTER = {0: 0,      # already in Gmail when they press: shown straight away
                 1: 5, 2: 10, 3: 30,          # fast
                 4: 60, 5: 90, 6: 150, 7: 170,  # slow, but inside the 3 minutes
                 8: 200,    # too slow: they're told to tap Resend code
                 9: None}   # never arrives


class SlowGmail:
    """Emails appear only once the clock reaches their arrival time. Counts checks, and how many
    run at the same moment (must be 1: one connection, never two checks at once)."""

    def __init__(self, clock):
        self.clock = clock
        self.mails: dict[int, tuple[int, bytes]] = {}   # uid -> (arrives at, headers)
        self.searches = 0
        self.busy = 0
        self.most_at_once = 0
        self._lock = threading.Lock()

    def add(self, arrives_at: int, raw: bytes) -> None:
        self.mails[len(self.mails) + 1] = (arrives_at, raw)

    def noop(self):
        pass

    def select(self, box, readonly=False):  # no list(): the watcher reads the Inbox only
        assert readonly

    def uid(self, command, *args):
        if command == "SEARCH":
            with self._lock:
                self.busy += 1
                self.most_at_once = max(self.most_at_once, self.busy)
            try:
                self.searches += 1
                self.clock["now"] += SECONDS_PER_CHECK           # time passes between checks
                query = args[1]
                first = int(query.split("UID ")[1].split(":")[0]) if "UID " in query else 0
                arrived = [u for u, (at, _) in self.mails.items() if at <= self.clock["now"] and u >= first]
                return "OK", [" ".join(map(str, sorted(arrived))).encode()]
            finally:
                with self._lock:
                    self.busy -= 1
        wanted = [int(u) for u in args[0].split(",")]
        return "OK", [(f"{u} (UID {u} BODY[HEADER] {{1}}".encode(), self.mails[u][1]) for u in wanted]


@pytest.fixture
def ten_buyers(discord_env, monkeypatch, clock):
    monkeypatch.setattr(logic, "_code_last", {})
    monkeypatch.setattr(logic, "_code_count", {})
    monkeypatch.setattr(bb, "CODE_POLL_SECONDS", 0)
    monkeypatch.setattr(bb, "_code_waiters", {})

    pid = product("Box A", wins=10)
    buyers = []
    for n in range(10):
        member = discord_env.guild.member(1000 + n, f"Buyer{n}")
        code = order_in("login_sent", pid, code=f"SH-LOAD000{n}", user=member.id)
        repo.update_order(code, login_deadline=T0 + 3600)
        (win,) = repo.order_wins(code)
        buyers.append({"n": n, "member": member, "order": code, "email": win.email, "code": f"{n}{n}{n}{n}{n}{n}"})
    assert len({b["email"] for b in buyers}) == 10  # ten different accounts

    gmail = SlowGmail(clock)
    for b in buyers:
        delay = ARRIVES_AFTER[b["n"]]
        if delay is not None:
            arrives = T0 + delay
            gmail.add(arrives, headers(to=f"Hide My Email <{b['email'].lower()}>", code=b["code"], at=arrives - 3))
    watcher = mail_codes.Watcher("imap.example.com", "codes@example.com", "not-a-real-password")
    watcher.conn = gmail
    monkeypatch.setattr(mail_codes, "watcher", watcher)
    yield buyers, gmail
    for task in list(bb._code_waiters.values()):
        task.cancel()


async def test_ten_buyers_at_once_each_get_their_own_code(ten_buyers, clock):
    buyers, gmail = ten_buyers
    presses = [click(b["member"], f"code:{b['order']}") for b in buyers]

    # all ten press at the same moment
    await asyncio.gather(*(bb.h_code(inter, [b["order"]]) for inter, b in zip(presses, buyers)))
    assert gmail.searches == 1, "ten presses at once must share ONE Gmail check"

    # let every background wait finish (found, or gave up after 3 minutes)
    while bb._code_waiters:
        await asyncio.gather(*list(bb._code_waiters.values()), return_exceptions=True)

    other_codes = {b["code"] for b in buyers}
    for inter, b in zip(presses, buyers):
        final = inter.answers[-1][1]["content"]
        expected_code = ARRIVES_AFTER[b["n"]] is not None and ARRIVES_AFTER[b["n"]] < 180
        if expected_code:
            assert b["code"] in final, f"buyer {b['n']} should see their code: {final!r}"
        else:
            assert "No code after 3 minutes" in final and "Resend code" in final, f"buyer {b['n']}: {final!r}"
        leaked = (other_codes - {b["code"]}) & set(final.replace("*", " ").split())
        assert not leaked, f"buyer {b['n']} saw someone else's code {leaked}"
        assert all(kw.get("ephemeral", True) for kind, kw in inter.answers if kind == "followup")  # only they see it

    # buyer 0's code was already there: shown in the first reply, no waiting
    first = presses[0]
    assert [kind for kind, _ in first.answers] == ["defer", "followup"]
    # the slow ones were shown by changing the "No code yet" message, not by a new one
    assert [kind for kind, _ in presses[7].answers] == ["defer", "followup", "followup_edit"]

    assert gmail.most_at_once == 1, "never two Gmail checks at the same moment"
    # ~3 minutes of 5-second checks shared by everyone, not 10 buyers × 36 checks each
    assert gmail.searches <= 3 * 60 // SECONDS_PER_CHECK + 3


async def test_a_buyer_who_asks_again_gets_the_newer_code(ten_buyers, clock):
    """Buyer 9's code never came, so they tapped Resend on Target. The first code then turns up late,
    AFTER the new one: the new one must stay."""
    buyers, gmail = ten_buyers
    b = buyers[9]
    to = f"Hide My Email <{b['email'].lower()}>"
    gmail.add(T0 + 20, headers(to=to, code="999001", at=T0 + 15))   # the resent (newer) code arrives first
    gmail.add(T0 + 40, headers(to=to, code="999000", at=T0 - 100))  # the first (older) code arrives late

    inter = click(b["member"], f"code:{b['order']}")
    await bb.h_code(inter, [b["order"]])
    while bb._code_waiters:
        await asyncio.gather(*list(bb._code_waiters.values()), return_exceptions=True)
    assert "999001" in inter.answers[-1][1]["content"]

    clock["now"] = T0 + 60  # pressing again later still shows the newer one
    await mail_codes.watcher.check_now()
    assert mail_codes.watcher.get([b["email"]], clock["now"]).code == "999001"
