"""A game in the call's group chat (Josh, 2027-01-01): the voice bot sends a GIF, whoever types first
what it shows wins the round, and the first to win three wins.

Claude only starts and stops it. The rounds and the score are kept here, so nobody
waits for Claude and it can't miscount. The GIFs in game_gifs.json were each looked at: of what
a search brings, about one in four doesn't show its word.
"""
import collections
import difflib
import json
import random
import re
import threading
from pathlib import Path

WINS = 3
FIRST_AFTER = 5  # seconds from the rules to the first GIF
NEXT_AFTER = 4  # from one round's end to the next GIF
ROUND = 30  # seconds to guess in
NOBODY = 2  # rounds in a row without a right answer, and it ends
GUESS_WORDS = 5  # more than this isn't a guess
CLOSE = 0.8  # how alike a long word must be: typing fast makes typos
VOICE_MESSAGE = "(voice message)"  # its transcript follows: the game is typing

WORDS = re.compile(r"[^\W_]+")
# {what it is: {word: [[GIPHY's id, width / height], ...]}}
GIFS = json.loads((Path(__file__).parent / "game_gifs.json").read_text())
# What else is right.
ALSO = {
    "bicycle": ("bike", "cycling"), "rabbit": ("bunny", "hare"), "turtle": ("tortoise",), "donut": ("doughnut",),
    "burger": ("hamburger", "cheeseburger"), "pancakes": ("pancake",), "spaghetti": ("pasta", "noodles"),
    "skateboarding": ("skateboard", "skating", "skater"), "surfing": ("surf", "surfer", "surfboard"),
    "swimming": ("swim", "swimmer"), "boxing": ("box", "boxer"), "golf": ("golfing", "golfer"), "monkey": ("ape", "gorilla", "chimp"),
    "horse": ("pony",), "pig": ("piglet",), "duck": ("duckling",), "frog": ("toad",), "snowman": ("snow man",),
    "balloon": ("ballon",), "train": ("railway",), "volcano": ("eruption",), "camel": ("dromedary",),
    "popcorn": ("pop corn",), "butterfly": ("butter fly",), "squirrel": ("chipmunk",), "watermelon": ("water melon",),
    "pineapple": ("ananas",), "piano": ("keyboard",), "tennis": ("tenis",), "candle": ("candles",),
}
ENDINGS = ("", "s", "es")


def is_right(text: str, word: str) -> bool:
    """Whether `text` is `word`, also in a short sentence, in the plural or with a typo."""
    if text.startswith(VOICE_MESSAGE):
        return False
    typed = WORDS.findall(text.lower())
    if not typed or len(text.split()) > GUESS_WORDS:
        return False
    for right in (word, *ALSO.get(word, ())):
        if any(f" {right}{end} " in f" {' '.join(typed)} " for end in ENDINGS):
            return True
    return len(word) >= 6 and any(difflib.SequenceMatcher(None, one, word).ratio() >= CLOSE for one in typed)


class GifGame:
    def __init__(self, post, send, gifs=GIFS, wait=None):
        """`post(text)` puts a message in the group's chat, `send(url, ratio)` a GIF; both
        return whether they could. `wait(seconds)` returns early on a right answer or a stop."""
        self.post, self.send = post, send
        self.gifs = gifs
        self.wake = threading.Event()
        self.wait = wait or self.wake.wait
        self.lock = threading.Lock()
        self.on = False
        self.score = collections.Counter()
        self.answer = None  # the GIF's that is up
        self.winner = None  # who had it first
        self.left = []  # (what it is, word) still to come: none comes twice before all have

    def start(self) -> None:
        with self.lock:
            if self.on:
                return
            self.on, self.answer, self.winner = True, None, None
            self.score.clear()
            self.wake.clear()
        threading.Thread(target=self.run, daemon=True).start()

    def stop(self) -> None:
        with self.lock:
            self.on, self.answer = False, None
        self.wake.set()

    # The voice server's threads
    def hear(self, name: str, text: str) -> bool:
        """Someone typed `text`. True when that wins the round."""
        with self.lock:
            if self.answer is None or not is_right(text, self.answer):
                return False
            self.answer, self.winner = None, name
            self.score[name] += 1
        self.wake.set()
        return True

    def standing(self) -> str:
        return ", ".join(f"{name} {wins}" for name, wins in self.score.most_common())

    # Its own thread
    def run(self) -> None:
        try:
            self.play()
        except Exception as error:
            print(f"[game] {error}", flush=True)
        finally:
            self.stop()

    def play(self) -> None:
        if not self.post(f"🎮 GIF game! I send a GIF, you type what it shows. The fastest right answer wins the "
                         f"round, and the first to win {WINS} wins the game. Get ready…"):
            return
        self.wait(FIRST_AFTER)
        number = missed = 0
        while self.on:
            number += 1
            word = self.next_gif(number)
            if word is None:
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
                    standing = self.standing()
                    self.post(f"⏰ It was: {word}. I'll stop the game here."
                              + (f" Score: {standing}." if standing else "") + " Ask me when you want to play again!")
                    return
                self.post(f"⏰ Time's up! It was: {word}.")
            else:
                missed = 0
                if self.score[winner] == WINS:
                    self.post(f"✅ {word}! 🏆 {winner} wins the game! {self.standing()}. Ask me to play again!")
                    return
                self.post(f"✅ {winner} got it: {word}! {self.standing()}.")
            self.wait(NEXT_AFTER)

    def next_gif(self, number: int) -> str | None:
        """Sends the next round's GIF. Its word, or None when the game is over."""
        if not self.left:
            self.left = [(kind, word) for kind, words in self.gifs.items() for word in words]
            random.shuffle(self.left)
        kind, word = self.left.pop()
        gif, ratio = random.choice(self.gifs[kind][word])
        with self.lock:
            if not self.on:
                return None
        if not (self.post(f"Round {number}: which {kind} is this?")
                and self.send(f"https://media.giphy.com/media/{gif}/200.gif", ratio)):
            return None
        with self.lock:
            if not self.on:
                return None
            self.answer = word
        return word
