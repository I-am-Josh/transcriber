"""The voice bot in the call: what Claude says there, spoken, and what it posts.

The words are turned into speech on this Mac with Kokoro, a small neural voice
run locally through mlx-audio (free, offline), and handed to a browser tab that
sits in the Convose call as a participant: the bot tab in convose-web-next, opened
with ?bot=1. That tab asks this little local server for the next
item and either speaks it into the call through its made-up microphone ("say")
or posts it in the chat ("post"). Nothing goes out unless such a tab is asking.
The tab also sends what it hears in the call, for the call ClaudeBot.

Or ElevenLabs talks (the default): the tab does that by itself
(convose-web-next's eleven-labs.ts) while the answers to /hear and /log say so, and
nothing is spoken from here; the rest stays the same.
"""
import base64
import itertools
import json
import queue
import re
import select
import socket
import threading
import urllib.parse
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

import numpy as np

import bot_name
import call_events
import group_icon

PORT = 8791  # the bot tab looks here; keep in step with convose-web-next's features/voice-bot/claude-voice.ts
MODEL = "mlx-community/Kokoro-82M-bf16"
LANG = "a"  # American English
VOICES = {"Puck": "am_puck", "Heart": "af_heart"}  # shown name: Kokoro voice
ELEVENLABS = "ElevenLabs"  # talks by itself, through the tab
CHOICES = (ELEVENLABS, *VOICES)  # as in the window's menu
# Who ClaudeBot is talking with: the Convose team (Josh and Eapen) or ordinary
# Convose users. Shown in the notes window's "Talking to" menu; see meeting_claude.py.
AUDIENCES = ("Team", "Users")
DEFAULT_AUDIENCE = "Team"
SETTINGS = Path.home() / "Library" / "Application Support" / "Transcriber" / "claudebot.json"
RATE = 16000  # what the bot tab's microphone takes: 16 kHz mono 16-bit
KOKORO_RATE = 24000
WAIT = 20  # seconds a tab's request waits for something to say
ALIVE_CHECK = 0.5  # seconds between looks at whether the waiting tab is still there
LISTENER_GONE = WAIT + 10  # no request for this long: no tab is listening
MAX_AGE = 15  # seconds an item may wait for the tab before it's too late to say
ROOM_MAX = 4000  # bytes; a room note is a sentence or two
HEAR_MAX = 400_000  # bytes of call audio in one request (over 12 s)
PLAYING = re.compile(r"\[bot\] line (\d+) playing: (.*)", re.DOTALL)
# The tab giving way to someone talking over ClaudeBot (claudeYield.js)
GIVING_WAY = {
    "[bot] someone started talking — pausing": "paused",
    "[bot] quiet again — carrying on": "carried on",
    "[bot] they kept talking — giving the line up": "cut off",
}
GROUP_NAME = "English group"
GROUP_WAIT = 300  # seconds the tab gets to come and open it: the dev server may have to start first
# The tab's log line when Chrome keeps it silent (claude-runtime.ts)
READY = "[bot] ready"  # and when its page has loaded
MOVED = "[bot] left the call for a new group"  # and its line when it has (also claude-runtime.ts)
OPENED = "[bot] opened a group"  # when it was in no call (also claude-runtime.ts)
INVITED = "[bot] joined the call it was invited to"  # by someone's private message (also bot-invite.ts)
NEEDS_CLICK = "[bot] no sound yet: click once in this tab"
DIRECT_MAX = 100_000  # bytes: a private chat's last 30 messages
CARDS_MAX = 2_000_000  # bytes: what someone says for a flashcard, in base64
LOG_MAX = 4000  # bytes; a line of the tab's own log, for Transcriber's
LOCAL = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$")
# "src/bot/elevenLabs.js:108" is better said as "elevenLabs.js".
PATH = re.compile(r"(?:[\w.-]+/)+([\w-]+\.\w+)(?::\d+)?")


# Where it turns to someone: "…will read it. Sarah, want to…". Kokoro runs the
# two together (0.4 s), as if the name belonged to the sentence before.
TURN_TO = re.compile(r"(?<=[.?!])\s+(?=[A-Z]\w*, )")
TURN_GAP = 0.75  # seconds
# A line's first sentence is made and sent first, so it's heard while the rest is
# made (2026-12-25: 0.3 s sooner). One shorter than FIRST_MIN takes the next along:
# there'd be no time to make the rest.
SENTENCE = re.compile(r"(?<!\bMr\.)(?<!\bMs\.)(?<!\bDr\.)(?<!\bMrs\.)(?<=[.?!])\s+(?=[A-Z])")
FIRST_MIN = 12  # characters
SENTENCE_GAP = 0.4  # seconds of quiet, as Kokoro leaves between two sentences
# Kokoro rushes through commas ("That could be, Josh."): 0 to 60 ms of quiet.
# This much more is put in at each.
COMMA_GAP = 0.18  # seconds


