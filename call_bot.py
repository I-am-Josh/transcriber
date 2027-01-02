"""ClaudeBot in the Convose call, on its own: added from the bar in
Transcriber's window, with or without meeting notes.

The bot tab in the call sends what it hears (meeting_voice's /hear); this cuts
it into lines, the dictation worker transcribes them (has_work /
next_utterance / write_down, like a meeting's), and the call ClaudeBot
(meeting_claude.CallClaude) hears them and says its replies through the voice.
With ElevenLabs chosen, that talks, and Claude only writes (ChatClaude).
It talks to one audience, chosen when it's added: the Convose team or users.
Nothing from Josh's mic or his notes reaches it.
"""
import collections
import re
import threading
import time

import numpy as np

import bot_name
import call_events
import call_log
import gifs

from call_help import TALK, TALK_FOR, Recaps, help_with
from corrections import Corrector
from definitions import Definitions
from direct import DirectMessages
from drawings import Drawings
from flashcards import Flashcards
from game_host import GameHost
from gif_game import GifGame, score_line
from meeting import CALL, CALL_BOT, Line
from meeting_claude import CHAT, EARLIER_CHAT, NAME, SPOKEN_TO, CallClaude, ChatClaude, only_filler
from meeting_voice import LineSpeech, TurnEnd, powered_by
from moderation import Moderator
from speech import SAMPLE_RATE, Segmenter

CALL_GAP = 2  # seconds without call audio that end its line (the tab sends none when alone)
GAP_EVERY = 0.5  # seconds between checks for that
# Seconds someone must have been talking for a reply to them to be left out:
# a "yeah" or "mm" while it gets ready isn't them carrying on.
TALKING_AGAIN = 1.5
# A line of this many words or fewer, starting before its own line ended (or
# this many seconds after), is taken for its voice coming back.
ECHO_WORDS = 3
WORD = re.compile(r"[\w']+")
WORD_LASTS = 0.4  # seconds, about: how long a line of ElevenLabs' is, which nobody says
ECHO_AFTER = 0.5  # seconds: its voice takes up to 0.7 s to come back, its last word included
# The tab's notes on who is speaking ("Eapen and Josh are speaking right now.")
SPEAKING = re.compile(r"(?:^|\. )(No one|[^.]+?) (?:is|are) speaking right now\.")
JOINED = re.compile(r" joined the call\.|^People in this call")
SPEAKING_KEEP = 2000  # changes kept, enough for a long call's recent lines
SPEAKING_SLACK = 0.5  # seconds: the call shows someone speaking a little late
# In a noisy room (a café's music, clatter, chatter) the level never falls far
# enough for the segmenter to end a line: one ran 20 s, through three
# questions, and nothing was answered till it ended. The speech check
# (Silero) ends it instead, once nobody has been talking for this long.
SPEECH_CHANCE = 0.5
SPEECH_PAUSE = 0.8  # seconds
# A line with less speech in it than this is a noise and isn't transcribed.
# Measured 2026-12-22: "Yeah.", "No." and the like in six voices, down to
# -40 dBFS, had 0.32 s or more; taps, breaths, thuds and hums 0.22 s at most.
LINE_SPEECH = 0.25  # seconds
# The call shows who is speaking a little late; a line is taken as someone in
# the call if it showed anyone this long before it, during it or after it.
SHOWN_BEFORE = 0.5  # seconds
SHOWN_AFTER = 1.0
LEVEL_WINDOW = 512  # samples
# A line whose loudest moment is below this is someone far off, not in the call.
# In 703 lines heard to 2026-12-23 the quietest real one was -35; people
# shouting in the distance came through at -50 as "Okay.".
FAR_OFF = -42  # dBFS
# Lines of one person this close together that are waiting to be written down
# (a busy Mac) are written down as one: "…debatable, controversial" / "I'll
# paint" / "Question" was one request, each piece answered by itself.
JOIN_WITHIN = 1.5  # seconds
JOINED_MAX = 30  # seconds
CHAT_MAX = 1000  # characters of one chat message
ALONE_SHARE = 0.7  # of the speaking shown: surely their line


