"""English corrections for everyone in the call, and once per person their level
of English, posted in the group's chat by the bot tab. Someone who says "stop
correcting me" gets no more.

Its own Claude, apart from the one that talks, so replies aren't held up.
"""
import json
import re
import tempfile
import threading

from meeting_claude import _answer, find_claude, stream

MODEL = "sonnet"  # nobody waits for these: better judgement over speed
LEVEL_MODEL = "opus"  # once a person, and it judged more steadily
EVERY = 15  # seconds between checks
MIN_WORDS = 3  # shorter lines aren't worth a check
MAX_EACH = 2  # corrections per person per check: more would be a flood
TIMEOUT = 60
# Words heard from someone before their level is judged: a rough level soon is
# wanted. 60 gave 7 of 8 people the level all their words did, and the eighth
# one lower (2026-12-22 calls); with 400 most had left before they got one.
LEVEL_WORDS = 60
STOP = re.compile(r"\b(?:stop|don't|do not) correct(?:ing)?\b", re.IGNORECASE)
SOMEONE = "Someone"  # said by who knows whom
LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")

PROMPT = f"""\
You help people in a voice call with their spoken English. You get \
lines from a voice call, each as "Name: what they said" ("{SOMEONE}" when it's \
unsure who spoke).

Pick out their mistakes of grammar, word choice, word form or word order, at \
most {MAX_EACH} per person, the most useful first. They want to learn, so \
don't let a mistake pass because it's small or the meaning is clear. Someone \
making a mistake on purpose, to try you out, is corrected too. Lines are cut \
at pauses, so one that stops midway or goes on in the next is not a mistake. \
The text was written down by a machine that mishears: leave a line you can't \
make sense of. Leave what a native speaker could well say in conversation \
("There's people who...", "I've just been building it"), even if it could be put \
better: "they're not bordering one another" for "they don't border one another", or \
a name and then "they" ("my brother, he..."), is fine in speech. Correct only what a \
teacher would clearly mark wrong, and see that your correction is itself fully \
right. Also leave fillers, repeated words, restarts, slang, \
punctuation and spelling. What is right in British or in American English is \
right ("different to").

"level" is the CEFR level ({", ".join(LEVELS)}) at which learners are expected \
to have mastered the point. "mistake" is their own words, just the sentence or \
part with the mistake, without "uh"s and repeats. "correction" is the same words put right, changing as \
little as possible.

Reply with only a JSON array, [] when there is nothing:
[{{"name": "...", "level": "B1", "mistake": "...", "correction": "..."}}]
"""


# After the CEFR's own table for speech and Bannò et al. 2025 (arXiv 2507.10200):
# each aspect by itself, then the average. The quotes come first because without
# them a native speaker came out B2 (2026-12-22 call).
LEVEL_PROMPT = f"""\
You judge how good someone's spoken English is, from what they said in a casual \
voice call. Give each of these a CEFR level ({", ".join(LEVELS)}):
- range: have they the words and structures for what they want to say, or do they \
search, simplify and repeat a few basic patterns?
- accuracy: control of grammar and word choice. C2: no learner's mistakes, even off \
guard. B2: some slips. B1: right in familiar patterns only. A2: basic mistakes throughout.
- fluency: effortless, connected stretches (C1, C2), or short pieces with pauses to \
find words (A2, B1)? The speed is measured: relaxed fluent speakers do about 150 to \
200 words a minute; learners at A2 or B1 often fewer, in short lines.
- interaction: do they ask, react and take turns naturally and idiomatically?
- coherence: do they link ideas naturally into longer sentences?

How to judge:
- It's small talk, so simple topics, short answers and plain words are normal and \
count for nothing against them: judge how well they say it, not how advanced it is. \
Natural idiom, contractions, hedges ("kind of", "I'd have to say") and complex \
sentences made with ease are signs of C1 or C2.
- Native speakers also restart, repeat, say "uh" and "like", and leave sentences \
unfinished. None of that is a mistake.
- A machine wrote it down. It mishears words and cuts lines at pauses, so an odd word \
in otherwise natural speech is its fault, not theirs. A learner's mistakes show a \
pattern: missing articles, wrong tenses or verb forms, wrong word order.
- Use the whole scale. Someone who sounds like a native speaker is C2.

Reply with only JSON: {{"evidence": "the few phrases that decided it", "range": "..", \
"accuracy": "..", "fluency": "..", "interaction": "..", "coherence": ".."}}
"""
ASPECTS = ("range", "accuracy", "fluency", "interaction", "coherence")


