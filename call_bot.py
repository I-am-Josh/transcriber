"""ClaudeBot in the Convose call, on its own: added from the Claude tasks
window's bar, with or without meeting notes.

The bot tab in the call sends what it hears (meeting_voice's /hear); this cuts
it into lines, the dictation worker transcribes them (has_work /
next_utterance / write_down, like a meeting's), and the call ClaudeBot
(meeting_claude.CallClaude) hears them and says its replies through the voice.
It talks to one audience, chosen when it's added: the Convose team or users.
Nothing from Josh's mic or his notes reaches it.
"""
import collections
import threading
import time

import call_log

from meeting import CALL, CALL_BOT, Line
from meeting_claude import CallClaude
from speech import Segmenter

CALL_GAP = 2  # seconds without call audio that end its line (the tab sends none when alone)
GAP_EVERY = 0.5  # seconds between checks for that
# Seconds someone must have been talking for a reply to them to be left out:
# a "yeah" or "mm" while it gets ready isn't them carrying on.
TALKING_AGAIN = 1.5
# A line of this many words or fewer, starting before its own line ended (or
# this many seconds after), is taken for its voice coming back.
ECHO_WORDS = 3
ECHO_AFTER = 1.0


class CallBot:
    def __init__(self, audience, voice, wake, claude=CallClaude, on_said=None, clock=time.time):
        """`wake()` tells the worker a line is waiting; `on_said(line)` gets
        each line it says (for the meeting notes, when they're running)."""
        self.audience = audience  # "Team" or "Users"
        self.voice = voice
        self.wake = wake
        self.on_said = on_said or (lambda line: None)
        self.clock = clock
        self.segmenter = Segmenter(CALL)
        self.lines = collections.deque()  # Utterances cut, not yet transcribed
        self.speaking_until = 0.0  # when the line it's playing ends
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.claude = claude(say=self.say, audience=lambda: self.audience,
                             talking=self.talking)

    def start(self):
        self.claude.start()
        threading.Thread(target=self.watch_gap, daemon=True).start()

    def stop(self):
        self.stopped.set()
        self.claude.stop()
        self.voice.forget()  # what it hasn't said yet is no longer wanted

    # The voice server's threads
    def feed(self, pcm, now):
        if self.stopped.is_set():
            return
        with self.lock:
            cut = self.segmenter.feed(pcm, now)
            self.lines.extend(cut)
        if cut:
            self.wake()

    # Its own thread: the tab sends nothing while it's alone in the call
    def watch_gap(self):
        while not self.stopped.wait(GAP_EVERY):
            self.check_gap(self.clock())

    def check_gap(self, now):
        with self.lock:
            if not (self.segmenter.talking and now - self.segmenter.now > CALL_GAP):
                return
            cut = self.segmenter.flush(now)
            self.lines.extend(cut)
        if cut:
            self.wake()

    def talking(self):
        """Someone in the call has been talking for a while, right now."""
        since = self.segmenter.open_since
        return since is not None and self.segmenter.now - since >= TALKING_AGAIN

    def hear_room(self, text, at=None):
        self.claude.hear_room(text, at)

    # Worker thread
    def has_work(self):
        with self.lock:
            return bool(self.lines)

    def next_utterance(self):
        with self.lock:
            return self.lines.popleft() if self.lines else None

    def write_down(self, utterance, text):
        if utterance is not None and text and self.own_voice(utterance, text):
            print(f"[call] left out, its own voice coming back: {text!r}", flush=True)
            call_log.write("call", "Call (its own voice?)", text, utterance.start)
            return
        if utterance is not None and text and not self.stopped.is_set():
            call_log.write("call", utterance.speaker, text, utterance.start)
            self.claude.hear([Line(utterance.speaker, utterance.start, utterance.end, text)])

    def own_voice(self, utterance, text):
        """A few words heard while it was playing, or just after: its voice
        coming back through someone's mic ("Second." as it said "Ready?"),
        which it would answer. Longer is someone really talking over it."""
        with self.lock:
            until = self.speaking_until
        return (len(text.split()) <= ECHO_WORDS
                and utterance.start <= until + ECHO_AFTER)

    # The call ClaudeBot's thread
    def say(self, text):
        call_log.write("call", f"{CALL_BOT} (ready)", text, self.clock())
        self.voice.say(text)

    # The voice server's threads: the tab has started playing one of its lines.
    # Written down now, when it's heard, not when it was made: a reply can wait
    # for a quiet moment, or be replaced by a newer one and never be heard.
    def played(self, text, seconds=0.0):
        if self.stopped.is_set():
            return
        now = self.clock()
        with self.lock:
            self.speaking_until = max(self.speaking_until, now + seconds)
        call_log.write("call", CALL_BOT, text, now)
        self.on_said(Line(CALL_BOT, now, now, text))