# A name typed in capitals ("AZZEDDIN") was read out letter by letter. Up to
# three letters may be initials, and with no vowel ("HTTPS") it can't be a word.
# The three named are said right only in capitals.
CAPITALS = re.compile(r"\b(?!(?:IELTS|UEFA|ASMR)\b)(?=[A-Z]*[AEIOUY])[A-Z]{4,}\b")


# Kokoro's voice doesn't rise at a "?": "Want to try it?" sounded like a statement.
# The prompt asks for whole questions (meeting_claude.py); this one still slips by.
WANT = re.compile(r"(^|[.?!,]\s+)(want)\b(?=[^.?!]*\?)", re.IGNORECASE)


def speakable(text: str) -> str:
    text = WANT.sub(lambda m: m[1] + ("Do" if m[2][0] == "W" else "do") + " you want", text)
    return CAPITALS.sub(lambda name: name[0].capitalize(), PATH.sub(r"\1", text))


def first_and_rest(text: str) -> tuple[str, str]:
    """`text` cut after its first sentence; the rest is "" when there's only that."""
    for cut in SENTENCE.finditer(text):
        if cut.start() >= FIRST_MIN:
            return text[:cut.start()], text[cut.end():]
    return text, ""


def trimmed(pcm: bytes, start: bool) -> bytes:
    """Speech for the tab without the quiet at its start, or at its end."""
    audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16)
    loud = np.flatnonzero(np.abs(audio.astype(np.int32)) > 330)
    if not len(loud):
        return pcm
    soft = RATE // 20  # 50 ms kept: a word's soft start or end
    return (audio[max(0, loud[0] - soft):] if start else audio[:loud[-1] + soft]).tobytes()


def with_gap(before: np.ndarray, after: np.ndarray) -> np.ndarray:
    """`after` following `before` (24 kHz) with TURN_GAP of quiet between."""
    ends, starts = np.flatnonzero(np.abs(before) > 0.01), np.flatnonzero(np.abs(after) > 0.01)
    if not len(ends) or not len(starts):
        return np.concatenate([before, after])
    soft = KOKORO_RATE // 20  # 50 ms kept: a word's soft start or end
    gap = np.zeros(int(TURN_GAP * KOKORO_RATE) - 2 * soft, np.float32)
    return np.concatenate([before[:ends[-1] + soft], gap, after[max(0, starts[0] - soft):]])


def with_comma_gaps(audio: np.ndarray, tokens) -> np.ndarray:
    """`audio` (24 kHz) with COMMA_GAP of quiet more at each comma. `tokens`:
    Kokoro's words and marks, with when each is said."""
    frame = KOKORO_RATE // 100
    fade = np.linspace(0, 1, 2 * frame, dtype=np.float32)
    parts, done = [], 0
    for mark, word in zip(tokens, tokens[1:]):
        if mark.text not in (",", ";", ":") or mark.start_ts is None or word.start_ts is None:
            continue
        # The times are rough: cut where it's quietest around them.
        first = max(done + 2 * frame, int((mark.start_ts - 0.05) * KOKORO_RATE))
        last = min(len(audio) - 3 * frame, int((word.start_ts + 0.05) * KOKORO_RATE))
        if last <= first:
            continue
        cut = min(range(first, last, frame), key=lambda at: np.abs(audio[at:at + frame]).mean())
        before, after = audio[done:cut].copy(), audio[cut:]
        before[-len(fade):] *= fade[::-1]
        audio = np.concatenate([audio[:cut], after[:len(fade)] * fade, after[len(fade):]])
        parts += [before, np.zeros(int(COMMA_GAP * KOKORO_RATE), np.float32)]
        done = cut
    return np.concatenate([*parts, audio[done:]])


def resample_24k_to_16k(pcm: np.ndarray) -> np.ndarray:
    """Kokoro's 24 kHz samples at the tab's 16 kHz."""
    count = round(len(pcm) * RATE / KOKORO_RATE)
    times = np.arange(count) * (KOKORO_RATE / RATE)
    return np.interp(times, np.arange(len(pcm)), pcm.astype(np.float32)).round().astype(np.int16)


