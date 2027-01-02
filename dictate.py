"""Hold-to-talk dictation that runs entirely on this Mac.

Hold fn and speak: a small box at the bottom of the screen shows the
words as you say them. Let go and the text is typed wherever your cursor is.
Meeting notes (menu bar icon) write down both sides of a call in a window.
Run with:  uv run dictate.py   (or open Transcriber.app, see build_app.sh)
"""

import collections
import ctypes
import gc
import os
import pathlib
import queue
import re
import signal
import sys
import subprocess
import threading
import traceback
import time
from datetime import datetime

import AppKit
import HIServices
import mlx.core as mx
import Quartz
import numpy as np
import objc
import sounddevice as sd
from huggingface_hub import snapshot_download
from parakeet_mlx import from_pretrained
from parakeet_mlx.audio import get_logmel
from PyObjCTools import AppHelper

from meeting import BOT, OWNER, Line, format_line, SilenceWatch, Transcript, default_file_name, is_claude_voice
import call_events
import call_log
import convose_app
import takes
import voice_notes
from dev_server import STARTING as DEV_STARTING, DevServer, TAB_RECONNECTS, code as tab_code, open_tab
from call_bot import LINE_SPEECH, CallBot
from card_voice import CardVoice
from meeting_claude import ROOM_KEEP, MeetingClaude, fix_name
from meeting_task import TaskRunner
from meeting_voice import CHOICES, LineSpeech, Voice
from voice_log import VoiceLog
from meeting_window import MeetingWindow
from main_window import BAR_SPACE, MainWindow
from speech import (
    DICTATION_ABOVE_NOISE, MIN_SECONDS, SAMPLE_RATE, Segmenter, loudest_run, speech_level, speech_start,
)
from system_audio import SystemAudio

WORDS_FILE = pathlib.Path(__file__).with_name("words.txt")
# Pick one in the menu bar icon → Model; the choice is remembered.
MODELS = {
    "accurate": ("mlx-community/parakeet-tdt-0.6b-v3", "Accurate: 25 languages (1.2 GB)"),
    "light": ("mlx-community/parakeet-tdt_ctc-110m", "Light: English only (240 MB)"),
}
SETTINGS = AppKit.NSUserDefaults.alloc().initWithSuiteName_("local.transcriber.settings")  # not the app's own id: macOS refuses that
FN_KEYCODE = 63  # the fn / Globe key
FN_FLAG = AppKit.NSEventModifierFlagFunction
V_KEYCODE = 9  # the V key, for ⌘V
PASTE_WAIT = 8  # seconds an app gets to paste before the text is left on the clipboard
DELETE_KEYCODE = 51  # backspace
MODIFIER_FLAGS = (
    Quartz.kCGEventFlagMaskCommand | Quartz.kCGEventFlagMaskShift | Quartz.kCGEventFlagMaskControl
    | Quartz.kCGEventFlagMaskAlternate | Quartz.kCGEventFlagMaskSecondaryFn
)
MIC_CHECK_EVERY = 1  # seconds between checks that the mic is still sending audio
MIC_SILENT_FOR = 2  # no audio for this long means the mic stream died
MIC_BLOCK = SAMPLE_RATE // 100  # 10 ms chunks; left to itself PortAudio picks 1 ms ones after a reopen
LIVE_EVERY = 0.25  # seconds between live updates
# The live preview re-reads only about this many seconds, so it doesn't slow
# down as you keep talking. The final pass still reads the whole recording.
LIVE_WINDOW = 10
WAVE_BARS = 20
WAVE_EVERY = 1 / 24  # seconds per bar; the bars cover the last ~0.8 s
# Seconds to keep the speech model (~1.2 GB) in memory after you finish talking.
# 0 frees it straight away; it reloads in under a second next time you hold fn,
# while the mic already records, so nothing you say is lost.
KEEP_MODEL_LOADED = 0
NOISE_SECONDS = 3  # how much of the mic, while fn is up, the background is taken from
SILENT_OTHER_SIDE = (
    "Not hearing the other side of the call. If they're talking, turn on Transcriber "
    "in System Settings → Privacy & Security → Screen & System Audio Recording."
)
LOADING_MODEL = "Loading the model…"
# restart.sh makes this just before it quits Transcriber (see should_quit).
RESTART_FLAG = pathlib.Path.home() / ".transcriber-restarting"
VOICE_NOTE_WAIT = 30  # seconds for the worker to write down a voice message someone sent ClaudeBot
ROOM_HEARD = 50  # room notes kept for a call ClaudeBot added later
FINISHING = "Finishing…"
FLUSH = "flush"  # in Meeting.raw: end both sides' lines now, the window is closing
FLUSHED = "flushed"  # in Meeting.utterances: every line from before the close is ahead of this


def chosen_model():
    key = SETTINGS.stringForKey_("model")
    return key if key in MODELS else "accurate"


def downloaded(key):
    """The model's folder on disk, or None if it hasn't been downloaded yet."""
    try:
        return snapshot_download(MODELS[key][0], local_files_only=True)
    except Exception:
        return None


def load_model(key):
    """From disk without asking the internet once downloaded; else download it."""
    return from_pretrained(downloaded(key) or MODELS[key][0])


def load_words():
    """Read `wrong -> right` lines from words.txt."""
    fixes = []
    try:
        lines = WORDS_FILE.read_text().splitlines()
    except FileNotFoundError:
        return fixes
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "->" not in line:
            continue
        wrong, right = (part.strip() for part in line.split("->", 1))
        if wrong:
            pattern = re.compile(r"(?<!\w)" + re.escape(wrong).replace(r"\ ", r"\s+") + r"(?!\w)", re.I)
            fixes.append((pattern, right))
    return fixes


def fix_words(text, fixes):
    for pattern, right in fixes:
        text = pattern.sub(right, text)
    return text


# "uh" and "um", with the comma or stop that belongs to them. Not "uh-huh".
HESITATION = re.compile(r"(^|[.?!]\s+)?(?:,\s*)?\b(?:uh|um|uhm|erm)\b(?!-)(?:[,.…]+)?\s*", re.IGNORECASE)
GERMAN = re.compile(r"\b(?:ich|und|nicht|uhr|wir|ist)\b", re.IGNORECASE)  # "um" is a word there


def drop_hesitations(text):
    """Dictation without its "uh"s and "um"s."""
    if GERMAN.search(text):
        return text
    while True:
        found = HESITATION.search(text)
        if found is None:
            return text.strip()
        before, after = text[:found.start()] + (found[1] or ""), text[found.end():]
        if found[1] is not None:  # it began the sentence: the next word does now
            after = after[:1].upper() + after[1:]
        elif before and after and not before.endswith(" ") and after[0] not in ".,?!":
            before += " "
        elif after[:1] in tuple(".,?!"):
            before = before.rstrip()
        text = before + after


DICTATED_SPEECH = 0.01  # seconds: holding fn is meant, so any speech at all counts
GUESS_WORDS = 3  # words: what the model makes of a noise is this short


def is_guess(text, audio, line_speech, enough=LINE_SPEECH):
    """A word or two with no speech in the audio: made up from a noise
    ("Yeah.", "Mm-hmm."). Anything longer is taken as said, so a whisper the
    speech check can't hear isn't lost. `enough`: seconds of speech to believe it."""
    if not text or len(text.split()) > GUESS_WORDS:
        return False
    try:
        # Made loud first: Silero hears no speech in a word said quietly.
        speech = line_speech(audio * (0.5 / max(float(np.abs(audio).max()), 1e-6)))
    except Exception as error:
        print(f"[gate] speech check failed: {error}", flush=True)
        return False
    if speech >= enough:
        return False
    print(f"[gate] left out, only {speech:.2f}s of speech in it: {text!r}", flush=True)
    return True


def drop_full_stop(text):
    """Dictation doesn't end on a full stop: it reads as curt. ? and ! stay.
    The next take puts it back if it carries straight on (carries_on)."""
    return text[:-1] if text.endswith(".") and not text.endswith("..") else text


def touched_at():
    """When you last pressed a real key or clicked (our own ⌘V doesn't count)."""
    return time.time() - min(
        Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateHIDSystemState, kind)
        for kind in (Quartz.kCGEventKeyDown, Quartz.kCGEventLeftMouseDown)
    )


def key_pressed_at():
    """When you last pressed a real key."""
    return time.time() - Quartz.CGEventSourceSecondsSinceLastEventType(
        Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGEventKeyDown)


def clicks():
    """How many times the mouse has been clicked, ever."""
    return Quartz.CGEventSourceCounterForEventType(
        Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGEventLeftMouseDown)


def carries_on(text, unstopped_at, touched):
    """Whether this take is a new sentence right behind the last one, which was
    pasted at `unstopped_at` without its full stop (0 if it had none to lose)."""
    return touched < unstopped_at and not text[0].islower()


def transcribe(model, audio):
    """Same as model.transcribe(file), but straight from memory, so no ffmpeg."""
    mel = get_logmel(mx.array(audio, dtype=mx.float32), model.preprocessor_config)
    return model.generate(mel)[0].text.strip()


def control_held():
    """Whether Control is down right now: read live, so it works when the fn
    key-up was swallowed too. Held as fn comes up means "send to Claude"."""
    flags = Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)
    return bool(flags & Quartz.kCGEventFlagMaskControl)


def fn_held():
    """Whether fn is physically down right now, whatever events we got."""
    flags = Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)
    return bool(flags & Quartz.kCGEventFlagMaskSecondaryFn)


def same_word(a, b):
    return re.sub(r"\W", "", a.lower()) == re.sub(r"\W", "", b.lower())


