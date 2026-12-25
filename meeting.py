"""Meeting transcript: ordered lines, with speaker echo removed."""
import re
from bisect import bisect_right
from datetime import datetime
from typing import NamedTuple

import numpy as np

# Speakers pick up each other (Me's mic hears Them's speaker), so the same
# words can show up on both sides. These decide when we call that an echo.
ECHO_MATCH = 0.6  # share of Me's words that must also be in Them's
ECHO_SLACK = 1.5  # seconds of wiggle room on either side when comparing times
# Shorter Me lines are never called an echo: on headphones "Okay." is a reply,
# even when Them's line happens to say "okay" too.
ECHO_MIN_WORDS = 3
# Without System Audio Recording permission the helper still runs but hears
# exact zeros. Real call audio is almost never exact zeros for this long.
SILENCE_WARN_SECONDS = 60


# The speaker label of the meeting helper (Claude Code, invited into the notes).
BOT = "ClaudeBot"
# The one that talks in the call: ElevenLabs or another Claude (see call_bot.py).
CALL_BOT = "Voice bot"
# What the voice tab hears in the call: only the call ClaudeBot gets these lines.
CALL = "Call"
# Josh's name in the Convose call: what the call heard from him is already in
# the notes as Me's.
OWNER = "Josh"


class Line(NamedTuple):
    speaker: str  # "Me", "Them", or BOT (invited into the notes)
    start: float  # Unix time
    end: float
    text: str
    # Who it was, when known: a Them line the call ClaudeBot heard, named by
    # who the call showed speaking ("Eapen"). Shown in place of "Them".
    name: str | None = None


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def overlaps(me: Line, them: Line) -> bool:
    return not (me.start - ECHO_SLACK > them.end or them.start - ECHO_SLACK > me.end)


def is_echo(me: Line, *them: Line) -> bool:
    """True if Me's line looks like Them's voice picked up by the mic. Every
    Them line that overlaps it counts together: on speakers the room's echo
    can join two Them lines into one Me line."""
    mine = _words(me.text)
    if len(mine) < ECHO_MIN_WORDS:
        return False
    theirs = {w for t in them if overlaps(me, t) for w in _words(t.text)}
    return sum(w in theirs for w in mine) / len(mine) >= ECHO_MATCH


# Claude's voice in the call comes back as the other side's. A line is taken
# for it when it starts within this long of Claude's line being written...
CLAUDE_VOICE_WITHIN = 120  # seconds: the voice waits for a quiet moment, then takes a while to say
CLAUDE_VOICE_MATCH = 0.7  # ...and this share of its words are in that line
SHORT_SAID = 2  # words: a Claude line this short...
SHORT_SAID_WITHIN = 2.5  # ...takes a short line starting within these seconds of it
SHORT_ECHO = 6  # words: longer is someone talking (after its "Sure.", say)


def is_claude_voice(line: Line, spoken: list[Line]) -> bool:
    """True if `line` looks like one of the `spoken` Claude lines (or part of
    one: a long line is heard in pieces) coming back from the call."""
    words = _words(line.text)
    for said in spoken:
        # A line of a word or two ("Hum.") comes back garbled ("Itch mm mm"):
        # anything heard while it was being said is taken for it.
        if len(words) <= SHORT_ECHO and len(_words(said.text)) <= SHORT_SAID and (
                said.start - ECHO_SLACK <= line.start <= said.start + SHORT_SAID_WITHIN):
            return True
    if len(words) < ECHO_MIN_WORDS:
        return False
    for said in spoken:
        if not said.start - ECHO_SLACK <= line.start <= said.start + CLAUDE_VOICE_WITHIN:
            continue
        theirs = set(_words(said.text))
        if sum(w in theirs for w in words) / len(words) >= CLAUDE_VOICE_MATCH:
            return True
    return False


def format_line(line: Line, tab: bool = False) -> str:
    """`[14:32] Them: …`, padded with spaces so a plain text file lines up.
    With `tab`, a tab instead, for the window: its font isn't monospaced, so
    spaces can't line the words up there, but a tab stop can."""
    time = datetime.fromtimestamp(line.start).strftime("%H:%M")
    speaker = line.name or line.speaker
    if tab:
        return f"[{time}] {speaker}:\t{line.text}"
    return f"[{time}] {speaker + ':':<5} {line.text}"


def default_file_name(started: datetime) -> str:
    return started.strftime("Meeting %Y-%m-%d %H.%M.txt")


class Transcript:
    """Collects lines. Me lines wait briefly in case Them turns out to be their source."""

    def __init__(self) -> None:
        self.lines: list[Line] = []
        self._held: list[Line] = []  # Me lines not yet safe to show
        self._new: list[tuple[int, Line]] = []

    def _show(self, line: Line) -> None:
        # Insert after equal starts so earlier arrivals stay first.
        i = bisect_right([l.start for l in self.lines], line.start)
        self.lines.insert(i, line)
        self._new.append((i, line))

    def add(self, line: Line) -> None:
        if line.speaker == "Me":
            self._held.append(line)
        else:
            self._show(line)

    def release(self, them_open_since: float | None) -> None:
        """Show held Me lines that no future Them line could still match,
        unless they echo the Them lines around them. Only judged now, when
        every Them line that overlaps them is written down."""
        them = [l for l in self.lines if l.speaker == "Them"]
        keep = []
        for m in self._held:
            if them_open_since is not None and m.end + ECHO_SLACK >= them_open_since:
                keep.append(m)
            elif not is_echo(m, *them):
                self._show(m)
        self._held = keep

    def release_all(self) -> None:
        self.release(None)

    def empty(self) -> bool:
        """No lines at all, shown or held back."""
        return not self.lines and not self._held

    def take_new(self) -> list[tuple[int, Line]]:
        new, self._new = self._new, []
        return new

    def save_text(self, started: datetime, ended: datetime) -> str:
        minutes = round((ended - started).total_seconds() / 60)
        head = f"Meeting — {started:%A} {started.day} {started:%B %Y}, {started:%H:%M}"
        body = "\n".join(format_line(l) for l in self.lines)
        return f"{head}\n\n{body}\n\nEnded {ended:%H:%M} ({minutes} min)\n"


class SilenceWatch:
    """Says once if the other side has been nothing but exact zeros (or
    nothing at all) for the meeting's first SILENCE_WARN_SECONDS, and once
    more if sound turns up after all (notes started before joining the call)."""

    def __init__(self, started: float) -> None:
        self.started = started  # Unix time
        self.heard = False  # any sample that wasn't exactly 0.0
        self.warned = False

    def feed(self, chunk: np.ndarray, now: float) -> str | None:
        """"warn" the first time it's time to warn; "heard" the first time
        there's sound after a warning; else None."""
        if not self.heard and np.any(chunk):
            self.heard = True
            return "heard" if self.warned else None
        return "warn" if self.stale(now) else None

    def stale(self, now: float) -> bool:
        """True the first time it's time to warn; never again after that."""
        if self.warned or self.heard or now - self.started < SILENCE_WARN_SECONDS:
            return False
        self.warned = True
        return True
