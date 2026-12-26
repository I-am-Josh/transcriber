"""Difficult words and phrases said in the call, explained in easy English in the
group's chat. A user's idea (Josh, 2026-12-27).

Its own Claude, like the corrections', so neither the voice nor they wait for it.
"""
import json
import threading

from corrections import EVERY, MIN_WORDS, SOMEONE, ask_claude
from meeting_claude import stream

MOST = 2  # words explained per check: more would be a flood
DIFFICULT = ("C1", "C2")  # their levels
# On two calls of 40 minutes: 8 words each, such as "attention span" and "immersive".
PROMPT = f"""\
You help people who are learning English in a voice call, by explaining the difficult English that \
comes up. You get the latest lines of the call, each as "Name: what they said", under what was \
explained before.

Pick out the words and phrases that someone at level B2 most likely doesn't know: level C1 or C2 on \
the CEFR scale, or rarer, and idioms, phrasal verbs and slang of that difficulty, whose meaning \
their words don't give away. At most {MOST}, the most useful first. Most lines have none, and \
explaining a word that people know is worse than missing one.

Leave out:
- anything a B2 learner knows ("frustrating", "confidence", "recommend", "motivation", "figure \
out").
- names, brands, places, apps, abbreviations, and words of another language.
- anything a machine may have misheard, as one wrote the lines down: a word that makes no sense in \
its sentence wasn't said.
- a word whose meaning was just explained or asked about and answered in the lines.
- swearing and sexual words, and what was explained before, in any form.

"word" is the word or phrase as a dictionary has it ("take something for granted"). "level" is its \
CEFR level: B2, C1 or C2. "definition" is what it means in that line, in short, easy words that an \
A2 learner knows, at most 12 words, without using the word itself.

Reply with only a JSON array, [] when there is nothing:
[{{"word": "...", "level": "...", "definition": "..."}}]
"""


def found(answer: str) -> list[tuple[str, str]]:
    """(word, definition) for each difficult one in Claude's answer."""
    try:
        items = json.loads(answer[answer.index("["):answer.rindex("]") + 1])
    except ValueError:
        return []
    out = []
    for item in items:
        if not isinstance(item, dict) or item.get("level") not in DIFFICULT:
            continue
        word, definition = (" ".join(str(item.get(key) or "").split()) for key in ("word", "definition"))
        if word and definition:
            out.append((word, definition))
    return out


class Definitions:
    def __init__(self, post, run=stream, claude=None):
        """`post(text)` puts a message in the group's chat."""
        self.post = post
        self.run = run
        self.claude = claude
        self.lines = []  # what was said since the last check
        self.explained = []  # words, in small letters
        self.lock = threading.Lock()
        self.stopped = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self.loop, daemon=True).start()

    # The worker thread, and the voice server's for what the voice bot says
    def hear(self, name: str | None, text: str) -> None:
        if len(text.split()) >= MIN_WORDS:
            with self.lock:
                self.lines.append(f"{name or SOMEONE}: {text}")

    def stop(self) -> None:
        self.stopped.set()

    # Its own thread
    def loop(self) -> None:
        while not self.stopped.wait(EVERY):
            try:
                self.check()
            except Exception as error:
                print(f"[definitions] {error}", flush=True)

    def check(self) -> None:
        with self.lock:
            lines, self.lines = self.lines, []
        if not lines:
            return
        before = f"Already explained: {', '.join(self.explained)}\n\n" if self.explained else ""
        answer = ask_claude(PROMPT, before + "\n".join(lines), run=self.run, claude=self.claude)
        new = [(word, definition) for word, definition in found(answer) if word.lower() not in self.explained][:MOST]
        if new and not self.stopped.is_set():
            self.explained += [word.lower() for word, _ in new]
            self.post("\n".join(f"📖 {word}: {definition}" for word, definition in new))