def level_input(said) -> str:
    """What Claude judges a level from: `said` is their lines, as (text, seconds)."""
    words = sum(len(text.split()) for text, _ in said)
    seconds = max(1.0, sum(length for _, length in said))
    return "\n".join([f"Speed: {words / seconds * 60:.0f} words a minute. "
                      f"Words per line: {words / len(said):.0f}.", "", *(text for text, _ in said)])


def level_in(answer: str) -> str | None:
    """The average of the aspects' levels, or None if any is missing."""
    try:
        given = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
        marks = [LEVELS.index(given[aspect]) for aspect in ASPECTS]
    except (ValueError, KeyError, TypeError):
        return None
    return LEVELS[int(sum(marks) / len(marks) + 0.5)]


def level_message(name: str, level: str) -> str:
    return (f"Now that I've heard enough words from {name}, I have assessed their "
            f"English level to be around {level}.")


def message(name: str, level: str, mistake: str, correction: str) -> str:
    who = "" if name == SOMEONE else f" ({name})"
    return f"{level} mistake{who}\n❌ {mistake}\n✅ {correction}"


def found(answer: str, names) -> list[tuple[str, str]]:
    """(name, message) for each usable correction in Claude's answer."""
    try:
        items = json.loads(answer[answer.index("["):answer.rindex("]") + 1])
    except ValueError:
        return []
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name, level, mistake, correction = (
            str(item.get(key) or "").strip() for key in ("name", "level", "mistake", "correction"))
        if (name in names and level in LEVELS and mistake and correction and mistake != correction
                and sum(to == name for to, _ in out) < MAX_EACH):
            out.append((name, message(name, level, mistake, correction)))
    return out


class Corrector:
    def __init__(self, post, run=stream, claude=None):
        """`post(text)` puts a message in the group's chat."""
        self.post = post
        self.run = run
        self.claude = claude
        self.unwanted = set()  # names of those who asked it to stop
        self.said = {}  # name -> all their lines as (text, seconds), till their level is judged; then None
        self.lines = []  # (name, text) to check
        self.lock = threading.Lock()
        self.stopped = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self.loop, daemon=True).start()

    # The worker thread
    def hear(self, name: str | None, text: str, seconds: float) -> None:
        """A line in the call, `seconds` long; `name` None when it's unsure who said it."""
        known, name = name is not None, name or SOMEONE
        with self.lock:
            if known and STOP.search(text):
                self.unwanted.add(name)
                self.lines = [line for line in self.lines if line[0] != name]
            if name in self.unwanted or len(text.split()) < MIN_WORDS:
                return
            self.lines.append((name, text))
            if known and self.said.setdefault(name, []) is not None:
                self.said[name].append((text, seconds))

    def stop(self) -> None:
        self.stopped.set()

    # Its own thread
    def loop(self) -> None:
        while not self.stopped.wait(EVERY):
            try:
                self.check()
            except Exception as error:
                print(f"[corrections] {error}", flush=True)

    def ask(self, prompt: str, text: str, model: str = MODEL) -> str:
        args = [self.claude or find_claude(), "-p", "--output-format", "stream-json", "--verbose",
                "--model", model, "--effort", "low", "--system-prompt", prompt,
                "--tools", "", "--strict-mcp-config", "--setting-sources", "project,local"]
        done = self.run(args, input=text, on_line=lambda line: None, timeout=TIMEOUT, cwd=tempfile.gettempdir())
        answer = _answer(done.stdout)
        if answer.get("is_error"):
            raise RuntimeError(answer.get("result"))
        return answer.get("result") or ""

    def check(self) -> None:
        with self.lock:
            lines, self.lines = self.lines, []
            ready = {name: said for name, said in self.said.items()
                     if said and name not in self.unwanted
                     and sum(len(text.split()) for text, _ in said) >= LEVEL_WORDS}
            self.said.update(dict.fromkeys(ready))  # once each
        if lines:
            answer = self.ask(PROMPT, "\n".join(f"{name}: {text}" for name, text in lines))
            for name, text in found(answer, {name for name, _ in lines}):
                if name not in self.unwanted and not self.stopped.is_set():
                    self.post(text)
        for name, said in ready.items():
            level = level_in(self.ask(LEVEL_PROMPT, level_input(said), LEVEL_MODEL))
            if level and not self.stopped.is_set():
                self.post(level_message(name, level))