def powered_by(name: str) -> str:
    """A voice as the menu and the log show it: with who does what."""
    if name == ELEVENLABS:
        return "ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat"
    return f"{name} voice · Claude decides what to say and does the chat (spoken by Kokoro on this Mac)"


class Kokoro:
    """The neural voice. Loading takes seconds, so it's done once and kept."""

    def __init__(self):
        self.model = None
        self.lock = threading.Lock()

    def load(self):
        with self.lock:
            if self.model is None:
                from mlx_audio.tts.utils import load

                model = load(MODEL)
                # The first line also sets up the English pipeline (seconds): do it now.
                for _ in model.generate(text="Hi.", voice="am_puck", lang_code=LANG):
                    pass
                self.model = model
            return self.model

    def __call__(self, text: str, voice: str) -> bytes:
        """`text` in `voice` as 16 kHz mono 16-bit PCM."""
        import mlx.core as mx

        model = self.load()
        audio = np.zeros(0, np.float32)
        for thought in TURN_TO.split(speakable(text)):
            # What model.generate() runs, but it leaves out when each word is said.
            made = [with_comma_gaps(np.array(result.audio[0].astype(mx.float32)), result.tokens or [])
                    for result in model._get_pipeline(LANG)(thought, voice=voice)]
            if made:
                audio = with_gap(audio, np.concatenate(made))
        pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
        return resample_24k_to_16k(pcm).tobytes()


class SpeechDetector:
    """How likely the call audio the tab just sent is someone talking (0 to 1),
    from Silero VAD: the tab gives way only for speech, not for a cough, a
    click, hum or fan noise. Called with 16 kHz float32 batches; runs whole
    512-sample windows, keeps the rest for the next batch, and returns the
    highest window's chance (None before a whole window)."""

    WINDOW = 512  # samples: what Silero takes at 16 kHz

    def __init__(self, model=None):
        self.model = model  # window -> probability; Silero, loaded on first use
        self.rest = np.zeros(0, np.float32)
        self.lock = threading.Lock()

    def _silero(self):
        import torch
        from silero_vad import load_silero_vad
        torch.set_num_threads(1)
        silero = load_silero_vad()
        return lambda window: silero(torch.from_numpy(window), RATE).item()

    def __call__(self, pcm: np.ndarray) -> float | None:
        with self.lock:
            if self.model is None:
                self.model = self._silero()
            audio = np.concatenate([self.rest, np.asarray(pcm, np.float32)])
            whole = len(audio) // self.WINDOW * self.WINDOW
            self.rest = audio[whole:]
            chances = [self.model(audio[i:i + self.WINDOW]) for i in range(0, whole, self.WINDOW)]
            return max(chances) if chances else None


class LineSpeech:
    """Seconds of speech in a line cut from the call, from Silero VAD. Lines
    are cut by loudness, and Parakeet makes words of any noise: a thud, a
    breath or a hum came out as "Mm-hmm.", "Mm." or "Yeah.", as sure of itself
    as with real ones."""

    def __init__(self):
        self.model = None

    def load(self):
        """Takes a second: done as the call starts, not on someone's first line."""
        import torch
        from silero_vad import load_silero_vad
        torch.set_num_threads(1)
        self.model = load_silero_vad()

    def __call__(self, audio: np.ndarray) -> float:
        import torch
        if self.model is None:
            self.load()
        size = SpeechDetector.WINDOW
        self.model.reset_states()
        chances = [self.model(torch.from_numpy(audio[i:i + size]), RATE).item()
                   for i in range(0, len(audio) - size + 1, size)]
        return sum(chance >= 0.5 for chance in chances) * size / RATE


class TurnEnd:
    """How likely someone has finished what they were saying (0 to 1), by how it
    sounds: Smart Turn, on this Mac, in about 10 ms. None till it has loaded."""

    MODEL = "mlx-community/smart-turn-v3"

    def __init__(self):
        self.model = None

    def load(self):
        try:
            from mlx_audio.vad import load
            model = load(self.MODEL)
            model.predict_endpoint(np.zeros(RATE, np.float32))  # the first takes a second
            self.model = model
        except Exception as error:  # then a fixed pause ends each line
            print(f"[call] couldn't load the end-of-turn check: {error}", flush=True)

    def __call__(self, audio: np.ndarray) -> float | None:
        if self.model is None:
            return None
        try:
            return self.model.predict_endpoint(audio).probability
        except Exception as error:
            print(f"[call] end-of-turn check failed: {error}", flush=True)
            return None


