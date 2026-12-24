"""Finding speech in audio: where it starts, and cutting a stream into lines at pauses."""

from typing import NamedTuple

import numpy as np

SAMPLE_RATE = 16_000
MIN_SECONDS = 0.3  # ignore accidental taps
# Speech starts when three 50 ms frames in a row are louder than the room's
# background noise by SPEECH_ABOVE_NOISE (meeting notes) or
# DICTATION_ABOVE_NOISE (holding fn). Silence and the key's click make the
# model guess words like "yeah", so they're skipped. The background is measured
# from the mic while fn is up. Raise these if room noise still sneaks in; lower
# them if quiet speech is missed. The log's "[gate]" lines show the levels.
SPEECH_ABOVE_NOISE = 10  # dB
# A whisper at arm's length was measured at only 8-9 dB above a -49.5 dBFS room.
DICTATION_ABOVE_NOISE = 5  # dB
SPEECH_LEVEL_MIN = 0.001  # -60 dBFS: never trigger on a mic that's nearly silent
SPEECH_LEVEL_MAX = 0.01  # -40 dBFS: never stricter than this, even in a loud room
SPEECH_FRAMES = 3
FRAME = SAMPLE_RATE // 20
PRE_ROLL = int(0.15 * SAMPLE_RATE)  # keep the soft start of the first word

PAUSE_SECONDS = 0.7  # this much quiet ends a line
# When it can be told how likely someone has finished (Segmenter's `ended`): this
# much quiet is enough if they surely have, and it takes this much if they've
# stopped mid-sentence. Measured 2026-12-25 on 370 recordings of people: lines
# ended 0.3 s sooner, with 94 cuts inside them where a fixed pause made 70.
QUICK_PAUSE_SECONDS = 0.3
HOLD_SECONDS = 1.3
SURELY_ENDED = 0.9  # chance
NOT_ENDED = 0.5
MAX_UTTERANCE_SECONDS = 30  # a line never runs longer than this
CUT_SEARCH_SECONDS = 5  # when cutting a long line, look for the quietest spot in the last this-many seconds
TRAILING_QUIET = int(0.2 * SAMPLE_RATE)  # quiet kept after the last word
BACKGROUND_FRAMES = 3 * SAMPLE_RATE // FRAME  # the background is the last 3 s
BACKGROUND_MIN_FRAMES = 10  # fewer than this and we don't trust the background yet
# The background is measured between lines, so it can go stale: call audio
# arriving after the exact zeros of a call not yet joined, or the room getting
# noisier mid-line. The gaps between words still sit at the noise floor, so
# the quietest few frames of the last 3 s, talk included, are a floor the
# background is never taken to be below. Without it no pause would count and
# lines would run to the 30 s limit.
FLOOR_PERCENTILE = 5


def speech_level(noise, above=SPEECH_ABOVE_NOISE):
    """Loudness that counts as speech: `above` dB over the room's background
    loudness (or None if it isn't known yet)."""
    if noise is None:
        return SPEECH_LEVEL_MAX
    return float(np.clip(noise * 10 ** (above / 20), SPEECH_LEVEL_MIN, SPEECH_LEVEL_MAX))


def speech_start(audio, level):
    """Sample index where speech begins, or None if it's all quiet so far."""
    n = len(audio) // FRAME
    if n < SPEECH_FRAMES:
        return None
    rms = np.sqrt(np.mean(audio[: n * FRAME].reshape(n, FRAME) ** 2, axis=1))
    loud = rms > level
    run = np.convolve(loud, np.ones(SPEECH_FRAMES, dtype=int), mode="valid")
    hits = np.flatnonzero(run == SPEECH_FRAMES)
    return max(0, hits[0] * FRAME - PRE_ROLL) if len(hits) else None


def loudest_run(audio):
    """The highest `level` speech_start() would still find speech at: the
    loudest stretch of SPEECH_FRAMES frames, by its quietest frame."""
    n = len(audio) // FRAME
    if n < SPEECH_FRAMES:
        return 0.0
    rms = np.sqrt(np.mean(audio[: n * FRAME].reshape(n, FRAME) ** 2, axis=1))
    runs = np.lib.stride_tricks.sliding_window_view(rms, SPEECH_FRAMES).min(axis=1)
    return float(runs.max())


class Utterance(NamedTuple):
    speaker: str
    start: float  # Unix time
    end: float
    audio: np.ndarray  # float32