def speaking_names(text):
    """The names in a note on who is speaking, or None if it says nothing of it."""
    found = SPEAKING.search(text)
    if found is None:
        return None
    names = found.group(1)
    if names == "No one":
        return frozenset()
    return frozenset(n.strip() for n in re.split(r", | and ", names) if n.strip())


def loudness(pcm):
    """dB of the loudest moment in a piece of call audio."""
    whole = len(pcm) // LEVEL_WINDOW * LEVEL_WINDOW
    if not whole:
        return -120.0
    power = np.mean(np.square(pcm[:whole].reshape(-1, LEVEL_WINDOW)), axis=1).max()
    return 10 * float(np.log10(power + 1e-12))


# Unused for a minute, writing a line down takes 0.4 s instead of 0.1 and its voice
# twice as long, so the start of a call was slow (2026-12-25). Both are used once
# as someone joins, or starts talking after this many seconds of nobody talking.
COLD = 30


STOP_WORDS = 3  # words, "uh" and the like aside, that stop a line that is playing
TALKED_ON = 0.7  # seconds they must have gone on over it


# People don't need Claude once they've talked this long (seconds) without it saying
# anything or being called, at least two of them with this many lines each. A longer
# silence than the gap starts it over.
TOGETHER_FOR = 5 * 60
TOGETHER_LINES = 3
TOGETHER_GAP = 60
BYE = "You're getting on well, so I'll leave you to it. Enjoy the chat! 👋"


class TalkingTogether:
    """Tells when people in the call are talking with each other, and not with
    Claude: then it leaves them to it."""

    def __init__(self):
        self.lines = []  # (when it began, when it ended, names shown speaking) since Claude last had a part in it

    def claude_in_it(self):
        self.lines = []

    def hear(self, names, start, end) -> bool:
        if self.lines and start - self.lines[-1][1] > TOGETHER_GAP:
            self.lines = []
        self.lines.append((start, end, names))
        talkers = collections.Counter(name for _, _, names in self.lines for name in names)
        return (end - self.lines[0][0] >= TOGETHER_FOR
                and sum(count >= TOGETHER_LINES for count in talkers.values()) >= 2)