def speaking_in(query: str) -> frozenset | None:
    """The names in `speaking=["Josh"]`, or None when it doesn't say."""
    try:
        names = json.loads(urllib.parse.parse_qs(query)["speaking"][0])
    except (KeyError, ValueError):
        return None
    return frozenset(str(name) for name in names) if isinstance(names, list) else None


def levels_in(query: str) -> dict[str, float] | None:
    """How loud each person is, in `levels={"Josh": 0.1}`, or None when it doesn't say."""
    try:
        levels = json.loads(urllib.parse.parse_qs(query)["levels"][0])
        return {str(name): float(level) for name, level in levels.items()}
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


class Voice:
    def __init__(self, synthesize=None, clock=time.time, settings=SETTINGS):
        self.synthesize = synthesize if synthesize is not None else Kokoro()
        self.clock = clock
        self.settings = Path(settings)
        self.voice_name = self.saved_voice()
        self.auto_groups = self.saved().get("auto_groups") is not False  # it opens groups by itself
        self.audience = self.saved_audience()
        bot_name.use(self.saved().get("name"))  # till the tab says it
        self.face = self.saved().get("face") is True  # its camera shows its face in calls
        self.in_call = False  # it was started: dictate.py says so
        self.work = queue.Queue()  # items said but not yet made into audio
        self.speech = queue.Queue()  # items ready for the tab
        self.ids = itertools.count(1)
        self.last_id = 0  # the newest item's
        self.withdrawn = 0  # items up to this id must not be played any more; the tab hears it with each /hear
        self.hums = 0  # how often its name was heard: the tab hums at once, so they know it heard
        self.generation = 0  # goes up when Claude is dismissed; older items are dropped
        self.last_asked = 0.0  # when a tab last asked for something to say
        self.server = None
        # Called with each room note the tab sends (who is in the call, who
        # is speaking, their interests): set by dictate.py. From the server's threads.
        self.on_room = None
        # Called with (name, text, message id, what they typed before) for what someone
        # types in the group's chat, and `image`, its address, with a picture: returns what that shows.
        self.on_chat = None
        # Called with (name, messages, link of the call's group or None, chat id or None) for a private chat,
        # or a group's with group=True; returns what the tab is to send, as DirectMessages.reply does, or None.
        self.on_cards = None  # called with what the web app asks of a flashcard; returns CardVoice.answer()
        self.on_direct = None
        self.on_invited = None  # returns whether it may go to a call it's invited to
        self.on_called = None  # someone calls it and it's in no call: returns whether it opens a group for them
        self.on_people = None  # called with {name: id} of those in the call
        self.on_direct_level = None  # called with a private chat's id; returns DirectMessages.level()
        self.on_drawing = None  # called with what a private reply said it draws; returns DirectMessages.picture_of()
        self.on_help = None  # called with who doesn't follow the call, {"person", "name"}; returns CallBot.help()
        self.on_greet = None  # called with who opens its private chat in the web app; returns DirectMessages.greet()
        # Called when the tab can't make a sound before someone clicks in it.
        self.on_needs_click = None
        # Called when the tab has left a call for a new group's.
        self.on_moved = None
        self.code = None  # the version of the tab's code on this Mac: one with older code reloads
        self.group_waits = False  # for the tab's page to load
        self.group = None  # one for the tab to open: (when asked, its item), handed over once
        # Called with the text of each of ClaudeBot's lines when the tab
        # really starts playing it (its "[bot] line N playing: …" log line).
        self.on_played = None  # with (text, seconds it lasts)
        self.lengths = {}  # item id -> seconds of speech, till the tab plays it
        # Called with "paused", "carried on" or "cut off" as the tab gives way.
        self.on_give_way = None
        # Called with the call's audio as the tab hears it (16 kHz float32),
        # how likely it is speech, and the names the call shows speaking
        # (each None when that can't be told).
        self.on_call = None
        # How likely the call audio is speech, sent back to the tab (SpeechDetector).
        self.detect_speech = SpeechDetector()
        self.loading = False
        self.lock = threading.Lock()
        threading.Thread(target=self.make_speech, daemon=True).start()

    def call_it(self, name: str | None):
        """The tab says what its account is called."""
        if bot_name.use(name):
            print(f"[voice] the voice bot is called {bot_name.name}", flush=True)
            self.save("name", bot_name.name)

    def saved(self) -> dict:
        try:
            data = json.loads(self.settings.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, key: str, value: str | bool):
        """Remember one setting, keeping the others."""
        data = self.saved()
        data[key] = value
        try:
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            self.settings.write_text(json.dumps(data))
        except OSError as error:
            print(f"[voice] couldn't save the {key} choice: {error}", flush=True)

    def saved_voice(self) -> str:
        name = self.saved().get("voice")
        return name if isinstance(name, str) and name in CHOICES else ELEVENLABS

    def saved_audience(self) -> str:
        name = self.saved().get("audience")
        return name if isinstance(name, str) and name in AUDIENCES else DEFAULT_AUDIENCE

    def set_voice(self, name: str):
        """Speak in `name` (one of CHOICES) from now on, and remember it."""
        if name not in CHOICES:
            raise ValueError(f"no voice called {name!r}")
        if self.elevenlabs != (name == ELEVENLABS):
            self.forget()  # what one had to say isn't for the other
        self.voice_name = name
        self.save("voice", name)
        if self.in_call:
            self.load()

    @property
    def elevenlabs(self) -> bool:
        """ElevenLabs does the talking."""
        return self.voice_name == ELEVENLABS

    def set_audience(self, name: str):
        """Talk with `name` (one of AUDIENCES) from now on, and remember it."""
        if name not in AUDIENCES:
            raise ValueError(f"no audience called {name!r}")
        self.audience = name
        self.save("audience", name)

    def load(self):
        """Get the voice ready in the background (ClaudeBot was invited)."""
        if self.elevenlabs:
            return
        with self.lock:
            if self.loading:
                return
            self.loading = True
        load = getattr(self.synthesize, "load", None)
        if load is not None:
            threading.Thread(target=self.load_quietly, args=(load,), daemon=True).start()

    def load_quietly(self, load):
        try:
            load()
        except Exception as error:  # the first line will try again
            print(f"[voice] couldn't load the voice: {error}", flush=True)
            with self.lock:
                self.loading = False

    def start(self) -> bool:
        """Start answering the bot tab. False if the port is taken."""
        if self.server is not None:
            return True
        voice = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                origin = self.headers.get("Origin", "")
                # /speech?as=Covo: what its account, and so the bot, is called.
                path, _, query = self.path.partition("?")
                if path != "/speech" or (origin and not LOCAL.match(origin)):
                    self.send_error(404)
                    return
                voice.call_it(urllib.parse.parse_qs(query).get("as", [None])[0])
                connection = self.connection

                def alive():
                    """The tab hasn't closed its end (a closed one reads as empty)."""
                    try:
                        readable, _, _ = select.select([connection], [], [], 0)
                        return not readable or connection.recv(1, socket.MSG_PEEK) != b""
                    except OSError:
                        return False

                body = voice.next_speech(WAIT, alive)
                self.send_response(200 if body else 204)
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                if body:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                try:
                    self.wfile.write(body or b"")
                except OSError:
                    pass  # the tab went away

            def do_POST(self):
                """A room note from the tab (convose-web-next's features/voice-bot/claude-voice.ts),
                as plain text, so the browser sends it without a preflight."""
                origin = self.headers.get("Origin", "")
                length = int(self.headers.get("Content-Length") or 0)
                # /hear?speaking=["Josh"]&levels={"Josh": 0.1}: who the call shows speaking, and
                # how loud each person's own sound is, when known. behind=true: only people
                # or music behind someone in the call (usual-voice.ts there).
                path, _, query = self.path.partition("?")
                limit = {"/room": ROOM_MAX, "/chat": ROOM_MAX, "/hear": HEAR_MAX, "/log": LOG_MAX,
                         "/direct": DIRECT_MAX, "/cards": CARDS_MAX}.get(path, 0)
                if (origin and not LOCAL.match(origin)) or not 0 < length <= limit:
                    self.send_error(404)
                    return
                body = self.rfile.read(length)
                # Handed on before answering, so it is in when the tab hears back.
                # For /hear: {"withdrawn": id, "speech": chance (when it can tell)}; for /direct: what direct.py returns.
                # With /hear and /log, "elevenLabs": ElevenLabs is to talk in the call now, and "face": its camera is to be on,
                # "code": the version of the tab's code.
                answer = None
                try:
                    if path == "/hear":
                        pcm = np.frombuffer(body[: len(body) // 2 * 2], np.int16).astype(np.float32) / 32768
                        try:
                            chance = voice.detect_speech(pcm)
                        except Exception as error:
                            print(f"[voice] speech check failed: {error}", flush=True)
                            chance = None
                        if voice.on_call is not None:
                            # 0 when it was only music or people behind them
                            chance = voice.on_call(pcm, chance, speaking_in(query), levels_in(query),
                                                   "true" in urllib.parse.parse_qs(query).get("behind", []))
                        said = {"withdrawn": voice.withdrawn, "voice": voice.voice_name, "hums": voice.hums,
                                **voice.wanted()}
                        if chance is not None:
                            said["speech"] = round(float(chance), 3)
                        answer = json.dumps(said).encode()
                    elif path == "/chat":
                        said = json.loads(body.decode("utf-8", "replace"))
                        if voice.on_chat is not None:
                            earlier = said.get("earlier")
                            shows = voice.on_chat(str(said["name"]), str(said["text"]), said.get("id"),
                                                  [str(text) for text in earlier] if isinstance(earlier, list) else [],
                                                  **({"image": said["image"]} if said.get("image") else {}))
                            # Of a picture, what it shows: the tab tells ElevenLabs, which gets only text.
                            answer = json.dumps({"shows": shows}).encode() if shows else None
                    elif path == "/direct":
                        said = json.loads(body.decode("utf-8", "replace"))
                        voice.call_it(said.get("as"))
                        reply = None
                        if said.get("invited"):
                            reply = {"go": True} if voice.on_invited is not None and voice.on_invited() else None
                        elif said.get("called"):
                            reply = {"go": True} if voice.on_called is not None and voice.on_called() else None
                        elif isinstance(said.get("people"), dict):
                            if voice.on_people is not None:
                                voice.on_people(said["people"])
                        elif said.get("judge"):
                            if voice.on_direct_level is not None:
                                reply = voice.on_direct_level(str(said["chat"]))
                        elif said.get("draw"):
                            if voice.on_drawing is not None:
                                reply = voice.on_drawing(str(said["draw"]), said.get("chat"))
                        elif voice.on_direct is not None and said["messages"]:
                            reply = voice.on_direct(str(said["name"]), said["messages"], said.get("call"), said.get("chat"),
                                                    said.get("invite"), group=bool(said.get("group")),
                                                    **({"person": str(said["person"]), "mistakes": said.get("mistakes") or (),
                                                        "flips": bool(said.get("flips")), "said": said.get("said") or ()}
                                                       if said.get("person") else {}))
                        answer = json.dumps(reply).encode() if reply else None
                    elif path == "/cards":
                        said = json.loads(body)
                        reply = None
                        if said.get("greet"):
                            reply = voice.on_greet(said["greet"]) if voice.on_greet is not None else None
                        elif said.get("help"):
                            reply = voice.on_help(said["help"]) if voice.on_help is not None else None
                        elif voice.on_cards is not None:
                            reply = voice.on_cards(said)
                        answer = json.dumps(reply).encode() if reply else None
                    elif path == "/log":
                        # What the tab did with ClaudeBot's lines (spoken, held, posted, given
                        # up), so a line that was never heard can be traced afterwards.
                        text = body.decode("utf-8", "replace").strip()
                        print(f"[tab] {text}", flush=True)
                        call_events.add("tab", text=text)
                        if text == NEEDS_CLICK and voice.on_needs_click is not None:
                            voice.on_needs_click()
                        if text.startswith(READY):
                            voice.group_waits = False
                        if text.startswith((OPENED, MOVED, INVITED)) and voice.on_moved is not None:
                            voice.on_moved()
                        playing = PLAYING.match(text)
                        if playing and voice.on_played is not None:
                            seconds = voice.lengths.pop(int(playing.group(1)), 0.0)
                            voice.on_played(playing.group(2), seconds)
                        if text in GIVING_WAY and voice.on_give_way is not None:
                            voice.on_give_way(GIVING_WAY[text])
                        answer = json.dumps(voice.wanted()).encode()
                    else:
                        text = body.decode("utf-8", "replace").strip()
                        if text and voice.on_room is not None:
                            voice.on_room(text)
                except Exception as error:
                    print(f"[voice] {self.path} failed: {error}", flush=True)
                self.send_response(200 if answer else 204)
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                if answer:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer or b"")))
                self.end_headers()
                if answer:
                    try:
                        self.wfile.write(answer)
                    except OSError:
                        pass  # the tab went away

            def log_message(self, *args):
                pass

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        except OSError as error:
            print(f"[voice] can't listen on port {PORT}: {error}", flush=True)
            return False
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return True

    def connected(self) -> bool:
        """A bot tab is asking for things to say."""
        return self.clock() - self.last_asked < LISTENER_GONE

    def fresh(self, item) -> bool:
        return item["generation"] in (None, self.generation) and self.clock() - item["made"] <= MAX_AGE

    def next_speech(self, wait: float, alive: Callable[[], bool] = lambda: True) -> bytes | None:
        """The next item for the tab, as JSON, or None after `wait` seconds.

        `alive` says whether the asking tab is still there: a reloaded page
        leaves its request open, and a line handed to it was never heard.
        Such a request gets nothing; the line stays for the tab that's there."""
        self.last_asked = self.clock()
        deadline = time.monotonic() + wait
        body = None
        while body is None:
            left = deadline - time.monotonic()
            if left <= 0 or not alive():
                break
            body = self.take_group()
            if body is not None:
                break
            try:
                item = self.speech.get(timeout=min(left, ALIVE_CHECK))
            except queue.Empty:
                continue
            if not alive():
                with self.speech.mutex:  # back at the front, for the next request
                    self.speech.queue.appendleft(item)
                    self.speech.not_empty.notify()
                print(f"[voice] line {item['id']} kept: the tab that asked has gone", flush=True)
                break
            if self.fresh(item):
                body = json.dumps({key: item[key] for key in ("id", "kind", "text", "pcm", "to", "typed", "wipe", "pin", "more", "ratio", "link")}).encode()
                if item["kind"] != "more":
                    print(f"[voice] line {item['id']} handed to the tab", flush=True)
                    call_events.add("handed", id=item["id"])
            else:
                print(f"[voice] line {item['id']} dropped, too old or ClaudeBot left: "
                      f"{item['text'][:60]!r}", flush=True)
        self.last_asked = self.clock()
        return body

    def say(self, text: str) -> bool:
        """Speak `text` in the call. False if no tab is there to speak it.

        Returns at once; the audio is made on the voice's own thread."""
        return not self.elevenlabs and self.add("say", text)

    def post(self, text: str, pin: bool = False) -> bool:
        """Put `text` in the call's chat, and with `pin` at its top. False if no tab is there to post it.
        Like a message, not taken back by withdraw() or forget()."""
        return self.add("post", text, pin=pin)

    def send_gif(self, url: str, ratio: float) -> bool:
        """Put the GIF at `url`, `ratio` times as wide as high, in the call's chat. Like a post."""
        return self.add("gif", url, ratio=ratio)

    def send_drawing(self, svg: str) -> bool:
        """Put a picture in the call's chat: the tab makes it of `svg`. Like a post."""
        return self.add("drawing", svg)

    def set_auto_groups(self, on: bool) -> None:
        """Whether it opens groups by itself from now on, remembered."""
        self.auto_groups = on
        self.save("auto_groups", on)
        if not on:
            self.group = None  # nor one the tab hasn't opened yet

    def set_face(self, on: bool) -> None:
        """Whether its camera shows its face in calls from now on, also in the one it's in, remembered."""
        self.face = on
        self.save("face", on)

    def wanted(self) -> dict:
        """What the tab is told with each answer to /hear and /log."""
        return {"elevenLabs": self.elevenlabs and self.in_call, "face": self.face, **({"code": self.code} if self.code else {})}

    def open_group(self, bye: str | None = None, after_load: bool = False, asked: bool = False) -> None:
        """Have the tab create a group, with one of the English icons, and start
        a call in it: when it next asks, even if it's still to be opened.
        With `bye` it leaves the call it's in for it, posting that in its chat.
        `after_load`: the dev server is only starting, and a tab that's open already will
        reload for it, dropping its call (2026-12-24 18:48): it waits for that.
        Nothing with `auto_groups` off, unless someone `asked` for it by calling."""
        if not (self.auto_groups or asked):
            return
        icon = group_icon.pick(self.saved().get("icon"))
        if icon is not None:
            self.save("icon", icon[0])
        self.group_waits = after_load
        self.group = (self.clock(), {
            "id": next(self.ids), "kind": "group", "text": GROUP_NAME, "pcm": None, "bye": bye,
            "icon": base64.b64encode(icon[1]).decode() if icon else None})

    def take_group(self) -> bytes | None:
        if self.group_waits:
            return None
        with self.lock:
            group, self.group = self.group, None
        if group is None or self.clock() - group[0] > GROUP_WAIT:
            return None
        print("[voice] group handed to the tab", flush=True)
        return json.dumps(group[1]).encode()

    def message(self, person: str, text: str, link: str | None = None) -> bool:
        """Send `text` privately to the one with the id `person`, and under it the address of `link`'s
        profile, also an id. False if no tab is there to send it. Not taken back by withdraw() or forget()."""
        return self.add("message", text, person, link=link)

    def remove(self, name: str, reason: str, typed: str | None, wipe: bool) -> bool:
        """Take someone out of the group: the sender of the message with id
        `typed`, or `name` in the call. `wipe` deletes all they posted too.
        False if no tab is there. Not taken back by withdraw() or forget()."""
        return self.add("remove", reason, name, typed, wipe)

    def rate_english(self, name: str, points: int) -> bool:
        """Set the English of `name`, in the call, to 1-5 on their profile; the
        bot's account must be an admin. False if no tab is there."""
        return self.add("level", str(points), name)

    def add(self, kind: str, text: str, to: str | None = None, typed: str | None = None,
            wipe: bool = False, pin: bool = False, ratio: float | None = None, link: str | None = None) -> bool:
        if self.server is None or not self.connected():
            return False
        number = self.last_id = next(self.ids)
        if kind != "say":
            call_events.add(kind, id=number, text=None if kind == "drawing" else text, to=to)
        else:
            call_events.add("said", id=number, text=text)
        self.work.put(
            {
                "id": number,
                "kind": kind,
                "text": text,
                "pcm": None,
                "voice": VOICES.get(self.voice_name),
                "made": self.clock(),
                "to": to,
                "typed": typed,
                "wipe": wipe,
                "pin": pin,
                "ratio": ratio,
                "link": link,
                "more": False,  # for a "say": only its first sentence; the rest follows as a "more"
                "generation": self.generation if kind == "say" else None,
            }
        )
        return True

    def make_speech(self):
        """The voice's own thread: turns said items into audio, in order."""
        while True:
            item = self.work.get()
            try:
                if item["kind"] == "warm":
                    self.synthesize("Hi.", item["voice"])
                    continue
                if not self.fresh(item):
                    continue
                if item["kind"] == "say":
                    first, rest = first_and_rest(item["text"])
                    started = time.monotonic()
                    pcm = self.synthesize(first, item["voice"])
                    if rest:
                        pcm = trimmed(pcm, start=False)
                    print(f"[voice] made {len(pcm) / (2 * RATE):.1f}s of speech in "
                          f"{time.monotonic() - started:.1f}s", flush=True)
                    item["pcm"], item["more"] = base64.b64encode(pcm).decode(), bool(rest)
                    # With a rest, about as long as it will be: it isn't made yet.
                    self.lengths[item["id"]] = len(pcm) / (2 * RATE) * len(item["text"]) / len(first)
                    call_events.add("made", id=item["id"], seconds=self.lengths[item["id"]])
                    if len(self.lengths) > 50:  # ones never played
                        self.lengths.pop(next(iter(self.lengths)))
                if item["generation"] in (None, self.generation):
                    self.speech.put(item)
                    if item["more"]:
                        self.speech.put(self.rest_of(item, rest))
            except Exception as error:
                print(f"[voice] couldn't make speech: {error}", flush=True)
            finally:
                self.work.task_done()

    def rest_of(self, item, rest: str) -> dict:
        """What follows a line's first sentence. Without speech if that can't
        be made, so the tab doesn't wait for it."""
        pcm = b""
        try:
            gap = TURN_GAP if TURN_TO.match(". " + rest, 1) else SENTENCE_GAP
            quiet = bytes(2 * int((gap - 0.1) * RATE))  # and the 50 ms each side keeps
            pcm = quiet + trimmed(self.synthesize(rest, item["voice"]), start=True)
        except Exception as error:
            print(f"[voice] couldn't make the rest of line {item['id']}: {error}", flush=True)
        return {**item, "kind": "more", "text": "", "pcm": base64.b64encode(pcm).decode(), "more": False}

    def warm(self):
        """Someone may need an answer soon: after a minute unused the voice
        takes twice as long, so it's used once now."""
        if not self.elevenlabs:
            self.work.put({"kind": "warm", "voice": VOICES[self.voice_name]})

    def hum(self):
        """Someone said its name: a quiet "mm" in the call till its reply."""
        self.hums += 1

    def withdraw(self):
        """People have said more: what isn't playing yet no longer fits. What
        the tab already has it drops when it hears `withdrawn`."""
        self.forget()
        self.withdrawn = self.last_id
        call_events.add("withdrawn", id=self.last_id)

    def forget(self):
        """Drop anything not yet spoken (Claude was dismissed)."""
        self.generation += 1
        kept = []
        while True:
            try:
                kept.append(self.speech.get_nowait())
            except queue.Empty:
                break
        for item in kept:
            if item["generation"] is None:  # a message to someone still goes out
                self.speech.put(item)
