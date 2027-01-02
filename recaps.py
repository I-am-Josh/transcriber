"""After a call with the voice bot, one short private message with what to remember and who to talk with again,
so that people come back for each other, not for it (Josh, 2027-01-03). Put together here, without Claude.
"""
import collections
import json
import re
import threading
import time
from pathlib import Path

from flashcards import parse

FILE = Path.home() / "Library" / "Application Support" / "Transcriber" / "recaps.json"
DAY = 24 * 60 * 60
STAYED = 3 * 60  # seconds in the call, and
SPOKE = 30  # words said there, before someone gets a recap
GONE = 2 * 60  # seconds: till then they may only have lost their connection
TALKED = 10  # words, of someone worth talking with again
TOGETHER = 60  # seconds the two were there at once
CORRECTIONS = 3
# On nearly everyone's profile: no reason to talk with this one.
COMMON = re.compile(r"english|new friends|making friends|friendship|convose|language", re.IGNORECASE)


def likes(interests: str) -> dict[str, str]:
    """The interests in a room note's list, by small letters. "Travel [Travelling, Trips]" is one."""
    names = (one.strip() for one in re.sub(r"\s*\[[^\]]*\]", "", interests or "").split(","))
    return {name.lower(): name for name in names if name and not COMMON.search(name)}


class Recaps:
    def __init__(self, send, file=None, clock=time.time):
        """`send(person, text, link)` writes to someone privately, with the profile of `link` under it, if any.
        Both are ids. False if it can't."""
        self.send, self.clock = send, clock
        self.file = Path(file or FILE)
        self.lock = threading.Lock()
        try:
            sent = json.loads(self.file.read_text())
        except (OSError, ValueError):
            sent = {}
        self.sent = sent if isinstance(sent, dict) else {}  # person -> when they last got one
        self.visits = {}  # name -> [from, until or None while there]
        self.words = collections.Counter()
        self.mistakes = {}  # name -> [(wrong, right), ...]

    def here(self, names) -> None:
        """Who is in the call now."""
        now = self.clock()
        with self.lock:
            for name in names:
                if name in self.visits:
                    self.visits[name][1] = None
                else:
                    self.visits[name] = [now, None]
            for name, visit in self.visits.items():
                if name not in names and visit[1] is None:
                    visit[1] = now

    def hear(self, name: str | None, text: str) -> None:
        if name:
            self.words[name] += len(text.split())

    def corrected(self, name: str, text: str) -> None:
        card = parse(text)
        if card:
            self.mistakes.setdefault(name, []).append(card)

    def partner(self, name: str, ids: dict, interests: dict) -> tuple[str, str | None] | None:
        """Who of the others to talk with again, and what they both like, if anything."""
        came, left = self.visits[name]
        mine, found = likes(interests.get(name, "")), []
        for other, (since, until) in self.visits.items():
            together = min(left, until or left) - max(came, since)
            if other == name or not ids.get(other) or together < TOGETHER or self.words[other] < TALKED:
                continue
            both = [mine[key] for key in likes(interests.get(other, "")) if key in mine]
            found.append((bool(both), self.words[other], other, both[0] if both else None))
        return max(found, key=lambda one: one[:2])[2:] if found else None

    def check(self, ids: dict, interests: dict, unwanted=()) -> None:
        """Sends what is due. `ids`: name -> id, `interests`: name -> as the room note lists them,
        `unwanted`: who wants no corrections."""
        now = self.clock()
        with self.lock:
            over = [name for name, (_, left) in self.visits.items() if left is not None and now - left >= GONE]
            due = []
            for name in over:
                came, left = self.visits[name]
                person = ids.get(name)
                if person and left - came >= STAYED and self.words[name] >= SPOKE and now - self.sent.get(person, 0) >= DAY:
                    due.append((name, person, self.partner(name, ids, interests),
                                [] if name in unwanted else self.mistakes.get(name, [])[-CORRECTIONS:]))
            for name in over:
                # Kept while others who were there with them may still get theirs.
                if now - self.visits[name][1] >= DAY / 24:
                    del self.visits[name]
                    self.words.pop(name, None)
                    self.mistakes.pop(name, None)
        for name, person, partner, mistakes in due:
            if not (partner or mistakes):
                continue
            with self.lock:
                self.sent = {one: at for one, at in self.sent.items() if now - at < DAY} | {person: now}
                self.save()
            self.send(person, message(name, partner, mistakes), ids[partner[0]] if partner else None)

    def save(self) -> None:
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(self.sent))
        except OSError as error:
            print(f"[recap] not saved: {error}", flush=True)


def message(name: str, partner: tuple[str, str | None] | None, mistakes) -> str:
    """Without ❌ and ✅: a message with those is read as one correction (flashcards.py)."""
    lines = [f"Nice talking today, {name}! 👋"]
    if mistakes:
        lines += ["To remember:", *(f"• {right}  (not “{wrong}”)" for wrong, right in mistakes)]
    if partner:
        other, both = partner
        lines.append(f"You and {other} both like {both}. Say hi again:" if both else f"Want to talk with {other} again? Say hi:")
    return "\n".join(lines)