def timed_words(model, audio, offset):
    """[word, start, end] for each word, in seconds, `offset` added to the times."""
    mel = get_logmel(mx.array(audio, dtype=mx.float32), model.preprocessor_config)
    words = []
    for token in model.generate(mel)[0].tokens:
        if token.text.startswith(" ") or not words:
            words.append([token.text.strip(), token.start + offset, token.end + offset])
        else:
            words[-1][0] += token.text
            words[-1][2] = token.end + offset
    return words


def drop_guesses(words, spoken):
    """When the audio stops mid-word, the model makes up an ending ("…is that
    the next one is a good idea") and squeezes it into the last instant: words
    that take no time at all. Real words last at least one 80 ms frame. Cut from
    the first such word near the end, so made-up words never flash on screen."""
    for i, (_, start, end) in enumerate(words):
        if end - start < 0.01 and start > spoken - 1.0:
            return words[:i]
    return words


class LivePreview:
    """Words that come out the same in two passes in a row get locked, so the
    preview stops rewriting them; only the newest words stay unsure (grey).
    Each pass re-reads just the last LIVE_WINDOW seconds, plus a little before
    the last locked word, so it stays quick however long you talk."""

    def __init__(self):
        self.locked = []  # settled words
        self.locked_until = 0.0  # seconds into the speech where they end
        self.previous = []  # last pass's words after the locked ones

    def update(self, model, speech):
        spoken = len(speech) / SAMPLE_RATE
        start = max(0.0, min(spoken - LIVE_WINDOW, self.locked_until - 1.0))
        words = drop_guesses(timed_words(model, speech[int(start * SAMPLE_RATE) :], start), spoken)
        # Skip words already locked (or cut off at the window's start). Their
        # times shift a little between passes, so match the last locked words
        # by text; fall back to time if they don't line up.
        new = [w for w in words if (w[1] + w[2]) / 2 > self.locked_until - 0.4]
        for j in range(min(len(new), len(self.locked), 5), 0, -1):
            if all(same_word(a, b[0]) for a, b in zip(self.locked[-j:], new[:j])):
                new = new[j:]
                break
        else:
            new = [w for w in new if (w[1] + w[2]) / 2 > self.locked_until]
        k = 0
        while k < min(len(new), len(self.previous)) and same_word(new[k][0], self.previous[k][0]):
            k += 1
        if k:
            self.locked += [w[0] for w in new[:k]]
            self.locked_until = new[k - 1][2]
        self.previous = new[k:]
        return self.locked, [w[0] for w in new[k:]]


TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}


def front_app():
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    return HIServices.AXUIElementCreateApplication(app.processIdentifier()) if app else None


def wake_accessibility():
    """Electron/Chrome apps only report their text fields once asked to; ask
    when fn goes down so the answer is ready by the time we paste. Electron
    understands AXManualAccessibility; Chrome refuses it and needs
    AXEnhancedUserInterface (which it obeys even though it reports an error).
    The other way round is avoided: AXEnhancedUserInterface makes some apps'
    windows animate when moved or resized."""
    app = front_app()
    if app is None:
        return
    err = HIServices.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)
    if err == HIServices.kAXErrorAttributeUnsupported:
        HIServices.AXUIElementSetAttributeValue(app, "AXEnhancedUserInterface", True)


def text_field_focused():
    """True if the cursor is in something you can type into, False if not,
    None if the app won't say (Chrome often hides its pages from Accessibility)."""
    app = front_app()
    if app is None:
        return None
    err, el = HIServices.AXUIElementCopyAttributeValue(app, "AXFocusedUIElement", None)
    if err or el is None:
        return None
    err, role = HIServices.AXUIElementCopyAttributeValue(el, "AXRole", None)
    if role in TEXT_ROLES:
        return True
    err, settable = HIServices.AXUIElementIsAttributeSettable(el, "AXValue", None)
    if not err and settable:
        return True
    # Inside a rich-text editor on a web page (contenteditable)
    err, ancestor = HIServices.AXUIElementCopyAttributeValue(el, "AXEditableAncestor", None)
    return not err and ancestor is not None


def save_clipboard(board):
    """Everything on the clipboard in every form it's offered, so an image or
    a copied file comes back too, not just text."""
    saved = []
    for item in board.pasteboardItems() or []:
        forms = {}
        for kind in item.types():
            data = item.dataForType_(kind)
            if data is not None:
                forms[kind] = data
        saved.append(forms)
    return saved


def restore_clipboard(board, saved):
    board.clearContents()
    items = []
    for forms in saved:
        item = AppKit.NSPasteboardItem.alloc().init()
        for kind, data in forms.items():
            item.setData_forType_(data, kind)
        items.append(item)
    if items:
        board.writeObjects_(items)


class PastedText(AppKit.NSObject, protocols=[objc.protocolNamed("NSPasteboardItemDataProvider")]):
    """Text on the clipboard that knows when an app has read it: macOS asks
    for it (on the main thread) only once something pastes."""

    def initWithText_(self, text):
        self = objc.super(PastedText, self).init()
        self.text = text
        self.read = threading.Event()
        return self

    def pasteboard_item_provideDataForType_(self, board, item, kind):
        item.setString_forType_(self.text, kind)
        self.read.set()


def type_text(text, keep_on_clipboard=False, board=None, backspace=False):
    """Paste text at the cursor, then put the old clipboard back unless
    keep_on_clipboard (the text may not have landed anywhere).
    `backspace`: first take out the space the last take ended on.
    False if no app picked the text up; it's left on the clipboard then."""
    board = board or AppKit.NSPasteboard.generalPasteboard()
    old = save_clipboard(board)
    board.clearContents()
    if keep_on_clipboard:
        board.setString_forType_(text, AppKit.NSPasteboardTypeString)
    else:
        pasted = PastedText.alloc().initWithText_(text)
        item = AppKit.NSPasteboardItem.alloc().init()
        item.setDataProvider_forTypes_(pasted, [AppKit.NSPasteboardTypeString])
        board.writeObjects_([item])
    ours = board.changeCount()
    # ⌘V with exactly ⌘ held. fn is often already down again for the next
    # take, and a keystroke that picked it up (as AppleScript's does) would be
    # fn⌘V, which apps don't treat as Paste.
    source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
    keys = [(DELETE_KEYCODE, 0)] if backspace else []
    for key, flags in keys + [(V_KEYCODE, Quartz.kCGEventFlagMaskCommand)]:
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(source, key, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGSessionEventTap, event)
    if keep_on_clipboard:
        return True
    # The app reads the clipboard whenever it gets round to the ⌘V, seconds
    # later on a busy Mac. Putting the old one back before that loses the text.
    start = time.time()
    landed = pasted.read.wait(PASTE_WAIT)
    if landed:
        if time.time() - start > 1:
            print(f"[paste] the app took {time.time() - start:.1f}s to paste", flush=True)
        time.sleep(1.5)  # it may read it more than once
    # Unless you copied something else in the meantime.
    if board.changeCount() != ours:
        return True
    if landed:
        restore_clipboard(board, old)
    else:
        board.clearContents()
        board.setString_forType_(text, AppKit.NSPasteboardTypeString)
    return landed


def db(rms):
    return f"{20 * np.log10(max(rms, 1e-9)):.1f} dBFS"


def loudness(rms):
    """0..1 for the wave bars: room noise stays flat, loud speech fills them."""
    db = 20 * np.log10(max(rms, 1e-6))
    return min(1.0, max(0.0, (db + 55) / 40))


class WaveView(AppKit.NSView):
    """Bars that follow how loud you're talking, newest on the right."""

    def initWithFrame_(self, frame):
        self = objc.super(WaveView, self).initWithFrame_(frame)
        if self is not None:
            self.levels = [0.0] * WAVE_BARS
        return self

    @objc.python_method
    def push(self, level):
        self.levels = self.levels[1:] + [level]
        self.setNeedsDisplay_(True)

    @objc.python_method
    def clear(self):
        self.levels = [0.0] * WAVE_BARS
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        width, height = self.bounds().size
        step = width / WAVE_BARS
        bar = step * 0.6
        AppKit.NSColor.whiteColor().set()
        for i, level in enumerate(self.levels):
            h = max(bar, level * height)
            x = i * step + (step - bar) / 2
            AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                ((x, (height - h) / 2), (bar, h)), bar / 2, bar / 2
            ).fill()


