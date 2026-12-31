"""Flashcards of people's own mistakes in English (Josh, 2027-01-01).

Each mistake the voice bot corrects, in its private chat with someone or in a call, becomes
a card of theirs. In that private chat they can ask to be tested on them: Claude leads the
test there (direct.py), and what they get right comes back later and later (spaced repetition).
Kept on this Mac by the person's id, never by name: two people may have the same one.
"""
import json
import re
import tempfile
import threading
import time
from pathlib import Path

FILE = Path.home() / "Library" / "Application Support" / "Transcriber" / "flashcards.json"
CORRECTION = re.compile(r"❌\s*(.+?)\s*✅\s*(.+)", re.DOTALL)  # as corrections.message() writes one
TEST = re.compile(r"<test>(.*?)</test>", re.DOTALL)
DAY = 24 * 60 * 60
AGAIN_AFTER = (0, 1, 3, 7, 16, 35)  # days, by how often in a row it was right
SHOWN = 15  # to Claude at once
MOST = 300  # kept for each person: the oldest they know best go first
ON_FOR = 30 * 60  # seconds after its last question that a test is still on

HOW = """\
Flashcards: only when they ask to be tested, for flashcards, or to practise their mistakes ("test me on my English"), you test them here, \
one card a message, from the list below the "Right now" lines.
- First you need their native language. If it isn't given there and they haven't said it, ask just that, and start once they answer. Whatever \
language they write in, don't guess it.
- A card: mostly, give the sentence in their native language and have them write it in English; now and then their own wrong sentence \
to repair, or one with a gap. Never show the right English before they have tried. Take those they got wrong most often first, and change the sentence a \
little so they learn the pattern, not the words. With no list, use mistakes that speakers of their language often make, and say \
that you'll use their own once you've corrected some.
- They answer: say in a few words whether it's right. Any natural English for it is right; typos, capitals and punctuation don't count. If it's wrong, show the right \
sentence and the reason in a few easy words, in their language if their English is weak. Then the next card in the same message, on its own line.
- After about 8 cards, or when they want to stop or talk about something else, end it: how many were right, and what to look out for. They can ask for more at any time.
- In a test your messages may be longer than usual, and you do correct their English.
- After </message> of every message that belongs to a test, add one line for the app, which they never see: \
<test>{"on": true, "language": "Spanish", "right": [3], "wrong": []}</test>. "on": false with the last one. "language": in English, once you know it. "right" and "wrong": the \
number of the listed card they have just answered, and nothing for a card you made up."""


def parse(text: str) -> tuple[str, str] | None:
    """(the mistake, how it should be) of a correction the bot wrote."""
    found = CORRECTION.search(text or "")
    return (found[1].strip(), found[2].strip()) if found else None


class Flashcards:
    def __init__(self, file=None, clock=time.time):
        self.file = Path(file or FILE)
        self.clock = clock
        self.lock = threading.Lock()
        try:
            people = json.loads(self.file.read_text())
        except (OSError, ValueError):
            people = {}
        # person's id -> {"language", "tested": when the last card was asked while a test is on, "next": id, "cards":
        # [{"id", "wrong", "right", "times": they made it, "step": of AGAIN_AFTER, "due", "missed": in tests}]}
        self.people = people if isinstance(people, dict) else {}

    def save(self) -> None:
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=self.file.parent, delete=False) as new:
                json.dump(self.people, new, ensure_ascii=False)
            Path(new.name).replace(self.file)
        except OSError as error:
            print(f"[flashcards] not saved: {error}", flush=True)

    def add(self, person: str | None, text: str, again: bool = True) -> None:
        """A correction the bot wrote them. `again`: they made it now; False for one from the chat's past, which may be known."""
        card = parse(text)
        if not person or not card:
            return
        with self.lock:
            known = self.people.setdefault(person, {})
            cards = known.setdefault("cards", [])
            same = next((one for one in cards if one["right"].lower() == card[1].lower()), None)
            if same is None:
                known["next"] = known.get("next", 0) + 1
                cards.append({"id": known["next"], "wrong": card[0], "right": card[1], "times": 1, "step": 0,
                              "due": self.clock(), "missed": 0})
                if len(cards) > MOST:
                    cards.remove(max(cards, key=lambda one: (one["step"], -one["id"])))
            elif again:
                same.update(times=same["times"] + 1, step=0, due=self.clock())
            else:
                return
            self.save()

    def testing(self, person: str | None) -> bool:
        return self.clock() - self.people.get(person or "", {}).get("tested", 0) < ON_FOR

    def about(self, person: str) -> str:
        """For whoever writes to them: their language, and the cards to take now."""
        with self.lock:
            known = self.people.get(person, {})
            cards = list(known.get("cards", ()))
        now = self.clock()
        due = [one for one in cards if one["due"] <= now]
        chosen = sorted(due, key=lambda one: (-(one["times"] + one["missed"]), one["due"]))[:SHOWN]
        lines = [f"Their native language: {known.get('language') or 'not known yet'}."]
        if self.testing(person):
            lines.append("A test is on: their last message is most likely an answer in it.")
        if chosen:
            lines.append(f"Their mistakes to test them on, {len(due)} due now:")
        elif cards:
            chosen = sorted(cards, key=lambda one: one["due"])[:SHOWN]
            lines.append("They know all their cards for now, and the next are due later. If they want a test anyway:")
        else:
            lines.append("You have no mistakes of theirs yet to test them on.")
        lines += [f"{one['id']}. ❌ {one['wrong']} ✅ {one['right']}" + (f" (made {one['times']} times)" if one["times"] > 1 else "")
                  + (f" (wrong in tests {one['missed']} times)" if one["missed"] else "") for one in chosen]
        return "\n".join(lines)

    def take(self, person: str, answer: str) -> None:
        """What Claude noted about the test with its message."""
        found = TEST.search(answer)
        if not found:
            return
        try:
            note = json.loads(found[1])
        except ValueError:
            note = None
        if not isinstance(note, dict):
            print(f"[flashcards] can't read {found[1][:100]!r}", flush=True)
            return
        now = self.clock()
        with self.lock:
            known = self.people.setdefault(person, {})
            language = note.get("language")
            if isinstance(language, str) and language.strip():
                known["language"] = " ".join(language.split())[:40]
            for one in known.get("cards", ()):
                if one["id"] in self.ids(note.get("wrong")):
                    one.update(step=0, due=now, missed=one["missed"] + 1)
                elif one["id"] in self.ids(note.get("right")):
                    one["step"] = min(one["step"] + 1, len(AGAIN_AFTER) - 1)
                    one["due"] = now + AGAIN_AFTER[one["step"]] * DAY
            if note.get("on") is False:
                known.pop("tested", None)
            else:
                known["tested"] = now
            self.save()

    @staticmethod
    def ids(value) -> list:
        return value if isinstance(value, list) else []
