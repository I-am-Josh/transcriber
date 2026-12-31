"""What was dictated and what was made of it, kept on this Mac for KEEP_DAYS, and a
box after each take to say whether it's right. Here until dictation is accurate:
the recordings are what other models and settings are tried on."""
import json
import os
import time
import wave
from datetime import datetime
from pathlib import Path

import AppKit
import numpy as np
import Quartz

from speech import SAMPLE_RATE

FOLDER = Path.home() / "Library" / "Application Support" / "Transcriber" / "takes"
KEEP_DAYS = 14


def save(audio, folder=None, **about):
    """Keep a take: its sound, and `about` it. The path of its notes, or None. Never raises."""
    folder = FOLDER if folder is None else folder
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = folder / f"{datetime.now():%Y-%m-%d_%H%M%S_%f}.json"
        with wave.open(str(path.with_suffix(".wav")), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(SAMPLE_RATE)
            f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        path.write_text(json.dumps({**about, "right": None}, ensure_ascii=False, indent=1))
        return path
    except OSError as error:
        print(f"[takes] couldn't keep this one: {error}", flush=True)
        return None


def mark(path, right):
    """Note whether the take at `path` was written down right."""
    try:
        path.write_text(json.dumps({**json.loads(path.read_text()), "right": right}, ensure_ascii=False, indent=1))
    except (OSError, ValueError) as error:
        print(f"[takes] couldn't mark it: {error}", flush=True)


def prune(folder=None, now=None):
    """Delete takes older than KEEP_DAYS."""
    folder = FOLDER if folder is None else folder
    cutoff = (time.time() if now is None else now) - KEEP_DAYS * 86400
    for path in [*folder.glob("*.json"), *folder.glob("*.wav")]:
        try:
            if os.path.getmtime(path) < cutoff:
                path.unlink()
        except OSError:
            pass


class CheckButton(AppKit.NSButton):
    def acceptsFirstMouse_(self, event):
        return True  # the box never has the focus, so every click is a first one

    def clicked_(self, sender):
        self.on_click()


class CheckBox:
    """The last take with ✓ Right and ✗ Wrong under it, until one is clicked or you
    talk again. Never takes the focus. Main thread only."""

    WIDTH, PAD, BUTTONS = 640, 16, 30
    BOTTOM = 200  # pt above the screen's bottom edge: over the box with your words, not on it
    MAX_HEIGHT = 0.5  # of the screen

    def __init__(self, on_marked=lambda: None):
        self.on_marked = on_marked
        self.path = None
        self.panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (self.WIDTH, 100)),
            AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel,
            AppKit.NSBackingStoreBuffered, False)
        self.panel.setLevel_(AppKit.NSStatusWindowLevel)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(AppKit.NSColor.clearColor())
        self.panel.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        self.panel.setHidesOnDeactivate_(False)
        self.panel.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            | AppKit.NSWindowCollectionBehaviorStationary)
        view = self.panel.contentView()
        view.setWantsLayer_(True)
        view.layer().setCornerRadius_(10)
        view.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.08, 0.97))
        self.label = AppKit.NSTextField.wrappingLabelWithString_("")
        self.label.setFont_(AppKit.NSFont.systemFontOfSize_(14))
        self.label.setTextColor_(AppKit.NSColor.whiteColor())
        self.label.setSelectable_(False)
        view.addSubview_(self.label)
        self.buttons = []
        for i, (title, right) in enumerate((("✓ Right", True), ("✗ Wrong", False))):
            button = CheckButton.alloc().initWithFrame_(((self.PAD + i * 110, self.PAD), (100, self.BUTTONS)))
            button.setTitle_(title)
            button.setBezelStyle_(AppKit.NSBezelStyleRounded)
            button.on_click = lambda right=right: self.answer(right)
            button.setTarget_(button)
            button.setAction_("clicked:")
            view.addSubview_(button)
            self.buttons.append(button)

    def ask(self, text, path):
        self.path = path
        self.label.setStringValue_(text)
        screen = AppKit.NSScreen.mainScreen().visibleFrame()
        inner = self.WIDTH - 2 * self.PAD
        height = self.label.cell().cellSizeForBounds_(((0, 0), (inner, 1e5))).height
        height = min(height, screen.size.height * self.MAX_HEIGHT)
        self.label.setFrame_(((self.PAD, 2 * self.PAD + self.BUTTONS), (inner, height)))
        x = screen.origin.x + (screen.size.width - self.WIDTH) / 2
        self.panel.setFrame_display_(
            ((x, screen.origin.y + self.BOTTOM), (self.WIDTH, height + 3 * self.PAD + self.BUTTONS)), True)
        self.panel.orderFrontRegardless()

    def answer(self, right):
        if self.path is not None:
            mark(self.path, right)
            self.on_marked()
        self.hide()

    def hide(self):
        self.path = None
        self.panel.orderOut_(None)
