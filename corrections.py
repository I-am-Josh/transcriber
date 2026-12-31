"""English corrections for everyone in the call, and twice per person their level
of English, posted in the group's chat by the bot tab and set as the rating of
their English interest on their profile. Someone who asks for that to stop gets
no more in that call, until they ask for it again.

Its own Claude, apart from the one that talks, so replies aren't held up.
"""
import collections
import json
import re
import tempfile
import threading

import bot_name
from meeting_claude import _answer, find_claude, stream
from pictures import numbered

MODEL = "sonnet"  # nobody waits for these: better judgement over speed
LEVEL_MODEL = "opus"  # only twice a person, and it judged more steadily
EVERY = 10  # seconds between checks
MIN_WORDS = 3  # shorter lines aren't worth a check
MAX_EACH = 2  # corrections per person per check: more would be a flood
TIMEOUT = 60
# Words heard from someone before their level is judged, and in all when it's judged
# once more, from all of them. 32 people of the calls to 2026-12-27, against all they
# ever said: 40 words gave 18 the same level and 6 were two or more off, mostly called
# C2 (Josh: the first is often wrong). 80 gave 21 and 2, 120 gave 22 and 1, 160 gave
# 23 and 1. People got to 80 words 2 minutes after their first, to 160 after 4.
LEVEL_WORDS = 80
LEVEL_AGAIN = 160
POINTS = 3  # things to improve shown with a level
# Lines that may say whether someone wants to be corrected: Claude judges those.
# Matching words instead hit once in all calls to 2026-12-27, and wrongly: "how we know
# about our mistake if someone don't correct our mistake".
ABOUT = re.compile(r"correct|mistake|grammar|\bmy english\b|\bfix", re.IGNORECASE)
WISH_LINES = 6  # lines it's shown, that one the last
SOMEONE = "Someone"  # said by who knows whom
LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")


def points(level: str) -> int:
    """`level` on Convose's scale for an interest, 1 to 5: A1 and A2 are both 1."""
    return max(1, LEVELS.index(level))


PROMPT = f"""\
You help people in a voice call with their spoken English. You get lines from a voice \
call, each as "Name: what they said" ("{SOMEONE}" when it's unsure who spoke).

Pick out only what is definitely wrong: broken grammar or a wrong word that no native \
speaker anywhere would say, even in the most casual chat ("he go out", "I didn't went", \
"I am student", "I have twenty five years old", "since three years"). At most {MAX_EACH} \
per person, the plainest first. Most lines have none, and correcting something that is \
fine is far worse than missing a mistake. Someone making such a mistake on purpose, to \
try you out, is corrected too.

Whatever can be heard in colloquial English is fine, though a teacher or a textbook \
would put it otherwise: "suggest us a topic", "suggest some topic", "what's your future \
goals", "there's people who", "they're not bordering one another", "my brother, he...", \
"you coming?", "I don't have any yet". So are matters of style, a missing or extra small \
word that casual speech drops, fillers, repeats, restarts, slang, wordy or formal phrases \
("the right in order to correct you"), and anything right in some variety of English. Lines are cut at pauses, so one that stops midway or goes on in \
the next is not a mistake. A machine that mishears wrote the text down: leave anything \
it may have got wrong. A word that makes no sense in its sentence ("why did you assist so \
much time") is its mistake, not theirs, and so is anything they say they didn't say.

"mistake" is their own words, just the part with the mistake, without "uh"s and repeats. \
"check" says in a few words whether a native speaker could ever say that in casual talk, \
and "native" is then true or false. "correction" is the same words put right, changing \
as little as possible, and must itself be perfectly natural.

Reply with only a JSON array, [] when there is nothing:
[{{"name": "...", "mistake": "...", "check": "...", "native": false, "correction": "..."}}]
"""


# On the 307 such lines of 2026-12-22 to 27, twice: both of the plain requests found, and
# of the rest only four doubtful ones, all by people unhappy about being corrected.
WISH_PROMPT = """\
In a voice call, "Claude", an AI, writes corrections of people's spoken English in the group's chat. \
You get the latest lines of the call, each as "Name: what they said" or "Name (typed): what they wrote". \
A machine wrote the spoken ones down and may mishear.

Say what the person of the last line wants, in that line, for corrections of their own English here:
OFF: they ask Claude not to correct them, or to do it less, or plainly say they don't want to be \
corrected here, in whatever words.
ON: they ask Claude to correct them, or to do so again.
NO: anything else. So when they only talk about corrections, mistakes or English, say what they think of \
being corrected in general or elsewhere, describe or complain about what Claude does, disagree with one \
correction, are unhappy with their English, ask how it works, or speak for others.
OFF stops all their corrections, so when unsure, NO.

Reply with only OFF, ON or NO.
"""