class Overlay:
    """A floating box at the bottom of the screen that never takes focus."""

    WIDTH, HEIGHT = 640, 64  # smallest size; it grows to fit the text
    PAD, WAVE_WIDTH = 18, 70
    MARGIN = 40  # gap to the screen edges once it's as wide as it gets
    MAX_HEIGHT = 0.6  # of the screen; past this the oldest words scroll off
    BOTTOM = 120  # pt above the screen's bottom edge: over the window's bar, not on it
    LIVE_WIDTH = 1100  # the box keeps this width for the whole dictation, Listening… included

    def __init__(self):
        style = AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel
        self.panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (self.WIDTH, self.HEIGHT)), style, AppKit.NSBackingStoreBuffered, False
        )
        self.panel.setLevel_(AppKit.NSStatusWindowLevel)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(AppKit.NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setIgnoresMouseEvents_(True)
        self.panel.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            | AppKit.NSWindowCollectionBehaviorStationary
        )

        view = self.panel.contentView()
        view.setWantsLayer_(True)
        view.layer().setCornerRadius_(10)
        view.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.08, 0.97))

        self.wave = WaveView.alloc().initWithFrame_(
            ((self.PAD, (self.HEIGHT - 32) / 2), (self.WAVE_WIDTH, 32))
        )
        self.wave.setHidden_(True)
        view.addSubview_(self.wave)

        self.label = AppKit.NSTextField.wrappingLabelWithString_("")
        self.label.setMaximumNumberOfLines_(0)
        view.addSubview_(self.label)
        self.shown = 0
        self.timer = None
        self.live = False  # True from listen() until hide() or notice(): steady live width
        self.top = False  # a notice() shown under the menu bar

    @staticmethod
    def styled(text, draft=""):
        """White text, then `draft` (words that may still change) in grey."""
        font = AppKit.NSFont.systemFontOfSize_(15)
        out = AppKit.NSMutableAttributedString.alloc().init()
        for part, alpha in ((text, 1.0), (draft, 0.45)):
            if part:
                if out.length():
                    part = " " + part
                color = AppKit.NSColor.whiteColor().colorWithAlphaComponent_(alpha)
                out.appendAttributedString_(
                    AppKit.NSAttributedString.alloc().initWithString_attributes_(
                        part, {AppKit.NSFontAttributeName: font, AppKit.NSForegroundColorAttributeName: color}
                    )
                )
        return out

    def show(self, text, draft="", live=False):
        """Show all the text. Short messages size the box to fit, up to the screen
        edges; live words keep one steady width and only grow taller."""
        live = live or self.live
        self.shown += 1
        screen = AppKit.NSScreen.mainScreen().visibleFrame()
        left = self.PAD + (0 if self.wave.isHidden() else self.WAVE_WIDTH + 14)
        cell = self.label.cell()
        while True:
            self.label.setAttributedStringValue_(self.styled(text, draft))
            one_line = cell.cellSizeForBounds_(((0, 0), (1e5, 1e5))).width
            if live:
                width = min(self.LIVE_WIDTH, screen.size.width - 2 * self.MARGIN)
            else:
                width = min(max(self.WIDTH, left + one_line + self.PAD + 4), screen.size.width - 2 * self.MARGIN)
            text_width = width - left - self.PAD
            text_height = cell.cellSizeForBounds_(((0, 0), (text_width, 1e5))).height
            if text_height + 2 * self.PAD <= screen.size.height * self.MAX_HEIGHT or len(text.split()) < 2:
                break
            text = "…" + " ".join(text.split()[max(1, len(text.split()) // 10):])
        height = max(self.HEIGHT, text_height + 2 * self.PAD)
        x = screen.origin.x + (screen.size.width - width) / 2
        # From the bottom: clear of the window's bar of buttons.
        y = screen.origin.y + (screen.size.height - height - 12 if self.top else self.BOTTOM)
        self.panel.setFrame_display_(((x, y), (width, height)), True)
        self.label.setFrame_(((left, (height - text_height) / 2), (text_width, text_height)))
        self.wave.setFrameOrigin_((self.PAD, height - (self.HEIGHT + 32) / 2))  # level with the first line
        if not self.panel.isVisible():
            self.panel.orderFrontRegardless()

    def listen(self, take_level):
        """Show moving waves while you hold fn; take_level() is the loudness since last call."""
        self.wave.clear()
        self.wave.setHidden_(False)
        self.live = True  # the box opens at its steady width and keeps it
        self.top = False
        self.show("Listening…")
        if self.timer is None:
            self.timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                WAVE_EVERY, True, lambda timer: self.wave.push(loudness(take_level()))
            )

    def stop_waves(self):
        if self.timer is not None:
            self.timer.invalidate()
            self.timer = None
        self.wave.clear()

    def notice(self, text, seconds=3, top=False):
        """Show a message, then hide it unless something newer replaced it.
        top puts it just under the menu bar instead of the bottom."""
        self.stop_waves()
        self.live = False
        self.top = top
        self.wave.setHidden_(True)
        self.show(text)
        token = self.shown
        AppHelper.callLater(seconds, lambda: self.shown == token and self.hide())

    def hide(self):
        self.stop_waves()
        self.live = False
        self.top = False
        self.panel.orderOut_(None)


ACCESSIBILITY_SETTINGS = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"


class MenuActions(AppKit.NSObject):
    def meetingNotes_(self, sender):
        self.dictation.meeting_notes()

    def openWindow_(self, sender):
        self.dictation.main_window.show()

    def editWords_(self, sender):
        subprocess.run(["open", "-t", str(WORDS_FILE)])

    def restart_(self, sender):
        """Cmd+R: the same as restart.sh, which waits for this one to quit."""
        subprocess.Popen([str(pathlib.Path(__file__).parent / "restart.sh")], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def openAccessibility_(self, sender):
        subprocess.run(["open", ACCESSIBILITY_SETTINGS])

    def chooseModel_(self, sender):
        SETTINGS.setObject_forKey_(sender.representedObject(), "model")
        self.menu_bar.show_model()
        self.dictation.events.put("switch")  # downloads it now if it's new


class AppDelegate(AppKit.NSObject):
    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, has_windows):
        # Opening the app again (Dock, Spotlight) while it runs: say it's on,
        # and bring back its window.
        self.dictation.announce()
        self.dictation.main_window.show()
        return False

    def applicationShouldTerminate_(self, app):
        return self.dictation.should_quit()

    def applicationWillTerminate_(self, notification):
        # The last step before AppKit calls exit(), which takes PyTorch apart
        # while the bot tab's audio may still be going through its speech check:
        # that crashed ("quit unexpectedly") and held up Cmd+R (2026-12-23).
        sys.stdout.flush()
        os._exit(0)


def build_main_menu(actions):
    """The Transcriber menu at the top left, with Quit (Cmd+Q), and an Edit menu."""
    main = AppKit.NSMenu.alloc().init()
    app_item = main.addItemWithTitle_action_keyEquivalent_("Transcriber", None, "")
    menu = AppKit.NSMenu.alloc().initWithTitle_("Transcriber")
    words = menu.addItemWithTitle_action_keyEquivalent_("Edit word list…", "editWords:", "")
    words.setTarget_(actions)
    menu.addItem_(AppKit.NSMenuItem.separatorItem())
    restart = menu.addItemWithTitle_action_keyEquivalent_("Restart Transcriber", "restart:", "r")
    restart.setTarget_(actions)
    menu.addItemWithTitle_action_keyEquivalent_("Quit Transcriber", "terminate:", "q")
    app_item.setSubmenu_(menu)

    # Copy and Select All in the meeting notes, and typing in the save panel,
    # only work through these: AppKit finds Cmd+C and the rest in the menus,
    # by what the key types on any keyboard layout. No target, so each goes
    # to whatever has the focus.
    edit_item = main.addItemWithTitle_action_keyEquivalent_("Edit", None, "")
    edit = AppKit.NSMenu.alloc().initWithTitle_("Edit")
    edit.addItemWithTitle_action_keyEquivalent_("Undo", "undo:", "z")
    edit.addItem_(AppKit.NSMenuItem.separatorItem())
    edit.addItemWithTitle_action_keyEquivalent_("Cut", "cut:", "x")
    edit.addItemWithTitle_action_keyEquivalent_("Copy", "copy:", "c")
    edit.addItemWithTitle_action_keyEquivalent_("Paste", "paste:", "v")
    edit.addItemWithTitle_action_keyEquivalent_("Select All", "selectAll:", "a")
    edit.addItem_(AppKit.NSMenuItem.separatorItem())
    for title, key, action in (("Find…", "f", AppKit.NSTextFinderActionShowFindInterface),
                               ("Find Next", "g", AppKit.NSTextFinderActionNextMatch),
                               ("Find Previous", "G", AppKit.NSTextFinderActionPreviousMatch)):
        edit.addItemWithTitle_action_keyEquivalent_(title, "performTextFinderAction:", key).setTag_(action)
    edit_item.setSubmenu_(edit)
    return main


class MenuBar:
    """Microphone icon in the menu bar: status, meeting notes, word list, quit."""

    def __init__(self):
        self.actions = MenuActions.alloc().init()
        self.item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(
            AppKit.NSVariableStatusItemLength
        )
        self.listening = False
        self.in_meeting = False
        self.show_icon()

        menu = AppKit.NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        self.status = menu.addItemWithTitle_action_keyEquivalent_("Loading…", None, "")
        self.status.setEnabled_(False)
        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        self.meeting_item = menu.addItemWithTitle_action_keyEquivalent_("Start meeting notes", "meetingNotes:", "")
        self.meeting_item.setTarget_(self.actions)
        window_item = menu.addItemWithTitle_action_keyEquivalent_("Open Transcriber", "openWindow:", "")
        window_item.setTarget_(self.actions)
        words = menu.addItemWithTitle_action_keyEquivalent_("Edit word list…", "editWords:", "")
        words.setTarget_(self.actions)

        model_item = menu.addItemWithTitle_action_keyEquivalent_("Model", None, "")
        models = AppKit.NSMenu.alloc().initWithTitle_("Model")
        self.model_items = {}
        for key, (_, label) in MODELS.items():
            item = models.addItemWithTitle_action_keyEquivalent_(label, "chooseModel:", "")
            item.setTarget_(self.actions)
            item.setRepresentedObject_(key)
            self.model_items[key] = item
        model_item.setSubmenu_(models)
        self.show_model()

        menu.addItem_(AppKit.NSMenuItem.separatorItem())
        menu.addItemWithTitle_action_keyEquivalent_("Quit Transcriber", "terminate:", "q")
        self.item.setMenu_(menu)

    def show_model(self):
        for key, item in self.model_items.items():
            item.setState_(AppKit.NSControlStateValueOn if key == chosen_model() else AppKit.NSControlStateValueOff)

    def set_listening(self, listening):
        self.listening = listening
        self.show_icon()

    def set_meeting(self, running):
        self.in_meeting = running
        self.meeting_item.setTitle_("Show meeting notes" if running else "Start meeting notes")
        self.show_icon()

    def show_icon(self):
        # A meeting records all along, so its icon shows whenever fn isn't held.
        name = "mic.fill" if self.listening else "waveform" if self.in_meeting else "mic"
        image = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "Transcriber")
        image.setTemplate_(True)
        self.item.button().setImage_(image)

    def set_status(self, text, opens_settings=False):
        self.status.setTitle_(text)
        self.status.setEnabled_(opens_settings)
        self.status.setAction_("openAccessibility:" if opens_settings else None)
        self.status.setTarget_(self.actions if opens_settings else None)


CORE_AUDIO = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")


def default_input():
    """The id of the mic macOS is using now, or None. Asked of macOS itself:
    PortAudio only looks when it starts up."""
    # kAudioHardwarePropertyDefaultInputDevice, global scope, of the system object (1)
    address = (ctypes.c_uint32 * 3)(*(int.from_bytes(code, "big") for code in (b"dIn ", b"glob")), 0)
    device, size = ctypes.c_uint32(0), ctypes.c_uint32(4)
    error = CORE_AUDIO.AudioObjectGetPropertyData(
        ctypes.c_uint32(1), address, ctypes.c_uint32(0), None, ctypes.byref(size), ctypes.byref(device))
    return device.value or None if error == 0 else None


class Microphone:
    """Keeps a mic stream open on the current default input.

    Sleep, waking up, or a headset going can quietly kill the stream (PortAudio
    just logs an AUHAL error), so we notice when audio stops arriving and open
    it again. A headset coming doesn't: the old mic just carries on, so we also
    look at which one macOS is using. Main thread only.
    """

    def __init__(self, on_audio, busy=lambda: False):
        """`busy()`: someone is dictating, so this isn't the moment to change mics."""
        self.on_audio = on_audio
        self.busy = busy
        self.device = None  # the default input when the stream was opened
        self.name = None
        self.stream = None
        self.last_heard = time.monotonic()
        self.failing = False

    def callback(self, indata, frames, t, status):
        self.last_heard = time.monotonic()
        self.on_audio(indata, frames, t, status)

    def open(self):
        self.close()
        try:
            # PortAudio only looks for devices when it starts up, so restart
            # it to pick up whichever mic macOS is using now.
            sd._terminate()
            sd._initialize()
            self.device = default_input()
            self.stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=MIC_BLOCK,
                callback=self.callback,
            )
            self.stream.start()
            self.last_heard = time.monotonic()
            self.name = sd.query_devices(kind="input")["name"]
            print(f"Microphone: {self.name}", flush=True)
            self.failing = False
        except Exception as error:
            self.stream = None
            if not self.failing:
                print(f"Couldn't open the microphone ({error}); will keep trying.", flush=True)
            self.failing = True

    def close(self):
        if self.stream is not None:
            try:
                self.stream.close(ignore_errors=True)
            except Exception:
                pass
            self.stream = None

    def watch(self):
        """Reopen whenever no audio has arrived for a while or macOS uses another mic, and after every wake."""
        AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            MIC_CHECK_EVERY, True, lambda timer: self.check()
        )
        AppKit.NSWorkspace.sharedWorkspace().notificationCenter().addObserverForName_object_queue_usingBlock_(
            AppKit.NSWorkspaceDidWakeNotification, None, None, lambda note: self.open()
        )

    def check(self):
        moved = default_input() not in (None, self.device) and not self.busy()
        if self.stream is None or moved or time.monotonic() - self.last_heard > MIC_SILENT_FOR:
            self.open()


