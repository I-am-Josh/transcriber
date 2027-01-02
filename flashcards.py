"""Flashcards of people's own mistakes in English (Josh, 2027-01-01).

Each mistake the voice bot corrects, in its private chat with someone or in a call, becomes
a card of theirs. In that private chat they can ask to be tested on them: Claude leads the
test there (direct.py), and what they get right comes back later and later (spaced repetition).
Who has an app that can show them gets a deck instead: one message, which the web app
(features/convose-ai/flashcards.ts there) shows as a card to flip, and their score comes back as one.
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
DECK = re.compile(r"<deck>(.*?)</deck>", re.DOTALL)
# The two messages the web app knows, each also readable as it is. Keep in step with flashcards.ts there.
DECK_SENT = re.compile(r"🧠 \d+ flashcards?\n")
SCORE = re.compile(r"🧠 \d+ of \d+ right\n([✅❌]+)\s*")
LARGEST = 20  # cards in a deck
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


DECKS = """\
Flashcards: when they ask to be tested, for flashcards, or to practise their mistakes ("test me on my English"), you make them a deck. \
The app shows it as one big card at a time, which they flip to see the answer and mark right or wrong themselves.
- First you need their native language. If it isn't given below the "Right now" lines and they haven't said it, ask just that, and make the deck once they answer. \
Whatever language they write in, don't guess it.
- Your message with a deck is a few words, like "Here are 8 cards for you!", never the cards themselves. After </message> add the deck, on one line, valid JSON: \
<deck>{"language": "Spanish", "cards": [{"id": 3, "front": "Estoy de acuerdo contigo.", "back": "I agree with you.", "why": "\\"Agree\\" is a verb: no \\"am\\"."}]}</deck>
- 8 cards, unless they want more or fewer, at most 20. Make them from the listed mistakes, those they got wrong most often first, one for each, and change the sentence a little so \
they learn the pattern, not the words. With too few of those, fill up with mistakes that speakers of their language often make, in sentences \
about what they talk about in this chat, if anything.
- "front": mostly a sentence in their native language, to say in English; now and then their own wrong sentence to repair ("Fix it: I am agree") or one with a gap ("I ___ with you. (agree)"). \
It must never give the answer away. "back": the right English, as people really say it. "why": the reason in a few easy words, in their language if their English is weak; leave it out if there's \
nothing to explain. "id": the number of the listed mistake it's about; leave it out for one you made up.
- In the chat, "🧠 8 flashcards" is a deck you sent, and "🧠 6 of 8 right" with ✅ and ❌ for each card, in order, is how they did. Answer that in one or two short sentences: what to look out \
for in those they missed, or well done. The ones they missed come back sooner by themselves. Make another deck only when they ask for one."""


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
        # [{"id", "wrong", "right", "times": they made it, "step": of AGAIN_AFTER, "due", "missed": in tests}], "deck": the cards of the last
        # deck sent, till its score is in: the id of one of theirs, or [front, back] of one Claude made up}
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
                self.new(known, *card)
            elif again:
                same.update(times=same["times"] + 1, step=0, due=self.clock())
            else:
                return
            self.save()

    def new(self, known: dict, wrong: str, right: str, asked: bool = False) -> None:
        """`asked`: `wrong` is no mistake of theirs but what a card asked, whose answer they didn't know."""
        known["next"] = known.get("next", 0) + 1
        cards = known.setdefault("cards", [])
        cards.append({"id": known["next"], "wrong": wrong, "right": right, "times": 1, "step": 0, "due": self.clock(),
                      "missed": int(asked), **({"asked": True} if asked else {})})
        if len(cards) > MOST:
            cards.remove(max(cards, key=lambda one: (one["step"], -one["id"])))

    def testing(self, person: str | None) -> bool:
        return self.clock() - self.people.get(person or "", {}).get("tested", 0) < ON_FOR

    def language(self, person: str) -> str | None:
        """Their native language in English, once they've said it."""
        with self.lock:
            return self.people.get(person, {}).get("language")

    def about(self, person: str, deck: bool = False) -> str:
        """For whoever writes to them: their language, and the cards to take now. `deck`: they get decks."""
        with self.lock:
            known = self.people.get(person, {})
            cards = list(known.get("cards", ()))
        now = self.clock()
        due = [one for one in cards if one["due"] <= now]
        chosen = sorted(due, key=lambda one: (-(one["times"] + one["missed"]), one["due"]))[:SHOWN]
        lines = [f"Their native language: {known.get('language') or 'not known yet'}."]
        if not deck and self.testing(person):
            lines.append("A test is on: their last message is most likely an answer in it.")
        if chosen:
            lines.append(f"Their mistakes to test them on, {len(due)} due now:")
        elif cards:
            chosen = sorted(cards, key=lambda one: one["due"])[:SHOWN]
            lines.append("They know all their cards for now, and the next are due later. If they want a test anyway:")
        else:
            lines.append("You have no mistakes of theirs yet to test them on.")
        lines += [f"{one['id']}. {'asked:' if one.get('asked') else '❌'} {one['wrong']} ✅ {one['right']}" + (f" (made {one['times']} times)" if one["times"] > 1 else "")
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
            self.answered(known, self.ids(note.get("right")), self.ids(note.get("wrong")))
            if note.get("on") is False:
                known.pop("tested", None)
            else:
                known["tested"] = now
            self.save()

    def answered(self, known: dict, right: list, wrong: list) -> None:
        now = self.clock()
        for one in known.get("cards", ()):
            if one["id"] in wrong:
                one.update(step=0, due=now, missed=one["missed"] + 1)
            elif one["id"] in right:
                one["step"] = min(one["step"] + 1, len(AGAIN_AFTER) - 1)
                one["due"] = now + AGAIN_AFTER[one["step"]] * DAY

    def deck(self, person: str, answer: str) -> str | None:
        """The deck Claude made with its message, as the message to send. None if it made none; ValueError if it can't be read."""
        found = DECK.search(answer)
        if not found:
            return None
        made = json.loads(found[1])
        cards = made.get("cards") if isinstance(made, dict) else None
        if not isinstance(cards, list) or not all(isinstance(one, dict) for one in cards):
            raise ValueError("no cards in it")
        with self.lock:
            theirs = {one["id"] for one in self.people.get(person, {}).get("cards", ())}
        lines, sent = [], []
        for one in cards[:LARGEST]:
            front, back, why = (" ".join(str(one.get(part) or "").split()) for part in ("front", "back", "why"))
            if front and back:
                sent.append(one["id"] if isinstance(one.get("id"), int) and one["id"] in theirs else [front, back])
                lines.append(f"{len(sent)}. {front}\n→ {back}" + (f"\n💡 {why}" if why else ""))
        if not lines:
            raise ValueError("no cards in it")
        with self.lock:
            known = self.people.setdefault(person, {})
            if isinstance(made.get("language"), str) and made["language"].strip():
                known["language"] = " ".join(made["language"].split())[:40]
            known["deck"] = sent
            known.pop("tested", None)
            self.save()
        return "\n\n".join([f"🧠 {len(lines)} flashcard{'s' if len(lines) > 1 else ''}", *lines])

    def score(self, person: str, messages: list[dict]) -> None:
        """Takes in how they did with the last deck, once, when their score of it is among the chat's messages."""
        sent = max((n for n, m in enumerate(messages) if m.get("me") and DECK_SENT.match(str(m.get("text", "")))), default=None)
        if sent is None:
            return
        for message in messages[sent + 1:]:
            found = None if message.get("me") else SCORE.fullmatch(str(message.get("text", "")))
            with self.lock:
                known = self.people.get(person, {})
                deck = known.get("deck")
                if not found or not deck or len(deck) != len(found[1]):
                    continue
                marks = list(zip(deck, found[1]))
                self.answered(known, [one for one, mark in marks if mark == "✅"], [one for one, mark in marks if mark == "❌"])
                for one, mark in marks:
                    if mark == "❌" and isinstance(one, list):  # theirs from now on, so it comes back
                        self.new(known, one[0], one[1], asked=True)
                del known["deck"]
                self.save()

    @staticmethod
    def ids(value) -> list:
        return value if isinstance(value, list) else []
