"""A game in the call's group chat (Josh, 2027-01-01): the voice bot sends a GIF, whoever types or says
first what it shows wins the round. After three rounds, unless they asked for another number, who won most wins.

Claude only starts and stops it. The rounds and the score are kept here, so nobody
waits for Claude and it can't miscount. Asked for a theme, game_themes.py finds the GIFs;
without one they come from game_gifs.json, which were each looked at beforehand.
"""
import collections
import json
import random
import re
import threading
from pathlib import Path

from game_themes import Round, Theme

ROUNDS, MOST_ROUNDS = 3, 20  # when they ask for no number, and at most
FIRST_AFTER = 5  # seconds from the rules to the first GIF
NEXT_AFTER = 4  # from one round's end to the next GIF
ROUND = 30  # seconds to guess in
NOBODY = 2  # rounds in a row without a right answer, and it ends
GUESS_WORDS = 5  # more than this isn't a guess
SPOKEN_WORDS = 9  # said aloud: "I think it might be an elephant"
FIND_WITHIN = 40  # seconds for a theme's next GIF
TYPING, SPEAKING = "typing", "speaking"  # what counts, when not both
SLIPS_FROM = 5  # letters a word must have for one to be wrong: typing fast makes typos
VOICE_MESSAGE = "(voice message)"  # its transcript follows: made before or after, nobody can tell

WORDS = re.compile(r"[^\W_]+")
# {what it is: {word: [[GIPHY's id, width / height], ...]}}
GIFS = json.loads((Path(__file__).parent / "game_gifs.json").read_text())
# What else is right.
ALSO = {
    "bicycle": ("bike", "cycling", "cycle"), "rabbit": ("bunny", "hare"), "turtle": ("tortoise",), "donut": ("doughnut",),
    "burger": ("hamburger", "cheeseburger"), "pancakes": ("pancake",), "spaghetti": ("pasta", "noodles"),
    "skateboarding": ("skateboard", "skating", "skater"), "surfing": ("surf", "surfer", "surfboard"),
    "swimming": ("swim", "swimmer"), "boxing": ("box", "boxer"), "golf": ("golfing", "golfer"), "monkey": ("ape", "gorilla", "chimp"),
    "horse": ("pony",), "pig": ("piglet",), "duck": ("duckling",), "frog": ("toad",), "snowman": ("snow man",),
    "balloon": ("ballon",), "train": ("railway",), "volcano": ("eruption",), "camel": ("dromedary",),
    "popcorn": ("pop corn",), "butterfly": ("butter fly",), "squirrel": ("chipmunk",), "watermelon": ("water melon",),
    "pineapple": ("ananas",), "piano": ("keyboard",), "tennis": ("tenis",), "candle": ("candles",),
}
ENDINGS = ("", "s", "es")
def score_line(score, end: bool = False) -> str:
    """ "Score: Mia 2" was read as a name with a number in it (2027-01-01)."""
    best = score.most_common()
    points = lambda count: f"{count} point{'' if count == 1 else 's'}"
    if len(best) < 2:
        return "" if not best else f"{best[0][0]} has {points(best[0][1])}." if end else f"That's {points(best[0][1])} so far."
    return f"Score: {', '.join(f'{name} has {count}' for name, count in best)}."


ABOUT_IT = re.compile(r"\b(?:game|play|stop|quit|score|winning)", re.IGNORECASE)  # about the game, not a guess in it


def by_sound(word: str) -> str:
    """`word` with the letters people mix up made one: "elefant" is "elephant", "cruz" nearly "cruise"."""
    for wrong, right in (("ph", "f"), ("ck", "k"), ("c", "k"), ("z", "s"), ("y", "i")):
        word = word.replace(wrong, right)
    return re.sub(r"(.)\1", r"\1", word).removesuffix("e")


def one_slip(typed: str, right: str) -> bool:
    """Whether they differ by at most one letter: missing, too many, wrong or swapped with the next."""
    if len(typed) > len(right):
        typed, right = right, typed
    at = next((i for i, (a, b) in enumerate(zip(typed, right)) if a != b), len(typed))
    if len(typed) < len(right):
        return typed[at:] == right[at + 1:]
    return typed[at + 1:] == right[at + 1:] or typed[at:at + 2] == right[at:at + 2][::-1] and typed[at + 2:] == right[at + 2:]