class CallBot:
    def __init__(self, audience, voice, wake, claude=CallClaude, chat_claude=ChatClaude, on_said=None, on_heard=None,
                 listen=None, clock=time.time, line_speech=None, turn_end=None):
        """`wake()` tells the worker a line is waiting; `on_said(line)` gets
        each line it says and `on_heard(line)` each it hears, a Them line
        named by who was speaking (for the meeting notes, when they're running).
        `listen(url)`: the words in a voice message someone sent."""
        self.audience = audience  # "Team" or "Users"
        self.voice = voice
        self.wake = wake
        self.on_said = on_said or (lambda line: None)
        self.on_heard = on_heard or (lambda line: None)
        self.speaking = collections.deque(maxlen=SPEAKING_KEEP)  # (time, names) as they change
        self.clock = clock
        self.line_speech = line_speech or LineSpeech()  # audio -> seconds of speech in it
        self.turn_end = turn_end or TurnEnd()  # audio -> how likely they've finished
        self.segmenter = Segmenter(CALL, ended=self.turn_end)
        self.lines = collections.deque()  # Utterances cut, not yet transcribed
        self.writing = False  # one is being transcribed
        self.used_at = None  # when the transcriber and the voice last had work, or were warmed up
        self.warm_due = False  # the worker is to warm the transcriber up
        self.spoken = collections.deque(maxlen=3)  # its last lines played: [words, from, until]
        self.waiting = None  # its latest reply, while the tab hasn't started playing it
        self.paused = False  # the tab has stopped mid-line for someone talking
        self.shown = collections.deque(maxlen=SPEAKING_KEEP)  # (time, does the call show anyone speaking)
        self.levels = collections.deque(maxlen=SPEAKING_KEEP)  # (from, until, {name: how loud}) of the audio
        self.told_names = False  # the tab says who is speaking with the audio
        self.quiet_at = None  # when it last heard only people or music behind them
        self.speech_at = None  # when the speech check last heard someone talking
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.claudes = {False: claude, True: chat_claude}  # by whether ElevenLabs talks
        self.with_elevenlabs = voice.elevenlabs
        self.claude = self.new_claude()
        self.cards = Flashcards()
        self.ids = {}  # name -> id of who is or was in the call, for their cards; not names two of them have
        self.corrector = Corrector(self.post, rate=self.voice.rate_english,
                                   keep=self.keep_correction)
        self.recaps = Recaps(self.voice.message)
        self.talk = collections.deque(maxlen=TALK)  # (when, who, what) of the latest said and typed
        self.definitions = Definitions(self.post)
        self.together = TalkingTogether()
        self.direct = DirectMessages(hear=listen, cards=self.cards, in_call=self.talk_with)
        self.moderator = Moderator(self.post, self.voice.remove)
        self.game = GifGame(self.post, self.voice.send_gif)
        self.drawings = Drawings(self.send_drawing, self.post)
        self.host = GameHost(self.post, self.voice.send_gif, self.voice.send_drawing, self.drawings.make,
                             people=lambda: self.claude.people, pass_on=lambda lines: self.claude.hear(lines))

    def new_claude(self):
        claude = self.claudes[self.with_elevenlabs](
            say=self.say, audience=lambda: self.audience, talking=self.talking,
            behind=lambda: self.writing or bool(self.lines), speech_at=lambda: self.speech_at or 0.0)
        claude.on_topic = lambda topic: self.post(f"Topic: {topic}", pin=True)
        claude.on_write = self.post
        claude.on_gif = lambda words: threading.Thread(target=self.send_gif, args=(words,), daemon=True).start()
        claude.on_react = lambda words: threading.Thread(target=self.send_gif, args=(words, False), daemon=True).start()
        claude.on_draw = lambda of: self.drawings.ask(of)
        claude.on_game = self.play
        claude.playing = lambda: self.game.on or self.host.on
        return claude

    # Main thread
    def voice_changed(self):
        """Another voice was chosen during the call. The Claude that goes with
        it takes over; who was corrected or warned stays known."""
        call_events.add("voice", text=powered_by(self.voice.voice_name))
        if self.with_elevenlabs == self.voice.elevenlabs:
            return
        self.with_elevenlabs = self.voice.elevenlabs
        old, new = self.claude, self.new_claude()
        old.stop()
        new.adopt(old)
        with self.lock:
            self.waiting, self.paused = None, False
        self.claude = new
        new.start()

    def start(self):
        call_events.start()
        call_events.add("voice", text=powered_by(self.voice.voice_name))
        self.claude.start()
        self.corrector.start()
        self.definitions.start()
        self.moderator.start()
        threading.Thread(target=self.watch_gap, daemon=True).start()
        for model in (self.line_speech, self.turn_end):
            load = getattr(model, "load", None)
            if load is not None:
                threading.Thread(target=load, daemon=True).start()

    def stop(self):
        self.stopped.set()
        self.claude.stop()
        self.corrector.stop()
        self.definitions.stop()
        self.moderator.stop()
        self.game.stop()
        self.host.stop()
        self.drawings.stop()
        self.voice.forget()  # what it hasn't said yet is no longer wanted
        call_events.stop()

    # The voice server's threads
    def feed(self, pcm, now, speech=None, shown=None, levels=None, behind=False):
        """`speech`: how likely this audio is someone talking, or None.
        `shown`: the names the call shows speaking, or None.
        `levels`: how loud each person's own sound is, above its steady noise, or None.
        `behind`: the tab heard only people or music behind someone in the call.
        Returns `speech`, 0 when it's only that."""
        if self.stopped.is_set():
            return speech
        with self.lock:
            if levels:
                self.levels.append((now - len(pcm) / SAMPLE_RATE, now, levels))
            if shown is not None:
                self.shown.append((now, bool(shown)))
                # Exact, unlike the room notes, which leave out silences.
                if not self.told_names:
                    self.told_names = True
                    self.speaking.clear()
                if not self.speaking or self.speaking[-1][1] != shown:
                    self.speaking.append((now, shown))
            if speech is not None and speech >= SPEECH_CHANCE and behind:
                speech, self.quiet_at = 0.0, now
            cut = self.segmenter.feed(pcm, now)
            if self.segmenter.talking:
                self.warm_up(now)
            if speech is not None:
                if speech >= SPEECH_CHANCE:
                    self.speech_at = now
                elif self.speech_ended(now, max(SPEECH_PAUSE, self.segmenter.pause)):
                    cut += self.segmenter.flush(now)
            for line in cut:
                if self.only_quiet(line) or loudness(line.audio) < FAR_OFF:
                    call_events.add("noise", start=line.start, end=line.end, quiet=round(loudness(line.audio), 1))
                    self.claude.said_nothing()
                else:
                    self.lines.append(line)
        if cut:
            self.wake()
        return speech

    def warm_up(self, now, joined=False):
        """Get ready for an answer that may be wanted soon."""
        cold = self.used_at is None or now - self.used_at >= COLD
        if not joined or cold:
            self.used_at = now  # someone talking keeps it in use
        if cold:
            self.warm_due = True
            self.voice.warm()
            self.wake()

    # Worker thread
    def take_warm(self):
        due, self.warm_due = self.warm_due, False
        return due

    def only_quiet(self, line):
        """All the speech in it came from behind them: other people, or a song's words."""
        return (self.quiet_at is not None and self.quiet_at >= line.start
                and (self.speech_at is None or self.speech_at < line.start))

    # Its own thread: the tab sends nothing while it's alone in the call
    def watch_gap(self):
        while not self.stopped.wait(GAP_EVERY):
            self.check_gap(self.clock())
            if self.audience == "Users":
                self.recaps.check(self.ids, getattr(self.claude, "interests", {}), self.corrector.unwanted)

    def check_gap(self, now):
        with self.lock:
            if not (self.segmenter.talking and now - self.segmenter.now > CALL_GAP):
                return
            cut = self.segmenter.flush(now)
            self.lines.extend(cut)
        if cut:
            self.wake()

    def speech_ended(self, now, pause=SPEECH_PAUSE):
        """A line is open, but the speech check has heard nobody talking for a
        while: only noise is keeping it open."""
        since = self.segmenter.open_since
        if since is None or self.speech_at is None:
            return False
        return now - max(self.speech_at, since) >= pause

    def talking(self):
        """Someone in the call has been talking for a while, right now, or what
        they said isn't written down yet (seconds late on a busy Mac)."""
        if self.writing or self.lines:
            return True
        since = self.segmenter.open_since
        if since is None or self.segmenter.now - since < TALKING_AGAIN:
            return False
        return not self.speech_ended(self.segmenter.now)

    def hear_room(self, text, at=None):
        if text.startswith(EARLIER_CHAT):
            self.claude.hear_room(text, at)
            return
        names = speaking_names(text)
        if names is not None and not self.told_names:
            with self.lock:
                self.speaking.append((self.clock() if at is None else at, names))
        if JOINED.search(text):
            self.warm_up(self.clock(), joined=True)
        self.claude.hear_room(text, at)
        self.recaps.here(self.claude.people)

    # The voice server's threads
    def know(self, people):
        """`people`: {name: id} of those in the call now; "" for a name two of them have."""
        self.ids |= {str(name): str(id) for name, id in people.items()}

    def keep_correction(self, name, text):
        self.cards.add(self.ids.get(name), text)
        self.recaps.corrected(name, text)

    def talk_with(self, person):
        """The latest said in the call, as (who, what), for someone who is in it now; None for anyone else."""
        if not person or not any(self.ids.get(name) == person for name in self.claude.people):
            return None
        since = self.clock() - TALK_FOR
        return [(who, what) for at, who, what in list(self.talk) if at >= since]

    def help(self, person, name):
        """Someone in the call doesn't follow it: {"text"} for them alone, or None."""
        text = help_with(name, self.talk_with(person), self.cards.language(person))
        call_events.add("help", name=name, text=text)
        return {"text": text} if text else None

    def hear_chat(self, name, text, id=None, earlier=(), shows=None):
        """Someone typed in the group's chat: the same talk as the call's. `shows`: what
        the picture they sent shows."""
        # On one line, so it can't pass for lines of its own.
        name, text = " ".join(name.split()), " ".join(text.split())[:CHAT_MAX]
        if self.stopped.is_set() or not name or not (text or shows):
            return
        now = self.clock()
        if text and self.game.hear(name, text):
            call_log.write("call", f"Chat ({name})", text, now)
            call_events.add("chat", name=name, text=text)
            return
        if text:
            self.moderator.hear_chat(name, text, id, [t[:CHAT_MAX] for t in earlier])
            self.corrector.hear_wish(name, text, typed=True)
        if shows:
            text = f"(image: {' '.join(shows.split())}) {text}".strip()
        call_log.write("call", f"Chat ({name})", text, now)
        call_events.add("chat", name=name, text=text)
        self.talk.append((now, name, text))
        line = Line(CHAT, now, now, text, f"{name} (typed)")
        if self.claude.called(line):
            self.together.claude_in_it()
        if self.host.hear(name, text, False, line):
            return  # a move in the game it leads
        if not self.claude.called(line) and self.game.is_guess(text):
            return  # a guess
        self.claude.hear([line])

    # The corrector's and the moderator's threads
    def post(self, text, pin=False):
        if not self.voice.post(text, pin):
            return False
        # Someone may ask about it.
        self.claude.hear_room("You posted in the group's chat: " + " ".join(text.split()), self.clock())
        return True

    # The call ClaudeBot's thread
    def play(self, do, about=None, by=None, play=None, asked="", rounds=None):
        """`do`: what it was asked about a game, "start" or "stop"; `about`, `by` and `rounds`: as GifGame.start's.
        `play`: another game than that, and `asked` what they said, as GameHost.start's."""
        if do == "start" and play:
            self.game.stop()
            self.host.start(play, asked)
        elif do == "start":
            self.host.stop()
            self.game.start(about, by, rounds)
        elif do == "stop" and self.game.on:
            self.game.stop()
            score = score_line(self.game.score, end=True)
            self.post("🎮 Game over." + (f" {score}" if score else ""))

    # Its own thread
    def send_gif(self, words, asked=True):
        gif = gifs.find(words)
        if gif is None:
            if asked:
                self.post("Sorry, I couldn't find a GIF for that.")
        elif self.voice.send_gif(*gif):
            self.claude.hear_room(f"You sent a GIF in the group's chat: {words}", self.clock())

    # The drawings' thread
    def send_drawing(self, svg, of):
        if self.voice.send_drawing(svg):
            self.claude.hear_room(f"You sent your drawing in the group's chat: {of}", self.clock())

    def shown_speaking(self, start, end):
        """How long the call showed each person speaking in start..end."""
        start, end = start - SPEAKING_SLACK, end + SPEAKING_SLACK
        with self.lock:
            changes = list(self.speaking)
        spoke = collections.Counter()
        for i, (at, names) in enumerate(changes):
            until = changes[i + 1][0] if i + 1 < len(changes) else end
            overlap = min(until, end) - max(at, start)
            if overlap > 0:
                for name in names:
                    spoke[name] += overlap
        return spoke

    def loudness_of(self, start, end):
        """How loud each person was in start..end, added up."""
        with self.lock:
            pieces = list(self.levels)
        loud = collections.Counter()
        for since, until, levels in reversed(pieces):
            if until <= start:
                break
            if since < end:
                loud.update(levels)
        return +loud

    def who_spoke(self, start, end, share=0.0):
        """Who spoke most in start..end, or None: also when they were less than
        `share` of it. By how loud each was: the call shows a noisy mic
        speaking all the time, and by that alone most lines were unsure, so
        levels came late or never (2026-12-25). `share` 1.0, for warnings: the
        only one it showed."""
        spoke = (share < 1.0 and self.loudness_of(start, end)) or self.shown_speaking(start, end)
        if not spoke:
            return None
        name, spent = spoke.most_common(1)[0]
        return name if spent >= share * sum(spoke.values()) else None

    # Worker thread
    def has_work(self):
        with self.lock:
            return bool(self.lines)

    def next_utterance(self):
        """The next line someone really said; noises are left out."""
        self.writing = False  # also when transcribing the last one failed
        while True:
            with self.lock:
                if not self.lines:
                    return None
                line = self.lines.popleft()
                self.writing = True
            if self.has_speech(line):
                return self.with_the_rest(line)
            self.writing = False
            self.claude.said_nothing()

    def has_speech(self, line):
        try:
            speech = self.line_speech(line.audio)
        except Exception as error:  # better a made-up "Yeah." than deaf
            print(f"[call] speech check failed: {error}", flush=True)
            return True
        if speech < LINE_SPEECH:
            call_events.add("noise", start=line.start, end=line.end, speech=round(speech, 2))
        return speech >= LINE_SPEECH

    def with_the_rest(self, line):
        """`line`, with what the same person went on to say, if that's waiting."""
        name = self.who_spoke(line.start, line.end, share=ALONE_SHARE)
        while name is not None:
            with self.lock:
                more = self.lines[0] if self.lines else None
            if (more is None or more.start - line.end > JOIN_WITHIN or more.end - line.start > JOINED_MAX
                    or self.who_spoke(more.start, more.end, share=ALONE_SHARE) != name):
                break
            with self.lock:
                self.lines.popleft()
            if self.has_speech(more):
                gap = np.zeros(max(0, int((more.start - line.end) * SAMPLE_RATE)), np.float32)
                line = line._replace(end=more.end, audio=np.concatenate([line.audio, gap, more.audio]))
        return line

    def write_down(self, utterance, text):
        self.writing = False
        if utterance is not None and not text:
            call_events.add("no words", start=utterance.start, end=utterance.end)
            self.claude.said_nothing()
            return
        if utterance is not None and text and self.own_voice(utterance, text):
            print(f"[call] left out, its own voice coming back: {text!r}", flush=True)
            call_log.write("call", "Call (its own voice?)", text, utterance.start)
            call_events.add("heard", start=utterance.start, end=utterance.end, text=text, own=True)
            self.claude.said_nothing()
            return
        if utterance is not None and text and self.background(utterance, text):
            print(f"[call] left out, the call showed nobody speaking: {text!r}", flush=True)
            call_log.write("call", "Call (in the background?)", text, utterance.start)
            call_events.add("background", start=utterance.start, end=utterance.end, text=text)
            self.claude.said_nothing()
            return
        if utterance is not None and text and not self.stopped.is_set():
            name = self.who_spoke(utterance.start, utterance.end)
            call_log.write("call", f"{utterance.speaker} ({name})" if name else utterance.speaker,
                           text, utterance.start)
            audio = getattr(utterance, "audio", None)
            surely = self.who_spoke(utterance.start, utterance.end, share=ALONE_SHARE)
            line = Line(utterance.speaker, utterance.start, utterance.end, text, surely)
            called = self.claude.called(line)
            # Alone with it, a question is for it too.
            to_it = called or self.claude.alone_with and text.rstrip().endswith("?")
            call_events.add("heard", start=utterance.start, end=utterance.end, text=text, name=name, called=to_it,
                            level=None if audio is None else round(loudness(audio), 1))
            won = self.game.hear(name, text, spoken=True)
            if called:
                self.voice.hum()
            self.moderator.hear_voice(self.who_spoke(utterance.start, utterance.end, share=1.0), text)
            self.corrector.hear_wish(name, text)
            self.corrector.hear(surely, text, utterance.end - utterance.start)
            self.definitions.hear(name, text)
            self.recaps.hear(surely, text)
            self.talk.append((utterance.start, name or "Someone", text))
            if not only_filler(text):
                words = [w for w in WORD.findall(text.lower()) if not only_filler(w)]
                self.withdraw(utterance.start, utterance.end, len(words),
                              to_it=called or text.rstrip().endswith("?"))
            if self.host.hear(surely, text, True, line):
                pass  # a move in the game it leads
            elif not won and (called or not self.game.is_guess(text, spoken=True)):
                self.claude.hear([line])
            self.leave_them_to_it(line)
            self.on_heard(Line("Them", utterance.start, utterance.end, text, name))

    def leave_them_to_it(self, line):
        """People are talking with each other: it goes, and opens a new group
        for others. Not in the team's calls. Everyone shown speaking counts: a
        noisy mic, shown all the time, left most lines without a sure name, and
        it never went (2026-12-24 20:52)."""
        if self.audience != "Users":
            return
        if self.claude.called(line):
            self.together.claude_in_it()
            return
        if self.game.on or self.host.on:
            self.together.claude_in_it()
            return
        names = set(self.shown_speaking(line.start, line.end))
        if names and not only_filler(line.text) and self.together.hear(names, line.start, line.end):
            self.together.claude_in_it()  # if it can't go, not again at once
            self.voice.open_group(bye=BYE)

    def background(self, utterance, text):
        """Said while the call showed nobody speaking: people near someone's
        mic, too quiet to be in the call ("It's a good thing."). Its name
        still counts, in case the call missed a quiet speaker."""
        with self.lock:
            shown = [on for at, on in self.shown
                     if utterance.start - SHOWN_BEFORE <= at <= utterance.end + SHOWN_AFTER]
        return bool(shown) and not any(shown) and not (NAME.search(text) or SPOKEN_TO.search(text))

    def withdraw(self, at, end=None, words=STOP_WORDS, to_it=False):
        """Someone said something real, from `at`: a reply still waiting to
        play, or paused for them, no longer fits. It's taken back and they get
        one answer to all of it. So does one that has only just started, if
        they were already talking by then: it was made without knowing what
        they said. For a "yeah" or a noise it stands, and the tab plays it or
        carries on.
        A line already playing isn't stopped for a few words ("Anyway, uh"),
        nor for the end of what they said before it, unless that was a question
        or to it (`to_it`): they'd stopped talking, and it was cut off for
        something old (2026-12-23 18:07)."""
        if self.with_elevenlabs:
            return  # ElevenLabs sees to its own lines
        with self.lock:
            _, began, until = self.spoken[-1] if self.spoken else (None, 0.0, 0.0)
            out = self.paused or at < began and self.clock() < until
            if out and not to_it and (words < STOP_WORDS or end is not None and end < began + TALKED_ON):
                return
            waiting, self.waiting = self.waiting, None
            paused, self.paused = self.paused, False
        stopped = paused or at < began and self.clock() < until
        if stopped:
            self.claude.interrupted(at)
        if waiting is not None:
            self.claude.unheard(at)
        if waiting is not None or stopped:
            self.voice.withdraw()

    def own_voice(self, utterance, text):
        """A few words heard while it was saying those same words, or just
        after: its voice coming back through someone's mic. Other words are
        someone talking over it ("Awesome.")."""
        words = WORD.findall(text.lower())
        if len(words) > ECHO_WORDS:
            return False
        with self.lock:
            return any(start <= utterance.start <= until + ECHO_AFTER and said.issuperset(words)
                       for said, start, until in self.spoken)

    # The call ClaudeBot's thread
    def say(self, text):
        call_log.write("call", f"{CALL_BOT} (ready)", text, self.clock())
        if self.claude.answering_chat:  # who typed is answered in writing, not aloud
            self.voice.post(text)
            return
        with self.lock:
            self.waiting = text
        self.voice.say(text)

    # The voice server's threads: the tab has started playing one of its lines.
    # Written down now, when it's heard, not when it was made: a reply can wait
    # for a quiet moment, or be replaced by a newer one and never be heard.
    def played(self, text, seconds=0.0):
        if self.stopped.is_set():
            return
        now = self.clock()
        seconds = seconds or len(text.split()) * WORD_LASTS
        with self.lock:
            self.spoken.append([set(WORD.findall(text.lower())), now, now + seconds])
            self.paused = False
            if self.waiting == text:
                self.waiting = None
        self.together.claude_in_it()
        self.claude.played(seconds, text)
        self.definitions.hear(bot_name.name, text)
        self.talk.append((now, "You", text))
        call_log.write("call", CALL_BOT, text, now)
        self.on_said(Line(CALL_BOT, now, now, text))

    # The voice server's threads: the tab gave way to someone talking over it.
    # In the call log, so what was really heard can be followed afterwards; a
    # line given up is marked in the notes too, where it was shown in full.
    def gave_way(self, what):
        if self.stopped.is_set():
            return
        now = self.clock()
        call_log.write("call", CALL_BOT, f"({what})", now)
        with self.lock:
            self.paused = what == "paused"
        if what == "cut off":
            self.claude.stopped_speaking()
            with self.lock:
                if self.spoken:
                    self.spoken[-1][2] = min(self.spoken[-1][2], now)
            self.on_said(Line(CALL_BOT, now, now, "(cut off)"))
