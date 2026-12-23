"""Meeting notes window: the live transcript of a call, to read and copy from.

Main thread only. The controller (dictate.py) decides when the window really
closes: the red button and Cmd+W only ask it to, through on_close_requested.
"""
from datetime import datetime
from pathlib import Path
from typing import Callable

import AppKit
import objc
import Quartz

from meeting import BOT, Line, default_file_name, format_line

PAD = 18  # around the transcript, like the dictation box
FOLLOW_SLACK = 20  # pt from the end that still counts as "at the bottom"
PARAGRAPH_GAP = 6  # pt between lines of the transcript
STATUS_GAP = 10  # between the transcript and the status line, and below it
CONTROL_GAP = 10  # between the things in the bar under the transcript
VOICE_PREFIX = "Voice: "
AUDIENCE_PREFIX = "Talking to: "
DEV_TITLES = {
    None: "Start dev server",
    "starting": "Dev server starting…",
    "on": "Stop dev server",
    "elsewhere": "Dev server on (not ours)",
}
CLAUDE_STATES = {"listening": "ClaudeBot is listening", "thinking": "ClaudeBot is thinking…"}
# What things do, shown on hover.
DEV_TIPS = {
    None: "Starts the web app (convose-web-next) on this Mac. ClaudeBot needs it to speak in the call.",
    "starting": "The web app (convose-web-next) is starting up. Click to stop it.",
    "on": "Stops the web app (convose-web-next) that Transcriber started. ClaudeBot needs it to speak in the call.",
    "elsewhere": "Something not started by Transcriber is already using the dev server's port, so it's left alone.",
}
INVITE_TIP = (
    "Adds ClaudeBot to this meeting: it follows what's said, replies in yellow, "
    "and can start tasks you ask for"
)
DISMISS_TIP = "Removes ClaudeBot from this meeting. A task it already started still finishes."
CLAUDE_TIPS = {
    "listening": "ClaudeBot is following the meeting and will reply when it has something to say",
    "thinking": "ClaudeBot is working out what to say",
}
VOICE_ON_TIP = ". Voice on: its replies are also spoken aloud in the call."


class MeetingNotesWindow(AppKit.NSWindow):
    """The app's menu bar has no File menu, so Cmd+W would do nothing in this
    window unless it handles it itself. (Cmd+C and Cmd+A come from the Edit menu.)"""

    def performKeyEquivalent_(self, event):
        held = event.modifierFlags() & (
            AppKit.NSEventModifierFlagCommand
            | AppKit.NSEventModifierFlagShift
            | AppKit.NSEventModifierFlagOption
            | AppKit.NSEventModifierFlagControl
        )
        if held == AppKit.NSEventModifierFlagCommand:
            key = (event.charactersIgnoringModifiers() or "").lower()
            if key == "w":
                # Not performClose:, which plays the error sound when refused.
                self.delegate().owner.request_close()
                return True
        return objc.super(MeetingNotesWindow, self).performKeyEquivalent_(event)


class MeetingNotesDelegate(AppKit.NSObject):
    def windowShouldClose_(self, window):
        self.owner.request_close()
        return False  # the controller calls close() once it's decided

    def windowDidResize_(self, notification):
        self.owner.layout()

    def paneResized_(self, notification):
        self.owner.layout()

    def claudeClicked_(self, sender):
        self.owner.on_claude()

    def devClicked_(self, sender):
        self.owner.on_dev_server()

    def voiceChanged_(self, sender):
        name = sender.titleOfSelectedItem()[len(VOICE_PREFIX):]
        self.owner.on_voice(name)

    def audienceChanged_(self, sender):
        name = sender.titleOfSelectedItem()[len(AUDIENCE_PREFIX):]
        self.owner.on_audience(name)