# After the CEFR's own table for speech and Bannò et al. 2025 (arXiv 2507.10200):
# each aspect by itself, then the average. The quotes come first because without
# them a native speaker came out B2 (2026-12-22 call).
LEVEL_PROMPT = f"""\
You judge how good someone's spoken English is, from what they said in a casual \
voice call. Give each of these a CEFR level ({", ".join(LEVELS)}):
- range: have they the words and structures for what they want to say, or do they \
search for words, simplify, or use the wrong one?
- accuracy: control of grammar and word choice. C2: no learner's mistakes, even off \
guard. B2: some slips. B1: right in familiar patterns only. A2: basic mistakes throughout.
- fluency: effortless, connected stretches (C1, C2), or short pieces with pauses to \
find words (A2, B1)? The speed is measured: relaxed fluent speakers do about 150 to \
200 words a minute; learners at A2 or B1 often fewer, in short lines.
- interaction: do they ask, react and take turns naturally and idiomatically?
- coherence: do they link ideas naturally into longer sentences?

First, "not_english": the numbers of the lines that were most likely said in another language. The machine writes any speech down as English, so another language comes out as real words that make no sense together ("My cake on your roof does that. Monsieur. No moths."), often several lines in a row, or as words of that language. A line that makes sense is English, however bad; so is one with a single odd word. Judge only the others.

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
- It writes "a" as "uh", since they sound the same: "have uh conversation" is "have a \
conversation", no missing article.
- Judge what they can do, by their best stretches. One odd phrase among natural ones \
proves nothing: natives say things no textbook would ("suggest us a topic"), and it \
may be misheard.
- Using the same word again is no fault, least of all the words of the topic they're on.
- When they say they were misheard ("I didn't say mistaken"), believe them: what they \
deny saying, and a word that makes no sense there, counts for nothing.
- "native": having quoted the evidence, could this be a native speaker chatting? "yes" \
when the talk flows idiomatically and there is no repeated pattern of learner's \
mistakes; "no" when there is one, or when they get by with simple, careful or stilted \
phrases.

Then, without changing those marks, for the person to read. Use short, easy words that a \
beginner knows, and as few as you can: no grammar terms where an example shows it.
- "good": what they do best, from the aspect you marked highest, 3 to 6 words.
- "improve": for each aspect marked below C2, the one thing that most kept that mark \
down, under 10 words. It must be the real reason for the mark. Where you can, show it with their own words: 'Past tense: "I go \
yesterday" → "I went yesterday"'. Only what they clearly said and got wrong, or a real \
limit such as very short answers: never a word that may be misheard, an accent, or \
"uh". Everyone in the group reads it, so never \
quote or name swearing, health, doctors, partners, dating or other private matters: \
for a mistake made there, give only a correct everyday example ('Past questions: "Where \
did you go?"'). Never that they \
repeat a word, or that correct English could be shorter or simpler ("in order to" is \
fine). Leave out an aspect with nothing clear to say: one good tip beats three weak ones.

Reply with only JSON: {{"not_english": [line numbers], "evidence": "the few phrases that decided it", \
"native": "yes or no", "range": "..", "accuracy": "..", "fluency": "..", "interaction": "..", "coherence": "..", "good": "..", "improve": {{"range": "..", "accuracy": "..", "fluency": "..", "interaction": "..", "coherence": ".."}}}}
"""
# Each aspect of a level, and what it's called in the chat.
ASPECTS = {"range": "Vocabulary", "accuracy": "Grammar", "fluency": "Fluency",
           "interaction": "Conversation", "coherence": "Linking ideas"}


def level_input(said, speed: bool = True) -> str:
    """What Claude judges a level from: `said` is their lines, as (text, seconds).
    No `speed` for what was written."""
    numbered = [f"{n}. {text}" for n, (text, _) in enumerate(said, 1)]
    if not speed:
        return "\n".join(numbered)
    words = words_in(said)
    seconds = max(1.0, sum(length for _, length in said))
    return "\n".join([f"Speed: {words / seconds * 60:.0f} words a minute. "
                      f"Words per line: {words / len(said):.0f}.", "", *numbered])


def in_english(answer: str, said) -> list:
    """`said` without the lines Claude took for another language."""
    try:
        given = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
        other = {int(n) for n in given.get("not_english") or []}
    except (ValueError, TypeError, AttributeError):
        return list(said)
    return [line for n, line in enumerate(said, 1) if n not in other]


def words_in(said) -> int:
    return sum(len(text.split()) for text, _ in said)