def is_right(text: str, word: str, also=(), most: int = GUESS_WORDS) -> bool:
    """Whether `text` is `word` or one of `also`: in a sentence of up to `most` words too, in the plural or with a slip."""
    if text.startswith(VOICE_MESSAGE):
        return False
    typed = WORDS.findall(text.lower())
    if not typed or len(text.split()) > most:
        return False
    for right in (" ".join(WORDS.findall(one.lower())) for one in (word, *also)):
        if right and any(f" {right}{end} " in f" {' '.join(typed)} " for end in ENDINGS):
            return True
        # As many words of it as the answer has: "tom cruz" for "tom cruise".
        size, sound = right.count(" ") + 1, by_sound(right)
        parts = (" ".join(typed[i:i + size]) for i in range(len(typed) - size + 1))
        if any(part == sound or len(sound) >= SLIPS_FROM and one_slip(part, sound) for part in map(by_sound, parts)):
            return True
    return False


class GifGame:
    def __init__(self, post, send, gifs=GIFS, wait=None, theme=Theme):
        """`post(text)` puts a message in the group's chat, `send(url, ratio)` a GIF; both
        return whether they could. `wait(seconds)` returns early on a right answer or a stop."""
        self.post, self.send = post, send
        self.gifs = gifs
        self.wake = threading.Event()
        self.wait = wait or self.wake.wait
        self.lock = threading.Lock()
        self.on = False
        self.score = collections.Counter()
        self.answer = None  # the Round that is up
        self.rounds = ROUNDS
        self.by = None  # TYPING or SPEAKING when only that counts
        self.make_theme = theme
        self.theme = None  # a Theme, when the game is about something
        self.had = collections.defaultdict(list)  # {theme: its answers so far}, for the next game about it
        self.thread = None  # the game's
        self.winner = None  # who had it first
        self.left = []  # (what it is, word) still to come: none comes twice before all have

    def start(self, about: str | None = None, by: str | None = None, rounds: int | None = None) -> None:
        """`about`: what the GIFs are to be of; anything, without it. `by`: TYPING or SPEAKING, when only that is to
        count. `rounds`: how many they asked for. A game that is on gives way to one asked for with any of these."""
        about, by = (about or "").strip()[:80], by if by in (TYPING, SPEAKING) else None
        with self.lock:
            if self.thread is not None and not (about or by or rounds):
                return
            before = self.thread
            self.on, self.answer = False, None
            self.thread = threading.Thread(target=self.run, args=(about, by, before, rounds), daemon=True)
            self.thread.start()
        self.wake.set()

    def stop(self) -> None:
        with self.lock:
            self.on, self.answer, self.thread = False, None, None
        self.wake.set()

    # The voice server's threads and the worker's
    def hear(self, name: str | None, text: str, spoken: bool = False) -> bool:
        """`name` typed or said `text`. True when that wins the round."""
        with self.lock:
            if self.answer is None or name is None or self.by == (TYPING if spoken else SPEAKING):
                return False
            if not is_right(text, self.answer.word, self.answer.also, SPOKEN_WORDS if spoken else GUESS_WORDS):
                return False
            self.answer, self.winner = None, name
            self.score[name] += 1
        self.wake.set()
        return True

    def is_guess(self, text: str, spoken: bool = False) -> bool:
        """Whether that is most likely someone guessing, and no talk."""
        return self.on and len(text.split()) <= (SPOKEN_WORDS if spoken else GUESS_WORDS) and not ABOUT_IT.search(text)

    # Its own thread
    def run(self, about: str = "", by: str | None = None, before=None, rounds: int | None = None) -> None:
        if before is not None:
            before.join()
        me = threading.current_thread()
        with self.lock:
            if self.thread is not me:
                return  # stopped, or another was asked for
            self.on, self.answer, self.winner, self.by = True, None, None, by
            self.score.clear()
            self.rounds = min(max(rounds or ROUNDS, 1), MOST_ROUNDS)
            self.wake.clear()
        self.theme = None
        try:
            self.play(about)
        except Exception as error:
            print(f"[game] {error}", flush=True)
        finally:
            if self.theme:
                self.theme.stop()
            with self.lock:
                if self.thread is me:
                    self.on, self.answer, self.thread = False, None, None

    def rules(self, about: str) -> str:
        does = {TYPING: "type", SPEAKING: "say"}.get(self.by, "type or say")
        return (f"🎮 GIF game{': ' + about if about else ''}! I send a GIF, you {does} what it shows. The fastest right "
                f"answer wins the round. {self.rounds} round{'s' if self.rounds > 1 else ''}. Get ready…")

    def play(self, about: str) -> None:
        if not self.post(self.rules(about)):
            return
        kind = self.known(about)
        if about and not kind:
            self.theme = self.make_theme(about, self.had[about.lower()], self.rounds).start()
            first = self.theme.next(FIND_WITHIN)
            if first is None:
                if self.on:
                    self.post("Sorry, I couldn't make a game about that. Ask me for something else!")
                return
        else:
            self.wait(FIRST_AFTER)
            first = self.from_ours(kind)
        up, number, missed = first, 0, 0
        while self.on:
            number += 1
            if not self.show(number, up):
                return
            self.wait(ROUND)
            with self.lock:
                if not self.on:
                    return
                self.answer = None  # too late now
                winner, self.winner = self.winner, None
                self.wake.clear()
            if winner is None:
                missed += 1
                if missed == NOBODY:
                    self.post(f"⏰ It was: {up.word}. I'll stop the game here." + self.final())
                    return
                told = f"⏰ Time's up! It was: {up.word}."
            else:
                missed = 0
                told = f"✅ {winner} got it: {up.word}!"
            if number == self.rounds:
                self.post(f"{told} {self.result()} Ask me to play again!")
                return
            self.post(told + (f" {score_line(self.score)}" if winner else ""))
            self.wait(NEXT_AFTER)
            up = self.theme.next(FIND_WITHIN) if self.theme else self.from_ours(kind)
            if up is None:
                if self.on:
                    self.post("That's all the GIFs I have for this one!" + self.final())
                return

    def result(self) -> str:
        best = self.score.most_common(2)
        if not best:
            return "Nobody won this time."
        if len(best) == 2 and best[0][1] == best[1][1]:
            return f"🤝 It's a draw! {score_line(self.score)}"
        name, wins = best[0]
        return f"🏆 {name} wins the game" + (f"! {score_line(self.score)}" if len(best) == 2 else f" with {wins} point{'' if wins == 1 else 's'}!")

    def final(self) -> str:
        return (f" {score_line(self.score, end=True)}" if self.score else "") + " Ask me when you want to play again!"

    def known(self, about: str) -> str | None:
        """The kind of ours that `about` names ("animals"), if it's one."""
        return next((kind for kind in self.gifs if about.lower() in (kind, kind + "s")), None)

    def from_ours(self, only: str | None) -> Round:
        """One of the GIFs looked at beforehand; no word twice before all have been."""
        def left():
            return [one for one in self.left if only in (None, one[0])]
        if not left():
            self.left = [(kind, word) for kind, words in self.gifs.items() for word in words]
            random.shuffle(self.left)
        kind, word = left()[-1]
        self.left.remove((kind, word))
        gif, ratio = random.choice(self.gifs[kind][word])
        return Round(kind, word, ALSO.get(word, ()), f"https://media.giphy.com/media/{gif}/200.gif", ratio)

    def show(self, number: int, up: Round) -> bool:
        """Sends a round's GIF. False when the game is over."""
        if not (self.on and self.post(f"Round {number}: which {up.kind} is this?") and self.send(up.url, up.ratio)):
            return False
        with self.lock:
            if self.on:
                self.answer = up
                if self.theme:
                    self.had[self.theme.about.lower()].append(up.word)
            return self.on