class MeetingWindow:
    """An ordinary window (not floating) showing the meeting line by line."""

    def __init__(self, on_close_requested: Callable[[], None], on_claude: Callable[[], None] | None = None,
                 voices: list[str] | None = None, voice: str | None = None,
                 on_voice: Callable[[str], None] | None = None,
                 on_dev_server: Callable[[], None] | None = None,
                 audiences: list[str] | None = None, audience: str | None = None,
                 on_audience: Callable[[str], None] | None = None,
                 pane=None, title_prefix: str = "", bottom_space: float = 0):
        """`on_claude` is called when Invite / Dismiss ClaudeBot is clicked;
        without it there's no such button. `voices` are the names in the
        "Voice: …" menu next to it, `voice` the one shown, and `on_voice` is
        called with the one picked. `on_dev_server` is called when the dev
        server button is clicked; without it there's no such button.
        `audiences`, `audience` and `on_audience` are the same for the
        "Talking to: …" menu (the team, or Convose users).

        `pane`: an NSView in another window (the dashboard's) to show the notes
        in, instead of a window of their own; the elapsed time then goes in
        that window's title, after `title_prefix`, and `bottom_space` pt are
        left clear at its bottom (the dashboard's floating bar sits there)."""
        self.on_voice = on_voice
        self.on_audience = on_audience
        self.on_dev_server = on_dev_server
        self.on_close_requested = on_close_requested
        self.on_claude = on_claude
        self.started = None
        self.timer = None
        self.lengths = []  # length of each paragraph, to find where paragraph i starts
        self.pane = pane
        self.title_prefix = title_prefix
        self.bottom_space = bottom_space

        style = (
            AppKit.NSWindowStyleMaskTitled
            | AppKit.NSWindowStyleMaskClosable
            | AppKit.NSWindowStyleMaskMiniaturizable
            | AppKit.NSWindowStyleMaskResizable
        )
        self.delegate = MeetingNotesDelegate.alloc().init()
        self.delegate.owner = self
        if pane is not None:
            self.window = pane.window()  # for its title and its sheets
            pane.setPostsFrameChangedNotifications_(True)
            AppKit.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                self.delegate, "paneResized:", AppKit.NSViewFrameDidChangeNotification, pane)
        else:
            self.window = MeetingNotesWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                ((0, 0), (720, 520)), style, AppKit.NSBackingStoreBuffered, False
            )
            self.window.setReleasedWhenClosed_(False)
            self.window.setContentMinSize_((360, 200))
            self.window.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
            self.window.center()
            self.window.setFrameAutosaveName_("MeetingNotes")  # brings back the last size and place
            self.window.setDelegate_(self.delegate)

        view = self.view = pane if pane is not None else self.window.contentView()
        view.setWantsLayer_(True)
        view.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.08, 0.97))

        # TextKit 1, built by hand: its layout is exact and immediate, which
        # keeping the view still while lines arrive above it depends on.
        storage = AppKit.NSTextStorage.alloc().init()
        layout = AppKit.NSLayoutManager.alloc().init()
        storage.addLayoutManager_(layout)
        container = AppKit.NSTextContainer.alloc().initWithSize_((0, 1e7))
        container.setWidthTracksTextView_(True)
        layout.addTextContainer_(container)

        # Sized by layout(), not by autoresizing: see there.
        self.scroll = AppKit.NSScrollView.alloc().initWithFrame_(view.bounds())
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setDrawsBackground_(False)
        # It never sits under the title bar; left on, a resize briefly thinks it
        # does and scrolls by the title bar's height.
        self.scroll.setAutomaticallyAdjustsContentInsets_(False)
        self.text = AppKit.NSTextView.alloc().initWithFrame_textContainer_(
            ((0, 0), self.scroll.contentSize()), container
        )
        self.text.setEditable_(False)
        self.text.setSelectable_(True)
        self.text.setDrawsBackground_(False)
        self.text.setTextContainerInset_((PAD, PAD))
        self.text.setMinSize_((0, self.scroll.contentSize().height))
        self.text.setMaxSize_((1e7, 1e7))
        self.text.setVerticallyResizable_(True)
        self.text.setHorizontallyResizable_(False)
        self.text.setAutoresizingMask_(AppKit.NSViewWidthSizable)
        self.scroll.setDocumentView_(self.text)
        view.addSubview_(self.scroll)
        if pane is None:
            self.window.setInitialFirstResponder_(self.text)

        # The system font, with digits of equal width so every time is too.
        font = AppKit.NSFont.monospacedDigitSystemFontOfSize_weight_(15, AppKit.NSFontWeightRegular)
        paragraph = AppKit.NSMutableParagraphStyle.alloc().init()
        # The words start at the same place after "Me:" and "Them:" (each is
        # followed by a tab), and wrapped lines start under them too.
        indent = (
            AppKit.NSAttributedString.alloc()
            .initWithString_attributes_("[00:00] ClaudeBot: ", {AppKit.NSFontAttributeName: font})
            .size()
            .width
        )
        paragraph.setTabStops_(
            [AppKit.NSTextTab.alloc().initWithTextAlignment_location_options_(AppKit.NSTextAlignmentLeft, indent, {})]
        )
        paragraph.setHeadIndent_(indent)
        paragraph.setParagraphSpacing_(PARAGRAPH_GAP)
        self.attributes = {
            AppKit.NSFontAttributeName: font,
            AppKit.NSForegroundColorAttributeName: AppKit.NSColor.whiteColor(),
            AppKit.NSParagraphStyleAttributeName: paragraph,
        }

        self.claude_attributes = {
            **self.attributes,
            AppKit.NSForegroundColorAttributeName: AppKit.NSColor.systemYellowColor(),
        }

        self.status = AppKit.NSTextField.wrappingLabelWithString_("")
        self.status.setFont_(AppKit.NSFont.systemFontOfSize_(13))
        self.status.setTextColor_(AppKit.NSColor.whiteColor().colorWithAlphaComponent_(0.45))
        self.status.setSelectable_(False)
        self.status.setHidden_(True)
        view.addSubview_(self.status)

        self.claude_button = AppKit.NSButton.buttonWithTitle_target_action_(
            "Invite ClaudeBot", self.delegate, "claudeClicked:"
        )
        self.claude_button.setToolTip_(INVITE_TIP)
        self.claude_button.setHidden_(on_claude is None)
        view.addSubview_(self.claude_button)
        self.voice_menu = AppKit.NSPopUpButton.alloc().initWithFrame_pullsDown_(((0, 0), (110, 24)), False)
        self.voice_menu.addItemsWithTitles_([VOICE_PREFIX + name for name in voices or []])
        if voice in (voices or []):
            self.voice_menu.selectItemWithTitle_(VOICE_PREFIX + voice)
        self.voice_menu.setTarget_(self.delegate)
        self.voice_menu.setAction_("voiceChanged:")
        self.voice_menu.setToolTip_("The voice ClaudeBot uses when it speaks in the call")
        self.voice_menu.setHidden_(on_claude is None or not voices)
        view.addSubview_(self.voice_menu)
        self.audience_menu = AppKit.NSPopUpButton.alloc().initWithFrame_pullsDown_(((0, 0), (150, 24)), False)
        self.audience_menu.addItemsWithTitles_([AUDIENCE_PREFIX + name for name in audiences or []])
        if audience in (audiences or []):
            self.audience_menu.selectItemWithTitle_(AUDIENCE_PREFIX + audience)
        self.audience_menu.setTarget_(self.delegate)
        self.audience_menu.setAction_("audienceChanged:")
        self.audience_menu.setToolTip_(
            "Who ClaudeBot is talking with. Team: the Convose team. "
            "Users: it talks like a friendly guest, never about the code, "
            "and keeps its takeaways out of the call's chat."
        )
        self.audience_menu.setHidden_(on_claude is None or not audiences)
        view.addSubview_(self.audience_menu)
        self.dev_button = AppKit.NSButton.buttonWithTitle_target_action_(
            DEV_TITLES[None], self.delegate, "devClicked:"
        )
        self.dev_button.setToolTip_(DEV_TIPS[None])
        self.dev_button.setHidden_(on_dev_server is None)
        view.addSubview_(self.dev_button)
        self.claude_label = AppKit.NSTextField.labelWithString_("")
        self.claude_label.setFont_(AppKit.NSFont.systemFontOfSize_(13))
        self.claude_label.setTextColor_(AppKit.NSColor.systemYellowColor().colorWithAlphaComponent_(0.8))
        self.claude_label.setHidden_(True)
        view.addSubview_(self.claude_label)
        self.layout()

    def open(self, started: datetime) -> None:
        """Start showing a new meeting, empty, and bring it to the front."""
        self.started = started
        self.lengths = []
        self.text.textStorage().setAttributedString_(AppKit.NSAttributedString.alloc().init())
        self.set_status(None)
        self.set_claude(None)
        self.set_dev(None)
        self.show_elapsed()
        if self.timer is None:
            self.timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                1.0, True, lambda timer: self.show_elapsed()
            )
            # Keep counting while a scroller is dragged or the window resized.
            AppKit.NSRunLoop.currentRunLoop().addTimer_forMode_(self.timer, AppKit.NSRunLoopCommonModes)
        self.front()

    def show_elapsed(self) -> None:
        seconds = max(0, int((datetime.now(self.started.tzinfo) - self.started).total_seconds()))
        hours, rest = divmod(seconds, 3600)
        minutes, seconds = divmod(rest, 60)
        elapsed = f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"
        self.window.setTitle_(f"{self.title_prefix}Meeting notes — {self.started:%H:%M} · {elapsed}")

    def insert(self, index: int, line: Line) -> None:
        """Show `line` as paragraph `index`. The view follows new lines only
        while it's scrolled to the bottom; otherwise what you're reading,
        and anything you've selected, stays where it is."""
        following = self.at_bottom()  # also lays out the text, so these are exact:
        clip = self.scroll.contentView()
        visible = clip.documentVisibleRect()
        # The paragraph at the top of the view. Look a gap's height inside the
        # top edge: the gap under a paragraph belongs to it, so an edge in that
        # gap would otherwise pick the paragraph above the first text shown.
        top = self.text.characterIndexForInsertionAtPoint_(
            (visible.origin.x + PAD, visible.origin.y + PARAGRAPH_GAP + 1)
        )
        anchor = 0  # where that paragraph starts
        for length in self.lengths:
            if anchor + length > top:
                break
            anchor += length
        height = self.text.frame().size.height

        paragraph = AppKit.NSAttributedString.alloc().initWithString_attributes_(
            format_line(line, tab=True) + "\n",
            self.claude_attributes if line.speaker == BOT else self.attributes,
        )
        offset = sum(self.lengths[:index])
        # NSTextView moves the selection along by itself when text goes in before it.
        self.text.textStorage().insertAttributedString_atIndex_(paragraph, offset)
        self.lengths.insert(index, paragraph.length())  # UTF-16 length, as NSString counts

        if following:
            self.scroll_to_end()
        elif offset <= anchor:
            # A line went in above what's on screen, or right before it: scroll
            # down by its height so the text you're reading doesn't jump.
            self.lay_out_text()
            grew = self.text.frame().size.height - height
            clip.scrollToPoint_((visible.origin.x, visible.origin.y + grew))
            self.scroll.reflectScrolledClipView_(clip)

    def lay_out_text(self) -> None:
        """Lay out all the text now, not lazily, so the text view's height
        is the real one before we measure or scroll by it."""
        self.text.layoutManager().ensureLayoutForTextContainer_(self.text.textContainer())
        self.text.sizeToFit()

    def at_bottom(self) -> bool:
        self.lay_out_text()
        visible = self.scroll.contentView().documentVisibleRect()
        return AppKit.NSMaxY(visible) >= self.text.frame().size.height - FOLLOW_SLACK

    def scroll_to_end(self) -> None:
        self.lay_out_text()
        self.text.scrollRangeToVisible_((self.text.textStorage().length(), 0))

    def set_status(self, text: str | None) -> None:
        """A dim line under the transcript; None hides it."""
        self.status.setStringValue_(text or "")
        self.status.setHidden_(text is None)
        self.layout()

    def set_claude(self, state: str | None, voice: bool = False) -> None:
        """None: not invited. "listening" or "thinking", or a problem to show.
        `voice`: a bot tab in the call is speaking its lines."""
        self.claude_button.setTitle_("Invite ClaudeBot" if state is None else "Dismiss ClaudeBot")
        self.claude_button.setToolTip_(INVITE_TIP if state is None else DISMISS_TIP)
        text = CLAUDE_STATES.get(state, state or "")
        self.claude_label.setStringValue_(text + " · voice on" if voice and state in CLAUDE_STATES else text)
        tip = CLAUDE_TIPS.get(state, text)  # a problem may be cut short: show all of it
        self.claude_label.setToolTip_(tip + VOICE_ON_TIP if voice and state in CLAUDE_STATES else tip)
        self.claude_label.setHidden_(state is None)
        self.layout()

    def set_dev(self, state: str | None) -> None:
        """The dev server button: None (off), "starting", "on", or
        "elsewhere" (something not started here listens on its port)."""
        self.dev_button.setTitle_(DEV_TITLES.get(state, DEV_TITLES[None]))
        self.dev_button.setToolTip_(DEV_TIPS.get(state, DEV_TIPS[None]))
        self.layout()

    def layout(self) -> None:
        """Make room under the transcript for the bar with the status line
        and the Claude button. Done by hand, after the window has resized but
        before the transcript has, so it can tell whether the view was
        following the end and keep it there: a shorter view would otherwise
        lose the last lines."""
        following = self.at_bottom()
        width, height = self.view.bounds().size
        left = PAD + self.text.textContainer().lineFragmentPadding()  # in line with the text
        right = width - PAD
        bar = 0  # height of the bar under the transcript
        h = 0
        if not self.claude_button.isHidden():
            self.claude_button.sizeToFit()
            w, h = self.claude_button.frame().size
            self.claude_button.setFrame_(((right - w, STATUS_GAP), (w, h)))
            right -= w + CONTROL_GAP
            bar = h
            if not self.voice_menu.isHidden():
                self.voice_menu.sizeToFit()
                vw, vh = self.voice_menu.frame().size
                self.voice_menu.setFrame_(((right - vw, STATUS_GAP + (h - vh) / 2), (vw, vh)))
                right -= vw + CONTROL_GAP
                bar = max(bar, vh)
            if not self.audience_menu.isHidden():
                self.audience_menu.sizeToFit()
                aw, ah = self.audience_menu.frame().size
                self.audience_menu.setFrame_(((right - aw, STATUS_GAP + (h - ah) / 2), (aw, ah)))
                right -= aw + CONTROL_GAP
                bar = max(bar, ah)
        if not self.dev_button.isHidden():
            self.dev_button.sizeToFit()
            dw, dh = self.dev_button.frame().size
            self.dev_button.setFrame_(((right - dw, STATUS_GAP + max(0, h - dh) / 2), (dw, dh)))
            right -= dw + CONTROL_GAP
            bar = max(bar, dh)
            h = h or dh
        if not self.claude_label.isHidden():  # with or without the button
            self.claude_label.sizeToFit()
            lw, lh = self.claude_label.frame().size
            lw = min(lw, max(0, right - left) / 2)  # leave room for the status
            h = h or lh
            self.claude_label.setFrame_(((right - lw, STATUS_GAP + (h - lh) / 2), (lw, lh)))
            right -= lw + CONTROL_GAP
            bar = max(bar, lh)
        if not self.status.isHidden():
            size = self.status.cell().cellSizeForBounds_(((0, 0), (max(0, right - left), 1e5)))
            y = STATUS_GAP + max(0, (bar - size.height) / 2)  # level with the button
            self.status.setFrame_(((left, y), (max(0, right - left), size.height)))
            bar = max(bar, size.height)
        bottom = bar + STATUS_GAP if bar else 0
        if self.bottom_space:  # everything above the space, status line included
            bottom += self.bottom_space
            for control in (self.status, self.claude_button, self.voice_menu, self.audience_menu,
                            self.dev_button, self.claude_label):
                (x, y), size = control.frame()
                control.setFrame_(((x, y + self.bottom_space), size))
        self.scroll.setFrame_(((0, bottom), (width, height - bottom)))
        if following:
            self.scroll_to_end()

    def ask_save(self, text: str, file_name: str, on_done: Callable[[str], None]) -> bool:
        """Ask Save… / Delete / Cancel; on_done later gets "saved", "deleted"
        or "cancelled", once. Returns False and does nothing if a question is
        already showing (its on_done is still to come), True if it asks."""
        if self.window.attachedSheet() is not None:
            return False  # AppKit would queue a second sheet and answer twice
        self.front()  # the question is no use if the window is hidden
        alert = AppKit.NSAlert.alloc().init()
        alert.setMessageText_("Save these meeting notes?")
        alert.setInformativeText_("If you delete them, they can't be brought back.")
        alert.addButtonWithTitle_("Save…")
        alert.addButtonWithTitle_("Delete").setHasDestructiveAction_(True)
        alert.addButtonWithTitle_("Cancel")  # this title also gets the Esc key

        def answered(response):
            if response == AppKit.NSAlertFirstButtonReturn:
                alert.window().orderOut_(None)  # one sheet at a time
                self.choose_file(text, file_name, on_done)
            elif response == AppKit.NSAlertSecondButtonReturn:
                on_done("deleted")
            else:
                on_done("cancelled")

        alert.beginSheetModalForWindow_completionHandler_(self.window, answered)
        return True

    def choose_file(self, text: str, file_name: str, on_done: Callable[[str], None]) -> None:
        panel = AppKit.NSSavePanel.savePanel()
        panel.setDirectoryURL_(AppKit.NSURL.fileURLWithPath_(str(Path.home() / "Desktop")))
        panel.setNameFieldStringValue_(file_name)
        # UTType comes with AppKit; looked up by name to avoid one more PyObjC package.
        panel.setAllowedContentTypes_([objc.lookUpClass("UTType").typeWithIdentifier_("public.plain-text")])

        def chosen(response):
            if response != AppKit.NSModalResponseOK:
                on_done("cancelled")
                return
            panel.orderOut_(None)
            self.write(panel.URL().path(), text, on_done)

        panel.beginSheetModalForWindow_completionHandler_(self.window, chosen)

    def write(self, path: str, text: str, on_done: Callable[[str], None]) -> None:
        try:
            Path(path).write_text(text, encoding="utf-8")
        except Exception as error:  # any failure: on_done must still be called
            alert = AppKit.NSAlert.alloc().init()
            alert.setMessageText_("Couldn't save the meeting notes")
            alert.setInformativeText_(getattr(error, "strerror", None) or str(error))
            alert.beginSheetModalForWindow_completionHandler_(self.window, lambda response: on_done("cancelled"))
            return
        on_done("saved")

    def request_close(self) -> None:
        if self.window.attachedSheet() is None:  # a sheet means it's already asking
            self.on_close_requested()

    def close(self) -> None:
        """Really close it (the red button only asks)."""
        if self.timer is not None:
            self.timer.invalidate()
            self.timer = None
        if self.pane is None:  # a pane is hidden by its window's owner
            self.window.close()

    def front(self) -> None:
        self.window.makeKeyAndOrderFront_(None)
        AppKit.NSApplication.sharedApplication().activate()


