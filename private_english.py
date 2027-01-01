"""The English of people who write to the voice bot privately: the same corrections
and level as in the group's chat (corrections.py), in their own chat with it.

What it knows of each chat is kept in a file, so a restart doesn't judge anyone anew.
"""
import json
import re
import tempfile
import threading
from pathlib import Path

import corrections
from corrections import LEVEL_AGAIN, LEVEL_WORDS, MIN_WORDS, SOMEONE
from moderation import VOICE_MESSAGE

FILE = Path.home() / "Library" / "Application Support" / "Transcriber" / "private-english.json"
STOP = re.compile(r"\b(?:stop|don't|do not) correct(?:ing)?\b", re.IGNORECASE)
AGAIN = re.compile(r"\bcorrect (?:me|my)\b", re.IGNORECASE)  # unless it's STOP
ASKS_LEVEL = re.compile(r"\blevel\b", re.IGNORECASE)
UNREADABLE = re.compile(r"\(\w+\)")  # "(image)", from the tab: nothing they said

WRITTEN = f"""
These lines are not from a call but from someone's private chat with you: typed, or, after \
"{VOICE_MESSAGE}", said in a voice message that a machine wrote down. What is typed is \
theirs, but typing habits are no mistakes: "u", "gonna", typos, and missing capitals, commas, \
full stops or apostrophes. A message in another language has none. Never put \
"{VOICE_MESSAGE}" in "mistake" or "correction".
"""
PROMPT = corrections.PROMPT + WRITTEN
LEVEL_PROMPT = corrections.LEVEL_PROMPT + f"""
This time the lines are not from a call but from their private chat with you: typed, or, after \
"{VOICE_MESSAGE}", said in a voice message that a machine wrote down. No speed was measured: \
judge fluency by how easily and fully they put things. Short chat messages are normal. Typing \
habits ("u", typos, missing capitals, commas or apostrophes) count for nothing. Only they read \
your answer.
"""


def spoken(text: str) -> str:
    return text.replace(VOICE_MESSAGE, "").strip()


def words(texts) -> int:
    return sum(len(spoken(text).split()) for text in texts)


def counts(text: str) -> bool:
    return len(spoken(text).split()) >= MIN_WORDS and not UNREADABLE.fullmatch(text) and not STOP.search(text)


class PrivateEnglish:
    def __init__(self, ask, file=None):
        """`ask(prompt, text, model)` gives Claude's answer."""
        self.ask = ask
        self.file = Path(file or FILE)
        self.lock = threading.Lock()
        try:
            chats = json.loads(self.file.read_text())
        except (OSError, ValueError):
            chats = {}
        # chat -> {"last": id of the last message seen, "said": what they said till they're judged
        # twice, "level": the first level given, "done": judged twice, "unwanted": asked it to stop}
        self.chats = chats if isinstance(chats, dict) else {}

    def save(self) -> None:
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=self.file.parent, delete=False) as new:
                json.dump(self.chats, new)
            Path(new.name).replace(self.file)
        except OSError as error:
            print(f"[private english] not saved: {error}", flush=True)

    def hear(self, chat: str, messages: list[dict]) -> list[str]:
        """Takes in the chat's latest messages; returns the new ones to check for mistakes."""
        with self.lock:
            known = self.chats.setdefault(chat, {})
            ids = [message.get("id") for message in messages]
            if known.get("last") in ids:
                start = ids.index(known["last"]) + 1
            else:  # the first time, or long ago: only what the bot hasn't answered yet
                start = max((n + 1 for n, message in enumerate(messages) if message.get("me")), default=0)
            new = [str(message.get("text", "")) for message in messages[start:] if not message.get("me")]
            known["last"] = ids[-1]
            for text in new:
                if STOP.search(text):
                    known["unwanted"], known["said"] = True, []
                elif AGAIN.search(text):
                    known["unwanted"] = False
            new = [text for text in new if counts(text)]
            if known.get("unwanted"):
                new = []
            if new and not known.get("done"):
                known["said"] = known.get("said", []) + new
            self.save()
            return new

    def recall(self, chat: str, past: list[str]) -> None:
        """They ask for their level: what they wrote long before it was kept counts too."""
        with self.lock:
            known = self.chats.setdefault(chat, {})
            if known.get("done") or known.get("unwanted") or known.get("level"):
                return
            said = known.get("said", [])
            known["said"] = [text for text in past if counts(text) and text not in said] + said
            self.save()

    def corrections(self, lines: list[str]) -> list[str]:
        answer = self.ask(PROMPT, "\n".join(f"{SOMEONE}: {' '.join(text.split())}" for text in lines), corrections.MODEL)
        return [text for _, text in corrections.found(answer, {SOMEONE})]

    def missing(self, chat: str) -> int | None:
        """How many more words it needs for their next level; None if there'll be none."""
        known = self.chats.get(chat, {})
        if known.get("done") or known.get("unwanted"):
            return None
        return max(0, (LEVEL_AGAIN if known.get("level") else LEVEL_WORDS) - words(known.get("said", [])))

    def about(self, chat: str) -> str:
        """For whoever writes the reply."""
        known, missing = self.chats.get(chat, {}), self.missing(chat)
        if known.get("unwanted"):
            return "They asked you to stop correcting their English, so you don't."
        if known.get("level"):
            return f"Their English level as you last told them: {known['level']}."
        if missing == 0:
            return "Their English level is being worked out and comes by itself in a message right after yours: if they asked for it, just say you're looking at it."
        return f"Their English level comes by itself after about {missing} more words from them."

    def level(self, chat: str) -> dict | None:
        """Judges them: {"text": the message, "points": for their profile, if new}. None if it can't."""
        if self.missing(chat) != 0:
            return None
        with self.lock:
            said = list(self.chats[chat].get("said", []))
        lines = [(text, 0.0) for text in said]
        answer = self.ask(LEVEL_PROMPT, corrections.level_input(lines, speed=False), corrections.LEVEL_MODEL)
        print(f"[private english] level: {answer}", flush=True)
        english = [text for text, _ in corrections.in_english(answer, lines)]
        level = corrections.level_in(answer)
        with self.lock:
            known = self.chats[chat]
            before = known.get("level")
            if words(english) < (LEVEL_AGAIN if before else LEVEL_WORDS) and len(english) < len(said):
                known["said"][:len(said)] = english  # not enough English yet: wait for more
                self.save()
                return None
            if not level or known.get("unwanted"):
                return None
            known["level"] = level
            if before:
                known["done"], known["said"] = True, []
            self.save()
        result = {"text": corrections.level_message(None, level, before) + corrections.level_reasons(answer)}
        if before is None or corrections.points(level) != corrections.points(before):
            result["points"] = corrections.points(level)
        return result