def level_in(answer: str) -> str | None:
    """C2 for who could be a native speaker, else the average of the aspects' levels;
    None if any is missing."""
    try:
        given = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
        marks = [LEVELS.index(given[aspect]) for aspect in ASPECTS]
    except (ValueError, KeyError, TypeError):
        return None
    if given.get("native") == "yes":
        return "C2"
    return LEVELS[int(sum(marks) / len(marks) + 0.5)]


def level_reasons(answer: str) -> str:
    """Why they got that level: the mark for each aspect, what they do well, and
    what held the lowest marks down."""
    try:
        given = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
        marks = {aspect: LEVELS.index(given[aspect]) for aspect in ASPECTS}
    except (ValueError, KeyError, TypeError):
        return ""
    good, improve = given.get("good"), given.get("improve")
    praise = f"\n👍 {' '.join(good.split())}" if isinstance(good, str) and good.strip() else ""
    if given.get("native") == "yes":  # the level comes from that, not from the marks
        return "\nYou sound like a native speaker." + praise
    lines = ["\n" + " · ".join(f"{ASPECTS[aspect]} {LEVELS[mark]}" for aspect, mark in marks.items()), praise]
    tips = [(aspect, " ".join(improve[aspect].split())) for aspect in sorted(marks, key=marks.get)
            if isinstance(improve.get(aspect), str) and improve[aspect].strip()] if isinstance(improve, dict) else []
    if tips:
        lines += ["\nTo improve:", *(f"\n• {ASPECTS[aspect]}: {tip}" for aspect, tip in tips[:POINTS])]
    return "".join(lines)


def level_message(name: str | None, level: str, before: str | None = None) -> str:
    """`name` None: to themselves, in a private chat. `before`: the level given at
    LEVEL_WORDS, when this is the second look."""
    if name is None:
        if before is None:
            return f"From our chat, your English level is around {level}."
        now = f"still around {level}" if before == level else f"around {level}, not {before}"
        return f"We've chatted more now: your English level is {now}."
    if before is None:
        return f"From what I've heard, {name}'s English level is around {level}."
    now = f"still around {level}" if before == level else f"around {level}, not {before}"
    return f"I've now heard more from {name}: {now}."


def message(name: str, mistake: str, correction: str) -> str:
    who = "" if name == SOMEONE else f"{name}:\n"
    return f"{who}❌ {mistake}\n✅ {correction}"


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
        name, mistake, correction = (
            str(item.get(key) or "").strip() for key in ("name", "mistake", "correction"))
        # On second thought a native speaker could say it: no mistake.
        if (name in names and item.get("native") is False and mistake and correction and mistake != correction
                and sum(to == name for to, _ in out) < MAX_EACH):
            out.append((name, message(name, mistake, correction)))
    return out


def wish_message(name: str, wanted: bool) -> str:
    if wanted:
        return f"Okay, {name}: I'll correct your English again."
    return f"Okay, {name}: I won't correct your English or tell you your level in this call. Want it back? Just ask me."


def ask_claude(prompt: str, text: str, model: str = MODEL, run=stream, claude=None, images=()) -> str:
    """`images`: as pictures.fetch gives them; `text` calls them (image 1), (image 2)…"""
    args = [claude or find_claude(), "-p", "--output-format", "stream-json", "--verbose",
            "--model", model, "--effort", "low", "--system-prompt", prompt,
            "--tools", "", "--strict-mcp-config", "--setting-sources", "project,local"]
    if images:
        args += ["--input-format", "stream-json"]
        text = json.dumps({"type": "user", "message": {"role": "user", "content": numbered(images, text)}}) + "\n"
    done = run(args, input=text, on_line=lambda line: None, timeout=TIMEOUT, cwd=tempfile.gettempdir())
    answer = _answer(done.stdout)
    if answer.get("is_error"):
        raise RuntimeError(answer.get("result"))
    return answer.get("result") or ""