if __name__ == "__main__":
    # Demo: uv run meeting_window.py, then close the window to try Save… / Delete / Cancel.
    import signal
    from PyObjCTools import AppHelper

    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C quits at once
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    started = datetime.now()
    shown = []  # the demo's own copy of the lines, for the saved text
    invited = []  # non-empty while Claude is invited
    words = "so the plan for next week is to finish the release notes and then check the numbers again before Friday".split()

    def add_line():
        n = len(shown)
        now = datetime.now().timestamp()
        if n % 7 == 6:  # an older line turning up late goes in at the top
            line, index = Line("Me", started.timestamp() - 60, started.timestamp() - 58, f"(late) line {n}"), 0
        elif invited and n % 5 == 4:
            line, index = Line(BOT, now, now, f"line {n}: the release notes can wait; the numbers can't."), n
        else:
            text = f"line {n}: " + " ".join(words[: 4 + n * 3 % len(words)])
            line, index = Line(("Me", "Them")[n % 2], now, now + 2, text), n
        if invited:
            notes.set_claude("thinking" if n % 5 == 3 else "listening")
        shown.insert(index, line)
        notes.insert(index, line)

    def done(result):
        print(result, flush=True)
        if result != "cancelled":
            notes.close()
            AppHelper.stopEventLoop()

    def close_requested():
        text = "\n".join(format_line(l) for l in shown) + "\n"
        notes.ask_save(text, default_file_name(started), done)

    def toggle_claude():
        if invited:
            invited.clear()
        else:
            invited.append(True)
        notes.set_claude("listening" if invited else None)

    voices = ["Puck", "Heart"]
    notes = MeetingWindow(close_requested, toggle_claude, voices, voices[0],
                          lambda name: print("voice:", name, flush=True))
    notes.open(started)
    notes.set_status("Loading the model…")
    AppHelper.callLater(3, lambda: notes.set_status(None))
    timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.5, True, lambda t: add_line())
    AppHelper.runEventLoop()