class Meeting:
    """One meeting: both sides of the call, cut into lines and written down.

    Audio arrives on the mic's and the helper's threads, which only queue it:
    they must never wait (and the helper's must never raise). A thread of the
    meeting's own cuts it into lines; the worker transcribes those between
    dictations; the window changes only on the main thread. `lock` keeps the
    two sides' cutting, the lines waiting for the worker and the transcript in
    step, so a Me line is never shown while the Them line it might echo is
    still on its way.
    """

    def __init__(self, dictation, window, command=None):
        self.dictation = dictation
        self.window = window
        self.started = datetime.now()
        self.me = Segmenter("Me")
        self.them = Segmenter("Them")
        self.raw = queue.Queue()  # (speaker, chunk, now), FLUSH from finish(), None from end()
        self.utterances = queue.Queue()  # Utterance, or FLUSHED
        self.transcript = Transcript()
        self.silence = SilenceWatch(self.started.timestamp())
        # Single use: a new one for every meeting.
        self.system_audio = SystemAudio(lambda chunk, now: self.feed("Them", chunk, now), self.on_problem, command)
        self.thread = threading.Thread(target=self.segment, daemon=True)
        self.lock = threading.Lock()
        self.pending = 0  # lines cut but not yet written down (or dropped)
        self.claude_said = []  # Claude's lines, waiting for the worker to write them down
        self.claude_spoken = []  # Claude's lines said aloud in the call, which come back as Them's
        self.call_heard = []  # Them lines the call ClaudeBot heard, waiting for the worker
        # Worker thread only, under the lock:
        self.waiting = []  # (number, Utterance) taken off `utterances`, not yet transcribed
        self.numbered = 0
        self.finish_before = None  # from FLUSHED: lines numbered below this come before the question
        # Main thread only:
        self.finishing = False  # from closing until the answer; Cancel goes back to recording
        self.asking = False
        self.ended = False
        self.status = None
        self.problem = None  # the last problem shown, shown again after Cancel
        self.claude = None  # the notes ClaudeBot (a MeetingClaude), on for the whole meeting
        self.tasks = None  # that invitation's TaskRunner
        # Notes from the Convose call (who is in it, who is speaking), as
        # (time, text), for a ClaudeBot invited later to catch up on. Under the lock.
        self.room_notes = collections.deque(maxlen=ROOM_KEEP)

    # Main thread
    def start(self):
        self.window.open(self.started)
        self.thread.start()
        self.system_audio.start()

    # Mic and helper threads
    def feed(self, speaker, chunk, now):
        self.raw.put((speaker, chunk, now))

    # Helper's thread
    def on_problem(self, text):
        self.dictation.ui(self.show_problem, text)

    # Segmenting thread
    def segment(self):
        checked = time.time()
        while True:
            try:
                item = self.raw.get(timeout=1)
            except queue.Empty:
                item = ()
            if item is None:
                return
            found = False
            warn = False
            heard = False
            # One bad chunk must not end this thread: lines would stop, and
            # closing would wait forever for FLUSHED. Log it and carry on.
            try:
                with self.lock:
                    if item == FLUSH:
                        try:
                            for segmenter in (self.them, self.me):
                                for utterance in segmenter.flush(time.time()):
                                    self.utterances.put(utterance)
                                    self.pending += 1
                        finally:
                            self.utterances.put(FLUSHED)
                            found = True
                    elif item:
                        speaker, chunk, now = item
                        segmenter = self.me if speaker == "Me" else self.them
                        them_talking = self.them.talking
                        for utterance in segmenter.feed(chunk, now):
                            self.utterances.put(utterance)
                            self.pending += 1
                            found = True
                        # Held Me lines may be shown once Them stops, even if
                        # what Them said was too short to become a line.
                        found = found or (them_talking and not self.them.talking)
                        if speaker == "Them":
                            news = self.silence.feed(chunk, now)
                            warn = news == "warn"
                            heard = news == "heard"
            except Exception:
                traceback.print_exc()
                sys.stderr.flush()
            # Also when no Them audio arrives at all (the helper isn't running).
            if time.time() - checked >= 1:
                checked = time.time()
                warn = self.silence.stale(checked) or warn
            if warn:
                self.dictation.ui(self.show_problem, SILENT_OTHER_SIDE)
            if heard:
                self.dictation.ui(self.clear_problem, SILENT_OTHER_SIDE)
            if found:
                self.dictation.events.put("meeting")

    # Worker thread, holding the lock
    def take_waiting(self):
        while True:
            try:
                item = self.utterances.get_nowait()
            except queue.Empty:
                return
            if isinstance(item, str):  # FLUSHED
                self.finish_before = self.numbered
            else:
                self.waiting.append((self.numbered, item))
                self.numbered += 1

    # Worker thread
    def has_work(self):
        with self.lock:
            self.take_waiting()
            return bool(self.waiting) or self.finish_before is not None

    # Worker thread
    def next_utterance(self):
        """The next line to transcribe: those the close is waiting for first,
        then Them before Me, so the Them line a Me line might echo is always
        written down first; then oldest first."""
        with self.lock:
            self.take_waiting()
            if not self.waiting:
                return None

            def order(i):
                number, utterance = self.waiting[i]
                later = self.finish_before is not None and number >= self.finish_before
                return later, utterance.speaker != "Them", number

            return self.waiting.pop(min(range(len(self.waiting)), key=order))[1]

    # Worker thread
    def write_down(self, utterance, text):
        """Add a transcribed line (if any); returns the lines to show now."""
        with self.lock:
            if utterance is not None:
                line = Line(utterance.speaker, utterance.start, utterance.end, text)
                if text and self.from_call_bot(line):
                    call_log.write("notes", "Them (the call bot has it)", text, line.start)
                elif text and not is_claude_voice(line, self.claude_spoken):
                    self.transcript.add(line)
                    call_log.write("notes", line.speaker, text, line.start)
                self.pending -= 1
            for line in self.call_heard:
                if not is_claude_voice(line, self.claude_spoken):
                    self.transcript.add(line)
                    call_log.write("notes", line.name or line.speaker, line.text, line.start)
            self.call_heard = []
            # Here, like every other line, so the window's indices stay in step.
            for line in self.claude_said:
                self.transcript.add(line)
                call_log.write("notes", line.speaker, line.text, line.start)
            self.claude_said = []
            self.take_waiting()
            # Held Me lines wait for Them lines still being spoken, and for
            # those spoken but not yet transcribed.
            since = [u.start for _, u in self.waiting if u.speaker == "Them"]
            if self.them.open_since is not None:
                since.append(self.them.open_since)
            self.transcript.release(min(since, default=None))
            return self.transcript.take_new()

    # Worker thread
    def wrap_up(self):
        """Once every line from before the close is written down: (lines to
        show, text to save or None if nothing was said). Else None."""
        with self.lock:
            self.take_waiting()
            if self.finish_before is None or any(n < self.finish_before for n, _ in self.waiting):
                return None
            self.finish_before = None
            return self.last_lines()

    # Any thread, holding the lock
    def last_lines(self):
        self.transcript.release_all()
        new = self.transcript.take_new()
        text = self.transcript.save_text(self.started, datetime.now()) if self.transcript.lines else None
        return new, text

    # Main thread
    def is_empty(self):
        """Nothing written down, and nothing on its way to be."""
        with self.lock:
            return (
                self.pending == 0
                and self.transcript.empty()
                and self.me.open_since is None
                and self.them.open_since is None
            )

    # Main thread
    def finish(self):
        """End both sides' lines now; the worker says when they're all in."""
        self.finishing = True
        self.set_status(FINISHING)
        self.raw.put(FLUSH)

    # Main thread
    def end(self):
        """Stop recording. Lines still on their way are dropped."""
        self.ended = True
        if self.claude is not None:
            self.claude.stop()
            self.tasks.stop()
        self.system_audio.stop()
        self.raw.put(None)
        self.thread.join()

    # Main thread. The worker may still send things for a meeting that has
    # ended; the window may already show the next one.
    def show_lines(self, new):
        if not self.ended:
            for index, line in new:
                self.window.insert(index, line)
            if self.claude is not None:
                self.claude.hear([line for _, line in new])

    # Main thread: the notes' Invite / Dismiss ClaudeBot button. Not there
    # unless invited; it goes when the notes end.
    def toggle_claude(self):
        if self.ended:
            return
        if self.claude is not None:
            self.claude.stop()
            self.tasks.stop()  # a running task still writes its report in the notes
            self.claude = None
            self.window.set_claude(None)
            return
        tasks = self.tasks = TaskRunner(say=self.claude_notes, late_say=self.claude_notes)
        claude = MeetingClaude(
            say=self.notes_claude_says,
            post=self.claudebot_posts,
            start_task=lambda request: self.start_task(claude, tasks, request),
            status=lambda text: self.dictation.ui(self.show_claude, claude, text),
            audience=lambda: self.dictation.voice.audience,
        )
        self.claude = claude
        with self.lock:
            claude.hear(list(self.transcript.lines))  # it catches up on what's been said
            for at, text in self.room_notes:  # ...and on who is in the call
                claude.hear_room(text, at)
        claude.start()

    # While ClaudeBot is in the call, it hears the other side, and knows who
    # spoke: its lines replace what this Mac's own audio heard of them.
    def from_call_bot(self, line):
        return line.speaker == "Them" and getattr(self.dictation, "call_bot", None) is not None

    # The worker thread: a line the call ClaudeBot heard, named by who spoke.
    # Josh's own are already in as Me's.
    def call_heard_line(self, line):
        if line.name == OWNER:
            return
        with self.lock:
            self.call_heard.append(line)
        self.dictation.events.put("meeting")

    # The call ClaudeBot's thread: what it said in the call, for the notes
    def call_said(self, line):
        with self.lock:
            self.claude_said.append(line)
            if self.dictation.voice.connected():
                self.claude_spoken.append(line)  # before it comes back as Them's
        self.dictation.events.put("meeting")

    # The voice server's threads: a note from the call. Not in the notes
    # window, only for ClaudeBot.
    def hear_room(self, text):
        now = time.time()
        with self.lock:
            self.room_notes.append((now, text))
            claude = self.claude
        if claude is not None:
            claude.hear_room(text, now)

    # The notes ClaudeBot's thread: its replies. While ClaudeBot is also in the
    # call, that one answers, and two answers to one question confuse: these
    # are left out (takeaways, could-dos and tasks still come).
    def notes_claude_says(self, text):
        if getattr(self.dictation, "call_bot", None) is not None:
            print(f"[claude] notes reply left out, ClaudeBot is in the call: {text!r}", flush=True)
            return
        self.claude_notes(text)

    # A line for the notes only: not spoken, not posted
    def claude_notes(self, text):
        now = time.time()
        with self.lock:
            self.claude_said.append(Line(BOT, now, now, text))
        self.dictation.events.put("meeting")

    # Claude's thread: Takeaways / Proposed brain update / Could do. Private:
    # they never reach the call's chat.
    def claudebot_posts(self, label, text):
        self.claude_notes(f"{label} {text}")

    # Claude's thread: it was asked by name to do something. A dismissed
    # ClaudeBot's last look may still ask; it's ignored.
    def start_task(self, claude, tasks, request):
        if claude is not self.claude or self.ended:
            print(f"[task] ignored, ClaudeBot was dismissed: {request}", flush=True)
            return
        with self.lock:
            transcript = "\n".join(format_line(line) for line in self.transcript.lines)
        tasks.start(request, transcript)

    # Main thread
    def show_claude(self, claude, state):
        if claude is self.claude and not self.ended:
            self.window.set_claude(state)

    # Main thread
    def set_status(self, text):
        if not self.ended:
            self.status = text
            self.window.set_status(text)

    # Main thread
    def clear_status(self, text):
        """Hide `text` if it's still showing, bringing back a problem if there is one."""
        if self.status == text:
            self.set_status(self.problem)

    # Main thread
    def show_problem(self, text):
        if self.ended:
            return
        # Without the helper, the other side is silent too; the reason the
        # helper gave is the more useful one, so keep it.
        if text == SILENT_OTHER_SIDE and self.problem is not None:
            return
        self.problem = text
        self.dictation.menu.set_status(text)
        if not self.finishing:
            self.set_status(text)

    # Main thread
    def clear_problem(self, text):
        """`text` was wrong after all (the other side is heard now): stop showing it."""
        if self.ended or self.problem != text:
            return
        self.problem = None
        self.dictation.menu.set_status(self.dictation.status)
        self.clear_status(text)