class Segmenter:
    """Cuts one side of a call into lines, at pauses. Feed it audio as it arrives."""

    def __init__(self, speaker, ended=None):
        """`ended(audio)`: how likely (0 to 1) someone has finished what they
        were saying, or None when it can't be told."""
        self.speaker = speaker
        self.ended = ended
        self.partial = np.zeros(0, dtype=np.float32)  # the end of the audio that isn't a whole frame yet
        self.fed = 0  # samples fed so far, including the partial frame
        self.now = 0.0  # Unix time of the last sample fed
        self.frames_done = 0
        self.background = []  # RMS of the last few frames, for the room's noise level
        self.everything = []  # RMS of the last few frames, talk included, for the floor inside a line
        self.recent = []  # the last few frames, to give a line its soft start
        self.reset_line()

    def reset_line(self):
        self.talking = False
        self.frames = []  # the line so far, one array per frame
        self.rms = []
        self.start_index = 0  # sample index of the line's first sample
        self.level = 0.0  # set when the line starts; only rises while it's open (see FLOOR_PERCENTILE)
        self.loud_run = 0
        self.quiet_run = 0
        self.pause = PAUSE_SECONDS  # the quiet that ends it, for the pause it's in
        self.asked = 0  # frames of quiet when that was last looked at

    def pause_needed(self):
        """How much quiet ends the line, from how its last words sound."""
        chance = self.ended(np.concatenate(self.frames)) if self.ended and self.frames else None
        if chance is None:
            return PAUSE_SECONDS
        if chance < NOT_ENDED:
            return HOLD_SECONDS
        return QUICK_PAUSE_SECONDS if chance >= SURELY_ENDED else PAUSE_SECONDS

    def time_of(self, index):
        """Unix time of a sample, from how many samples were fed after it."""
        return self.now - (self.fed - index) / SAMPLE_RATE

    @property
    def open_since(self):
        return self.time_of(self.start_index) if self.talking else None

    def feed(self, chunk, now):
        self.partial = np.concatenate([self.partial, chunk.astype(np.float32, copy=False)])
        self.fed += len(chunk)
        self.now = now
        out = []
        n = len(self.partial) // FRAME
        for i in range(n):
            self.frame(self.partial[i * FRAME : (i + 1) * FRAME], out)
        self.partial = self.partial[n * FRAME :]
        return out

    def flush(self, now):
        # `now` is deliberately unused: the line's audio ends at the last sample fed, and its time is already known
        out = []
        if self.talking:
            self.finish(out)
        self.reset_line()
        self.recent = []
        return out

    def frame(self, audio, out):
        rms = float(np.sqrt(np.mean(audio**2)))
        self.frames_done += 1
        self.everything.append(rms)
        del self.everything[:-BACKGROUND_FRAMES]
        if self.talking:
            self.frames.append(audio)
            self.rms.append(rms)
            level = self.speech_level_now()
            if level > self.level:
                self.level = level
                self.count_quiet_tail()  # frames already in the line may count as quiet now
            else:
                self.quiet_run = self.quiet_run + 1 if rms <= self.level else 0
            # Looked at twice in a pause: with more quiet it's surer.
            for seconds in (QUICK_PAUSE_SECONDS, PAUSE_SECONDS):
                frames = round(seconds * SAMPLE_RATE / FRAME)
                if self.asked < frames <= self.quiet_run:
                    self.asked, self.pause = self.quiet_run, self.pause_needed()
            if not self.quiet_run:
                self.asked, self.pause = 0, PAUSE_SECONDS
            if self.quiet_run * FRAME >= self.pause * SAMPLE_RATE:
                self.finish(out)
                self.reset_line()
                self.recent = []
            elif len(self.frames) * FRAME >= MAX_UTTERANCE_SECONDS * SAMPLE_RATE:
                self.cut(out)
        else:
            level = self.speech_level_now()
            self.recent.append(audio)
            del self.recent[: -(SPEECH_FRAMES + -(-PRE_ROLL // FRAME))]
            self.loud_run = self.loud_run + 1 if rms > level else 0
            if self.loud_run >= SPEECH_FRAMES:
                audio_so_far = np.concatenate(self.recent)
                keep = min(len(audio_so_far), SPEECH_FRAMES * FRAME + PRE_ROLL)
                self.frames = list(audio_so_far[len(audio_so_far) - keep :].reshape(-1, FRAME))
                self.rms = [float(np.sqrt(np.mean(f**2))) for f in self.frames]
                self.start_index = self.frames_done * FRAME - keep
                self.level = level
                self.quiet_run = 0
                self.talking = True
            else:
                self.background.append(rms)  # only quiet, idle frames: speech would raise the noise level
                del self.background[:-BACKGROUND_FRAMES]

    def speech_level_now(self):
        """Loudness that counts as speech, from the background: the quiet end
        of the idle frames, or the floor under the talk if that's louder (an
        idle background measured before the call audio arrived is too low)."""
        if len(self.background) < BACKGROUND_MIN_FRAMES:
            return speech_level(None)
        idle = float(np.percentile(self.background, 20))
        floor = float(np.percentile(self.everything, FLOOR_PERCENTILE))
        return speech_level(max(idle, floor))

    def emit(self, audio, start_index, out):
        """Add a line to `out`, unless it's too short to be speech."""
        if len(audio) >= MIN_SECONDS * SAMPLE_RATE:
            out.append(Utterance(self.speaker, self.time_of(start_index),
                                 self.time_of(start_index + len(audio)), audio))

    def finish(self, out):
        """End the line in progress, trimming the quiet that ended it."""
        audio = np.concatenate(self.frames)
        trim = max(0, self.quiet_run * FRAME - TRAILING_QUIET)
        self.emit(audio[: len(audio) - trim], self.start_index, out)

    def cut(self, out):
        """The line hit the length limit: end it at its quietest moment and carry on with the rest."""
        search = CUT_SEARCH_SECONDS * SAMPLE_RATE // FRAME
        first = max(1, len(self.frames) - search)  # never leave an empty head
        quietest = first + int(np.argmin(self.rms[first:]))
        head = np.concatenate(self.frames[: quietest + 1])
        self.emit(head, self.start_index, out)
        self.frames = self.frames[quietest + 1 :]
        self.rms = self.rms[quietest + 1 :]
        self.start_index += len(head)
        self.count_quiet_tail()

    def count_quiet_tail(self):
        """How many frames at the end of the line are quiet."""
        self.quiet_run = 0
        for r in reversed(self.rms):
            if r > self.level:
                break
            self.quiet_run += 1