class Corrector:
    def __init__(self, post, run=stream, claude=None, rate=lambda name, points: None, keep=lambda name, text: None):
        """`post(text)` puts a message in the group's chat; `rate(name, points)`
        sets someone's English on their profile; `keep(name, text)` gets each correction posted."""
        self.post = post
        self.rate = rate
        self.keep = keep
        self.run = run
        self.claude = claude
        self.unwanted = set()  # names of those who asked it to stop
        self.latest = collections.deque(maxlen=WISH_LINES)  # what was said and typed
        self.wishes = []  # (name, lines) that may say whether they want corrections
        self.wish_due = threading.Event()  # there are some, or it stopped
        self.judging = threading.Lock()  # what they want: no mistakes are posted meanwhile
        self.said = {}  # name -> all their lines as (text, seconds), till their level is judged twice; then None
        self.levels = {}  # name -> the first level given
        self.lines = []  # (name, text) to check
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.level_due = threading.Event()  # enough was heard from someone, or it stopped

    def start(self) -> None:
        threading.Thread(target=self.mistakes_loop, daemon=True).start()
        threading.Thread(target=self.levels_loop, daemon=True).start()
        threading.Thread(target=self.wishes_loop, daemon=True).start()

    # The worker thread
    def hear(self, name: str | None, text: str, seconds: float) -> None:
        """A line in the call, `seconds` long; `name` None when it's unsure who said it."""
        known, name = name is not None, name or SOMEONE
        with self.lock:
            if name in self.unwanted or len(text.split()) < MIN_WORDS:
                return
            self.lines.append((name, text))
            if known and self.said.setdefault(name, []) is not None:
                self.said[name].append((text, seconds))
                if words_in(self.said[name]) >= self.words_needed(name):
                    self.level_due.set()

    # The worker thread and the voice server's
    def hear_wish(self, name: str | None, text: str, typed: bool = False) -> None:
        """Any line, said or typed: it may say whether they want to be corrected.
        `name` is who most likely said it: what comes of it is posted with their name."""
        with self.lock:
            self.latest.append(f"{name or SOMEONE}{' (typed)' if typed else ''}: {text}")
            if name and ABOUT.search(text):
                self.wishes.append((name, "\n".join(self.latest)))
                self.wish_due.set()

    def stop(self) -> None:
        self.stopped.set()
        self.level_due.set()
        self.wish_due.set()

    # Its own thread
    def mistakes_loop(self) -> None:
        while not self.stopped.wait(EVERY):
            try:
                self.check_mistakes()
            except Exception as error:
                print(f"[corrections] {error}", flush=True)

    # Its own thread: at once, not behind the mistakes
    def levels_loop(self) -> None:
        while self.level_due.wait() and not self.stopped.is_set():
            self.level_due.clear()
            try:
                self.check_levels()
            except Exception as error:  # their next line tries again
                print(f"[corrections] level: {error}", flush=True)

    # Its own thread: at once, or they're corrected for asking
    def wishes_loop(self) -> None:
        while self.wish_due.wait() and not self.stopped.is_set():
            self.wish_due.clear()
            try:
                self.check_wishes()
            except Exception as error:  # the next check for mistakes tries again
                print(f"[corrections] wish: {error}", flush=True)

    def check_wishes(self) -> None:
        with self.judging:
            while self.wishes and not self.stopped.is_set():
                name, lines = self.wishes[0]
                answer = self.ask(bot_name.called(WISH_PROMPT), lines).strip().rstrip(".").upper()
                self.wishes.pop(0)
                wanted = {"ON": True, "OFF": False}.get(answer)
                if wanted is None or wanted != (name in self.unwanted):
                    continue
                with self.lock:
                    self.unwanted ^= {name}
                    self.lines = [line for line in self.lines if line[0] not in self.unwanted]
                self.post(wish_message(name, wanted))

    def ask(self, prompt: str, text: str, model: str = MODEL) -> str:
        return ask_claude(prompt, text, model, self.run, self.claude)

    def words_needed(self, name: str) -> int:
        return LEVEL_AGAIN if name in self.levels else LEVEL_WORDS

    def check_mistakes(self) -> None:
        self.check_wishes()
        with self.lock:
            lines, self.lines = self.lines, []
        if lines:
            answer = self.ask(PROMPT, "\n".join(f"{name}: {text}" for name, text in lines))
            for name, text in found(answer, {name for name, _ in lines}):
                with self.judging:
                    if name not in self.unwanted and not self.stopped.is_set():
                        self.post(text)
                        self.keep(name, text)

    def check_levels(self) -> None:
        with self.lock:
            ready = {name: said for name, said in self.said.items()
                     if said and name not in self.unwanted
                     and words_in(said) >= self.words_needed(name)}
        for name, said in ready.items():
            count = len(said)  # more may be said meanwhile
            answer = self.ask(LEVEL_PROMPT, level_input(said[:count]), LEVEL_MODEL)
            print(f"[corrections] level of {name}: {answer}", flush=True)
            english = in_english(answer, said[:count])
            if words_in(english) < self.words_needed(name) and len(english) < count:
                with self.lock:  # not enough English yet: wait for more
                    said[:count] = english
                continue
            level = level_in(answer)
            before = self.levels.get(name)
            if before or not level:
                self.said[name] = None  # done; after an error, the next check tries again
            else:
                self.levels[name] = level
            if level and name not in self.unwanted and not self.stopped.is_set():
                self.post(level_message(name, level, before) + level_reasons(answer))
                if before is None or points(level) != points(before):
                    self.rate(name, points(level))
