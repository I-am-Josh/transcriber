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


LEVEL_PROMPT = f"""\
You judge the level of someone's spoken English from what they said in a voice \
call. The text was written down by a machine that mishears and cuts lines, so \
don't count odd words, fragments, fillers or restarts against them: go by the \
range and control of their grammar and vocabulary. Reply with only the CEFR \
level that fits best: {", ".join(LEVELS)}.
"""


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
        self.said = {}  # name -> all their lines, till their level is judged; then None
        self.lines = []  # (name, text) to check
        self.lock = threading.Lock()
        self.stopped = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self.loop, daemon=True).start()

    # The worker thread
    def hear(self, name: str | None, text: str) -> None:
        """A line in the call; `name` None when it's unsure who said it."""
        known, name = name is not None, name or SOMEONE
        with self.lock:
            if known and STOP.search(text):
                self.unwanted.add(name)
                self.lines = [line for line in self.lines if line[0] != name]
            if name in self.unwanted or len(text.split()) < MIN_WORDS:
                return
            self.lines.append((name, text))
            if known and self.said.setdefault(name, []) is not None:
                self.said[name].append(text)

    def stop(self) -> None:
        self.stopped.set()

    # Its own thread
    def loop(self) -> None:
        while not self.stopped.wait(EVERY):
            try:
                self.check()
            except Exception as error:
                print(f"[corrections] {error}", flush=True)

    def ask(self, prompt: str, text: str) -> str:
        args = [self.claude or find_claude(), "-p", "--output-format", "stream-json", "--verbose",
                "--model", MODEL, "--effort", "low", "--system-prompt", prompt,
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
                     and sum(len(text.split()) for text in said) >= LEVEL_WORDS}
            self.said.update(dict.fromkeys(ready))  # once each
        if lines:
            answer = self.ask(PROMPT, "\n".join(f"{name}: {text}" for name, text in lines))
            for name, text in found(answer, {name for name, _ in lines}):
                if name not in self.unwanted and not self.stopped.is_set():
                    self.post(text)
        for name, said in ready.items():
            level = self.ask(LEVEL_PROMPT, "\n".join(said)).strip().strip(".")
            if level in LEVELS and not self.stopped.is_set():
                self.post(level_message(name, level))