class Dictation:
    """All MLX work happens on one worker thread; the main thread runs the UI."""

    def __init__(self, overlay, menu):
        self.overlay = overlay
        self.menu = menu
        self.line_speech = LineSpeech()  # audio -> seconds of speech in it (the worker's)
        self.recording = False
        self.to_claude = False  # Control was held as fn came up: the text goes to Claude
        self.touched = 0.0  # when a key or the mouse was last pressed, as of fn-down
        self.unstopped_at = 0.0  # when the last take was pasted without its full stop
        self.clicks_then = 0  # clicks() at that moment
        self.mic = None  # the Microphone, from main()
        self.check = takes.CheckBox(self.take_marked)
        self.main_window = None  # from open_window()
        self.status = "Starting Transcriber…"
        # "start" / "stop" (fn), "switch" (model), "meeting_start" / "meeting" (lines to write down)
        self.events = queue.Queue()
        self.audio = queue.Queue()  # chunks from the microphone
        self.level = 0.0  # loudest chunk since the waves last looked
        # Loudness of the mic's recent chunks while fn is up: the room's background.
        self.idle_levels = collections.deque(maxlen=NOISE_SECONDS * SAMPLE_RATE // MIC_BLOCK)
        self.meeting = None  # set and cleared on the main thread; others take a copy once
        self.voice = Voice()  # Claude's, in the call; only answers while it's invited
        self.voice.on_room = self.room_note
        self.voice.on_chat = self.chat_message
        self.voice.on_direct = self.direct_message
        self.voice.on_invited = self.may_go
        self.voice.on_called = self.called
        self.voice.on_direct_level = self.direct_level
        self.voice.on_drawing = self.direct_drawing
        self.voice.on_greet = self.direct_greeting
        self.voice.on_help = self.call_help
        self.voice.on_cards = CardVoice(self.written).answer
        self.voice.on_people = self.people_in_call
        self.voice.on_needs_click = lambda: self.ui(
            self.overlay.notice, "Click once in Claude's tab, so it can talk", 10)
        self.voice.on_moved = self.call_moved
        self.voice.on_played = self.call_played
        self.voice.on_give_way = self.call_gave_way
        self.voice.on_call = self.call_audio
        self.dev_server = DevServer()  # convose-web-next's, for the voice tab; one per app
        self.call_bot = None  # a CallBot while ClaudeBot is in the call; set on the main thread
        # What the bot tab said about the call (who's in it, their interests),
        # kept for a call ClaudeBot added later: the tab tells each thing once.
        self.room_heard = collections.deque(maxlen=ROOM_HEARD)
        self.voice_lines = queue.Queue()  # (sound, queue for its words) of voice messages, for the worker
        self.notes_window = None  # made the first time it's needed, then reused
        # The worker can't write anything down: waiting for Accessibility, or stopped by an error.
        self.stuck = False
        self.quitting = False  # Quit is waiting for the meeting notes question
        self.ready = False  # the model has loaded once, so lines can be written down
        self.error = None  # main thread: why the worker stopped for good, if it did

    # Microphone thread
    def on_audio(self, indata, frames, t, status):
        chunk = indata[:, 0]
        rms = float(np.sqrt(np.mean(chunk**2)))
        if self.recording:
            self.audio.put(chunk.copy())
            self.level = max(self.level, rms)
        else:
            self.idle_levels.append(rms)
        # Even while fn is held: whether the call has you muted can't be known.
        meeting = self.meeting
        if meeting is not None:
            meeting.feed("Me", chunk.copy(), time.time())

    # Worker thread
    def noise(self):
        """The room's background loudness, or None if the mic hasn't been heard yet.
        The quiet end of the recent chunks, so typing or talking between takes
        doesn't count as background."""
        levels = list(self.idle_levels)
        return float(np.percentile(levels, 20)) if len(levels) >= 50 else None

    # Main thread
    def take_level(self):
        level, self.level = self.level, 0.0
        return level

    # Main thread
    def on_flags_changed(self, event):
        # Control pressed at any moment while fn is held sends the text to
        # Claude: people often let go of Control a moment before fn.
        if event.modifierFlags() & AppKit.NSEventModifierFlagControl and self.recording:
            self.to_claude = True
        if event.keyCode() != FN_KEYCODE:
            return
        if event.modifierFlags() & FN_FLAG:
            self.press()
            if event.modifierFlags() & AppKit.NSEventModifierFlagControl:
                self.to_claude = True  # Control went down first
        else:
            self.release()

    # Main thread
    def press(self):
        if not self.recording:
            self.recording = True
            self.to_claude = False
            self.touched = touched_at()
            wake_accessibility()
            self.menu.set_listening(True)
            self.check.hide()
            self.overlay.listen(self.take_level)  # right away, even while the model loads
            self.events.put("start")

    # Main thread
    def release(self):
        if self.recording:
            self.recording = False
            # Before "stop", which the worker reads it after.
            self.to_claude = self.to_claude or control_held()
            self.menu.set_listening(False)
            self.overlay.stop_waves()
            self.events.put("stop")

    def ui(self, method, *args):
        AppHelper.callAfter(method, *args)

    # Main thread
    def take_marked(self):
        """✓ or ✗ was clicked. If that's all that was done since the take was typed,
        you're still right behind it (see carries_on)."""
        if clicks() == self.clicks_then + 1 and key_pressed_at() < self.unstopped_at:
            self.unstopped_at = time.time()

    # Main thread
    def ask_if_right(self, text, path):
        if path is not None and not self.recording:
            self.check.ask(text, path)

    def set_status(self, text, opens_settings=False, announce=True):
        self.status = text
        self.ui(self.menu.set_status, text, opens_settings)
        if announce:
            self.ui(self.announce)

    # Main thread
    def announce(self):
        if not self.recording:
            self.overlay.notice(self.status, seconds=4)

    def drain_audio(self):
        chunks = []
        while True:
            try:
                chunks.append(self.audio.get_nowait())
            except queue.Empty:
                return chunks

    # Worker thread
    def run(self):
        try:
            self.work()
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
            self.stuck = True
            error = "Transcriber stopped because of an error. Quit and open it again."
            self.set_status(error)
            self.ui(self.worker_stopped, error)

    def work(self):
        self.wait_for_accessibility()
        self.set_status("Starting Transcriber…")
        model, loaded = self.prepare(chosen_model())
        self.ready = True

        while True:
            # Hand back MLX's spare scratch memory (~0.8 GB) while idle.
            mx.clear_cache()
            meeting, bot = self.meeting, self.call_bot
            if meeting is not None or bot is not None:
                # The model stays loaded for the whole meeting (and while
                # ClaudeBot is in the call). While lines are waiting, don't wait
                # for events: write one down, then look again, so holding fn
                # waits for one line at most.
                busy = (meeting is not None and meeting.has_work()) or (
                    bot is not None and (bot.has_work() or self.voice_waiting()))
                timeout = 0 if busy else None
            else:
                timeout = KEEP_MODEL_LOADED if model is not None else None
            try:
                event = self.events.get(timeout=timeout)
            except queue.Empty:
                if meeting is not None or bot is not None:
                    event = "meeting"
                else:
                    model = None  # free the model until the next time you talk
                    gc.collect()
                    continue
            if event == "switch":
                model = None
                gc.collect()
                mx.clear_cache()
                model, loaded = self.prepare(chosen_model())
                continue
            if event in ("meeting", "meeting_start"):
                starting = self.drop_meeting_events() or event == "meeting_start"
                model, loaded = self.meeting_step(model, loaded, starting)
                continue
            if event != "start":
                continue
            if model is None or loaded != chosen_model():
                model = None
                gc.collect()
                loaded = chosen_model()
                model = load_model(loaded)  # the mic keeps recording meanwhile
            fixes = load_words()
            heard = np.zeros(0, dtype=np.float32)
            onset = None  # where speech starts in `heard`
            level = speech_level(self.noise(), DICTATION_ABOVE_NOISE)
            preview = LivePreview()
            stopping = False
            seen_fn = False  # only trust fn_held() once it has said yes
            while not stopping:
                try:
                    stopping = self.events.get(timeout=LIVE_EVERY) == "stop"
                except queue.Empty:
                    pass
                if not stopping:
                    model, loaded = self.keep_up(model, loaded)
                # If macOS swallowed the key-up (it can, e.g. in password
                # fields), stop anyway rather than record forever.
                held = fn_held()
                seen_fn = seen_fn or held
                if not stopping and seen_fn and not held:
                    self.ui(self.release)
                chunks = self.drain_audio()
                if not chunks:
                    continue
                heard = np.concatenate([heard, *chunks])
                if onset is None:
                    onset = speech_start(heard, level)
                    if onset is None:
                        continue
                if stopping or len(heard) - onset < MIN_SECONDS * SAMPLE_RATE:
                    continue
                locked, draft = preview.update(model, heard[onset:])
                # Each pass has a new length, so MLX can't reuse its scratch
                # buffers; without this they pile up (3 GB after 10 s of talking).
                mx.clear_cache()
                if locked or draft:
                    self.ui(
                        self.overlay.show,
                        drop_hesitations(fix_words(" ".join(locked), fixes)),
                        drop_hesitations(fix_words(" ".join(draft), fixes)),
                        True,  # live: keep the box width steady
                    )

            # So a missed whisper can be told apart from a gate set too high.
            noise = self.noise()
            print(
                f"[gate] room {db(noise) if noise is not None else 'unknown'}, "
                f"gate {db(level)}, loudest {db(loudest_run(heard))}, "
                + (f"speech from {onset / SAMPLE_RATE:.2f}s" if onset is not None else "no speech found"),
                flush=True,
            )
            audio = heard[onset:] if onset is not None else heard[:0]
            if len(audio) < MIN_SECONDS * SAMPLE_RATE:
                self.ui(self.overlay.hide)
                continue
            # One full pass over the whole recording is a little more accurate
            # than the live preview.
            start = time.time()
            raw = transcribe(model, audio)
            said = drop_hesitations(fix_words(raw, fixes))
            text = drop_full_stop(said)
            if not text:
                print(f"[gate] no words in {len(audio) / SAMPLE_RATE:.2f}s of audio", flush=True)
            if is_guess(text, audio, self.line_speech, DICTATED_SPEECH):
                text = ""
            take = takes.save(
                heard, text=text, raw=raw, model=loaded, mic=self.mic and self.mic.name,
                room=db(noise) if noise is not None else None, loudest=db(loudest_run(heard)),
                speech_from=onset / SAMPLE_RATE)
            if text:
                self.ui(self.ask_if_right, text, take)
            if not text:
                self.ui(self.overlay.hide)
                continue
            if self.to_claude:
                self.ui(self.overlay.notice, "Sending to Claude…", 60)  # till it's there
                threading.Thread(target=self.send_to_claude, args=(text,), daemon=True).start()
                print(f"[{time.time() - start:.2f}s] (to Claude) {text}", flush=True)
                continue
            # Unless we know it's going into a text field, paste anyway (in case
            # we guessed wrong) but leave the text on the clipboard so it isn't
            # lost, and say so up top, out of the way.
            landed = text_field_focused()
            if landed is None:
                # Chrome may still be building what it shows Accessibility
                # after being woken at fn-down.
                time.sleep(0.2)
                landed = text_field_focused()
            if landed is None:
                app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
                print(f"[paste] {app.bundleIdentifier() if app else 'no app'} won't say if a text field is focused", flush=True)
            if landed:
                self.ui(self.overlay.hide)
            elif landed is None:
                self.ui(self.overlay.notice, "Also copied to clipboard", 2, True)
            else:
                self.ui(self.overlay.notice, "No text field selected — copied to clipboard", 3, True)
            # A new sentence behind the last take: give that one its full stop back.
            join = landed is True and carries_on(text, self.unstopped_at, self.touched)
            self.unstopped_at = time.time() if landed and text != said else 0.0
            self.clicks_then = clicks()
            if join:
                text = ". " + text
            if not type_text(text + " ", keep_on_clipboard=not landed, backspace=join):
                self.unstopped_at = 0.0
                print("[paste] the app never pasted it; left on the clipboard", flush=True)
                self.ui(self.overlay.notice, "Couldn't insert it — copied to clipboard", 3, True)
            tag = {True: "", None: "(unsure, copied) ", False: "(copied) "}[landed]
            print(f"[{time.time() - start:.2f}s] {tag}{text}", flush=True)

    # Worker thread
    def drop_meeting_events(self):
        """Take every waiting "meeting" and "meeting_start" off the queue,
        leaving the other events in order; True if a "meeting_start" was there.

        There's one "meeting" per line, but the worker finds the lines waiting
        by looking, not by counting events: without this, a "start" behind a
        backlog of them would wait for one line each, not at most one line.
        Done under the queue's own lock so nothing the main thread adds
        meanwhile can be reordered."""
        meeting_events = ("meeting", "meeting_start")
        with self.events.mutex:
            waiting = list(self.events.queue)
            self.events.queue.clear()
            self.events.queue.extend(e for e in waiting if e not in meeting_events)
        return "meeting_start" in waiting

    # Worker thread
    def meeting_step(self, model, loaded, starting):
        """Write down one waiting line of the call ClaudeBot's, then one of
        the meeting's, if there are any. Returns the model."""
        model, loaded = self.call_step(model, loaded, starting and self.meeting is None)
        meeting = self.meeting
        if meeting is None:
            return model, loaded
        utterance = meeting.next_utterance()
        if starting or utterance is not None:
            loading = model is None or loaded != chosen_model()
            if loading:
                self.ui(meeting.set_status, LOADING_MODEL)
                model = None
                gc.collect()
                loaded = chosen_model()
                model = load_model(loaded)
            if loading or starting:  # starting: the main thread shows it if the model wasn't ready yet
                self.ui(meeting.clear_status, LOADING_MODEL)
        text = ""
        if utterance is not None:
            text = fix_words(transcribe(model, utterance.audio), load_words())
            mx.clear_cache()  # each line has its own length; see the live preview
            if is_guess(text, utterance.audio, self.line_speech):
                text = ""
        new = meeting.write_down(utterance, text)
        if new:
            self.ui(meeting.show_lines, new)
        done = meeting.wrap_up()
        if done is not None:
            self.ui(self.meeting_done, meeting, *done)
        return model, loaded

    # Worker thread
    def keep_up(self, model, loaded):
        """While Josh dictates: write down one waiting line of the call. They
        used to wait till he was done, up to 42 s (2026-12-23), and ClaudeBot
        was deaf meanwhile."""
        bot = self.call_bot
        if bot is None or not (bot.has_work() or self.voice_waiting()):
            return model, loaded
        return self.call_step(model, loaded)

    # Worker thread
    def call_step(self, model, loaded, starting=False):
        """Write down one line the call ClaudeBot heard, first: someone may be
        waiting for its answer. Else a voice message someone sent it.
        `starting`: load the model now."""
        bot = self.call_bot
        if bot is None:
            return model, loaded
        warm = bot.take_warm()
        utterance = bot.next_utterance()
        if (utterance is not None or starting or self.voice_waiting()) and (model is None or loaded != chosen_model()):
            model = None
            gc.collect()
            loaded = chosen_model()
            model = load_model(loaded)
        if utterance is not None:
            text = fix_name(fix_words(transcribe(model, utterance.audio), load_words()))
            mx.clear_cache()
            bot.write_down(utterance, text)
        elif self.voice_waiting():
            audio, words = self.voice_lines.get()
            text = fix_words(transcribe(model, audio), load_words())
            mx.clear_cache()
            words.put("" if is_guess(text, audio, self.line_speech) else text)
        elif warm and model is not None:
            transcribe(model, np.zeros(SAMPLE_RATE, dtype=np.float32))
            mx.clear_cache()
        return model, loaded

    def prepare(self, key):
        """Load (downloading if needed) and check a model, saying what's happening."""
        name = MODELS[key][1].split(":")[0]
        if downloaded(key) is None:
            self.set_status(f"Downloading the {name} model (one time only)…")
        else:
            self.set_status(f"Loading the {name} model…", announce=False)
        print(f"Loading {MODELS[key][0]}…", flush=True)
        model = load_model(key)
        transcribe(model, np.zeros(SAMPLE_RATE, dtype=np.float32))  # check it works
        self.set_status(f"Transcriber is on ({name} model). Hold fn and talk.")
        print("Ready. Hold fn and talk.", flush=True)
        return model, key

    def wait_for_accessibility(self):
        """Without Accessibility, macOS hides key presses and blocks pasting.

        Asks once (macOS shows its own prompt), then waits until it's allowed.
        """
        prompt = {HIServices.kAXTrustedCheckOptionPrompt: True}
        if not HIServices.AXIsProcessTrustedWithOptions(prompt):
            self.stuck = True
            self.ui(self.worker_stopped)  # in case a meeting was closed just before
            self.set_status("Turn on Transcriber in System Settings → Accessibility.", True)
            print(
                "Needs Accessibility permission: System Settings → Privacy & Security →\n"
                "Accessibility → turn on this app (Transcriber, or your terminal).",
                flush=True,
            )
            while not HIServices.AXIsProcessTrusted():
                time.sleep(1)
            self.stuck = False
        self.ui(self.listen_for_hotkey)

    # Main thread
    def listen_for_hotkey(self):
        self.monitor = AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            AppKit.NSEventMaskFlagsChanged, self.on_flags_changed
        )
        # A global monitor only sees keys meant for other apps: while one of
        # Transcriber's own windows is in front, fn reaches only this one.
        self.local_monitor = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            AppKit.NSEventMaskFlagsChanged, self.on_own_flags_changed
        )

    # Main thread
    def on_own_flags_changed(self, event):
        self.on_flags_changed(event)
        return event

    # Main thread
    def open_window(self):
        self.main_window = MainWindow(on_call=self.set_call_bot, on_meeting=self.toggle_meeting_notes,
                                      voices=list(CHOICES), voice=self.voice.voice_name,
                                      on_voice=self.set_voice, auto_groups=self.voice.auto_groups,
                                      on_auto_groups=self.voice.set_auto_groups,
                                      face=self.voice.face, on_face=self.voice.set_face)
        self.voice_log = VoiceLog(self.main_window.log_pane, bottom_space=BAR_SPACE)
        call_events.listener = lambda event: self.ui(self.voice_log.add, event)
        self.main_window.show()

    # Its own thread: Convose Terminal may have to open first
    def send_to_claude(self, said, board=None):
        if convose_app.ask_claude(said):
            print("[claude] opened in Convose Terminal", flush=True)
            self.ui(lambda: self.recording or self.overlay.notice("Sent to Claude", 2))
            return
        print("[claude] couldn't open a chat in Convose Terminal; left on the clipboard", flush=True)
        board = board or AppKit.NSPasteboard.generalPasteboard()
        board.clearContents()
        board.setString_forType_(said, AppKit.NSPasteboardTypeString)
        self.ui(self.overlay.notice, "Couldn't open a Claude chat — copied to clipboard", 6)

    # The voice server's threads: a note from the call, for both ClaudeBots
    def room_note(self, text):
        self.room_heard.append((time.time(), text))
        call_log.write("room", "Room", text)
        meeting, bot = self.meeting, self.call_bot
        if meeting is not None:
            meeting.hear_room(text)
        if bot is not None:
            bot.hear_room(text, time.time())

    # The voice server's threads: someone typed in the group's chat
    def chat_message(self, name, text, id=None, earlier=(), image=None):
        bot = self.call_bot
        if bot is None:
            return None
        shows = (bot.direct.picture(image) or "it couldn't be opened") if image else None
        bot.hear_chat(name, text, id, earlier, shows)
        return shows

    # The voice server's threads: someone wrote to ClaudeBot privately, or in a group's chat
    def direct_message(self, name, messages, call=None, chat=None, invite=None, group=False, person=None, mistakes=(),
                       flips=False, said=()):
        bot = self.call_bot
        if bot is None:
            return None
        # The team's call isn't for users.
        return bot.direct.reply(name, messages, call if bot.audience == "Users" else None, chat, invite, group,
                                person, mistakes, flips, said)

    def people_in_call(self, people):
        bot = self.call_bot
        if bot is not None:
            bot.know(people)

    def voice_waiting(self):
        return not self.voice_lines.empty()

    # The voice server's threads: someone sent ClaudeBot a voice message without its words.
    # "" when there are none in it, None when it couldn't be listened to.
    def voice_note(self, url):
        audio = voice_notes.fetch(url)
        return None if audio is None else self.written(audio)

    # The voice server's threads: the words in a sound, as voice_note() gives them
    def written(self, audio):
        words = queue.Queue()
        self.voice_lines.put((audio, words))
        self.events.put("meeting")
        try:
            return words.get(timeout=VOICE_NOTE_WAIT)
        except queue.Empty:
            return None

    # The voice server's threads: someone invited it to their group's call
    def may_go(self):
        bot = self.call_bot
        return bot is not None and bot.audience == "Users"  # the team's call isn't left for users

    # The voice server's threads: someone calls it privately while it's in no call, so it
    # opens a group to invite them to
    def called(self):
        if not self.may_go():
            return False
        self.voice.open_group(asked=True)
        return True

    # The voice server's threads: someone has written enough privately to judge their English
    def direct_level(self, chat):
        bot = self.call_bot
        return None if bot is None else bot.direct.level(chat)

    def direct_drawing(self, of, chat=None):
        bot = self.call_bot
        return None if bot is None else bot.direct.picture_of(of, chat)

    def call_help(self, asked):
        bot = self.call_bot
        return None if bot is None else bot.help(str(asked["person"]), " ".join(str(asked["name"]).split()))

    def direct_greeting(self, asked):
        bot = self.call_bot
        if bot is not None and asked.get("said"):  # the app said that for it, about one of the greeting's tags
            return bot.direct.said(str(asked["person"]), str(asked["said"]))
        return None if bot is None else bot.direct.greet(str(asked["person"]), str(asked["name"]), asked["messages"], asked.get("quiet"))

    # The voice server's threads: the call's audio, for the call ClaudeBot
    def call_audio(self, pcm, speech=None, shown=None, levels=None, behind=False):
        bot = self.call_bot
        if bot is not None:
            return bot.feed(pcm, time.time(), speech, shown, levels, behind)
        return speech

    # Main thread: the window's "Start voice bot" and "Stop voice bot" buttons.
    # `audience` is "Team" or "Users"; None stops it. `again`: it was on when the app went away.
    def set_call_bot(self, audience, again=False):
        self.voice.save("on", audience)
        self.voice.in_call = False  # ElevenLabs stops at once, whatever Claude is doing
        if self.call_bot is not None:
            self.call_bot.stop()
            self.call_bot = None
        self.voice.group = None
        if audience is not None:
            self.voice.in_call = True
            self.voice.code = tab_code()
            self.voice.set_audience(audience)  # the notes ClaudeBot follows it too
            self.voice.start()
            self.voice.load()
            self.start_call_bot(audience)
            self.events.put("meeting_start")  # the worker loads the model if it must
            running = self.dev_server.is_listening()
            # The team has its own group, and a tab that stayed open is still in its call.
            if audience == "Users" and not (again and running):
                self.voice.open_group(after_load=not running)
            if running:
                open_tab()
            else:  # dev_status opens the tab once it's up
                self.dev_server.ensure(lambda text: self.ui(self.dev_status, text))
        self.main_window.set_call(audience)

    # Main thread, as the app opens: after a restart or a crash the voice bot goes on by itself (Josh, 2027-01-01)
    def resume_call_bot(self):
        audience = self.voice.saved().get("on")
        if audience in ("Team", "Users"):
            self.set_call_bot(audience, again=True)

    # Main thread: the window's voice menu, also during a call
    def set_voice(self, name):
        self.voice.set_voice(name)
        if self.call_bot is not None:
            self.call_bot.voice_changed()

    def start_call_bot(self, audience):
        bot = CallBot(audience, self.voice, wake=lambda: self.events.put("meeting"),
                      on_said=self.call_bot_said, on_heard=self.call_bot_heard, listen=self.voice_note)
        for at, text in list(self.room_heard):  # who's in the call, and their interests
            bot.hear_room(text, at)
        self.call_bot = bot
        bot.start()

    # The voice server's threads: the tab left the call for a new group's
    def call_moved(self):
        self.room_heard.clear()  # the tab tells who is in the new one
        self.ui(self.fresh_call_bot)

    # Main thread: whoever comes to the new call mustn't hear of the last one
    def fresh_call_bot(self):
        if self.call_bot is not None:
            self.call_bot.stop()
            self.start_call_bot(self.call_bot.audience)

    # The voice server's threads: the tab started playing one of its lines
    def call_played(self, text, seconds=0.0):
        bot = self.call_bot
        if bot is not None:
            bot.played(text, seconds)

    # The voice server's threads: the tab paused, carried on or cut off a line
    def call_gave_way(self, what):
        bot = self.call_bot
        if bot is not None:
            bot.gave_way(what)

    # The worker thread: what the call ClaudeBot heard goes in the notes too
    def call_bot_heard(self, line):
        meeting = self.meeting
        if meeting is not None:
            meeting.call_heard_line(line)

    # The call ClaudeBot's thread: what it said goes in the meeting notes too
    def call_bot_said(self, line):
        meeting = self.meeting
        if meeting is not None:
            meeting.call_said(line)

    # Main thread: from the dev server's thread. Once it's up (None) the voice
    # tab opens; a problem stops it and is shown.
    def dev_status(self, text):
        if text is None:
            if self.call_bot is not None:
                open_tab(TAB_RECONNECTS)
        elif text != DEV_STARTING:
            self.dev_server.stop()
            self.overlay.notice(text, 6)

    # Main thread: the notes view is kept for the next meeting, so its
    # button goes to whichever meeting is running.
    def toggle_notes_claude(self):
        if self.meeting is not None:
            self.meeting.toggle_claude()

    def toggle_meeting_notes(self):
        """The window's button: start meeting notes, or end them."""
        if self.meeting is not None:
            self.close_meeting()
        else:
            self.meeting_notes()

    def meeting_notes(self):
        """The menu item: start meeting notes, or bring their window back."""
        if self.meeting is not None:
            self.meeting.window.front()
            return
        if self.notes_window is None:
            self.notes_window = MeetingWindow(self.main_window.notes_pane, on_claude=self.toggle_notes_claude,
                                              bottom_space=BAR_SPACE)
        meeting = Meeting(self, self.notes_window)
        self.meeting = meeting
        meeting.start()
        if self.error is not None:
            meeting.show_problem(self.error)  # it records, but nothing will be written down
        elif not self.ready:
            # It records meanwhile; the worker clears this once it can write lines down.
            meeting.set_status(LOADING_MODEL)
        self.menu.set_meeting(True)
        self.main_window.set_meeting(True)
        self.events.put("meeting_start")

    # Main thread: the End button, the window's red button or Cmd+W, or Quit
    def close_meeting(self):
        meeting = self.meeting
        if meeting is None or meeting.finishing:
            return  # already finishing: the question is on its way
        if meeting.is_empty():
            self.end_meeting()  # nothing to save, so nothing to ask
            return
        meeting.finish()
        if self.stuck:
            self.worker_stopped()

    # Main thread
    def worker_stopped(self, error=None):
        """The worker can't write the last lines down: ask about what's there.
        An `error` means it never will, so the meeting window says so too
        (instead of, say, "Loading the model…" forever)."""
        meeting = self.meeting
        if error is not None:
            self.error = error
            if meeting is not None:
                meeting.show_problem(error)
        if meeting is not None and meeting.finishing and not meeting.asking:
            with meeting.lock:
                new, text = meeting.last_lines()
            self.meeting_done(meeting, new, text)

    # Main thread
    def meeting_done(self, meeting, new, text):
        """Every line from before the close is written down: ask what to do with them."""
        if meeting is not self.meeting or not meeting.finishing or meeting.asking:
            return
        meeting.show_lines(new)
        if text is None:  # nothing was said after all
            self.end_meeting()
            self.reply_to_quit(True)
            return
        meeting.asking = True
        # Only one question is ever asked at a time (`asking`), so it should
        # always show. If the window still refuses, carry on as after Cancel:
        # waiting for an answer that never comes would leave it stuck.
        if not meeting.window.ask_save(
            text, default_file_name(meeting.started), lambda result: self.answered(meeting, result)
        ):
            self.answered(meeting, "cancelled")

    # Main thread
    def answered(self, meeting, result):
        meeting.asking = False
        if result == "cancelled":
            # Back to recording; it never stopped.
            meeting.finishing = False
            meeting.set_status(meeting.problem)
            self.reply_to_quit(False)
            return
        self.end_meeting()
        if result == "saved" and not self.recording:
            self.overlay.notice("Meeting notes saved")
        self.reply_to_quit(True)

    # Main thread
    def end_meeting(self):
        meeting, self.meeting = self.meeting, None
        meeting.end()
        meeting.window.close()
        self.menu.set_meeting(False)
        self.main_window.set_meeting(False)
        if meeting.problem is not None:
            self.menu.set_status(self.status)
        self.events.put("meeting")  # wakes the worker, which can now free the model

    # Main thread
    def should_quit(self):
        """Quitting during a meeting asks about its notes first."""
        if self.call_bot is not None:
            self.call_bot.stop()
        if RESTART_FLAG.exists():
            # restart.sh: back in a moment. Running notes are dropped without
            # asking (the call log still has their lines), and the dev server
            # stays up for the bot tab.
            RESTART_FLAG.unlink(missing_ok=True)
            if self.meeting is not None:
                self.end_meeting()
            return AppKit.NSTerminateNow
        self.voice.save("on", None)  # quit by hand: it stays off
        if self.meeting is None:
            self.dev_server.stop(wait=True)
            return AppKit.NSTerminateNow
        self.close_meeting()
        if self.meeting is None:  # closed straight away: nothing to save
            self.dev_server.stop(wait=True)
            return AppKit.NSTerminateNow
        self.quitting = True
        return AppKit.NSTerminateLater

    # Main thread
    def reply_to_quit(self, quit):
        if self.quitting:
            self.quitting = False
            AppKit.NSApplication.sharedApplication().replyToApplicationShouldTerminate_(quit)


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C quits at once
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)  # Dock icon

    menu_bar = MenuBar()
    dictation = Dictation(Overlay(), menu_bar)
    menu_bar.actions.menu_bar = menu_bar
    menu_bar.actions.dictation = dictation
    delegate = AppDelegate.alloc().init()
    delegate.dictation = dictation
    app.setDelegate_(delegate)
    app.setMainMenu_(build_main_menu(menu_bar.actions))
    dictation.open_window()
    dictation.resume_call_bot()
    call_log.prune()
    takes.prune()
    threading.Thread(target=dictation.run, daemon=True).start()

    mic = Microphone(dictation.on_audio, busy=lambda: dictation.recording)
    dictation.mic = mic
    mic.open()
    mic.watch()
    try:
        AppHelper.runEventLoop()
    finally:
        mic.close()


if __name__ == "__main__":
    main()
