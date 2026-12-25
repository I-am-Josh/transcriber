"""Transcriber's window: the meeting notes, over the whole page, and a bar
floating at the bottom with its voice, and what powers that, and what you can
start: the voice bot in a Convose call (for users or for the team), the notes and
the bot's log, which opens beside the notes. Until Start is pressed nothing is recorded, and the
page only says so.

Main thread only.
"""
from typing import Callable

import AppKit
import objc
import Quartz

from meeting_voice import powered_by

TITLE = "Transcriber"
HINT = "Press Start meeting notes to write down both sides of a call.\nNothing is recorded until then."
LOG_SHARE = 1 / 3  # of the window's width the voice log takes when open
BUTTON_RADIUS = 6
FADE = 0.15  # s a button takes to come back after a press
BAR_SPACE = 194  # pt kept clear under the notes, so the bar never covers them
BAR_GAP = 18  # pt between the bar and the window's bottom edge
BAR_BUTTON_HEIGHT = 44  # every control in the bar, menu included
BAR_FONT = 15
BAR_FILL = (0.25, 0.25, 0.28)  # one colour for the whole bar
BAR_TEXT = (0.97, 0.97, 0.97)
CALL_TITLES = {"Users": "Voice bot → call · Users", "Team": "Voice bot → call · Team"}
LOG_TITLES = {False: "Voice bot log", True: "Hide voice bot log"}
MEETING_TITLES = {False: "Start meeting notes", True: "End meeting notes"}
# What things do, shown on hover.
CALL_TIPS = {
    "Users": "Puts the voice bot chosen above in a call with Convose users: in a new English group, or in "
             "the call its browser tab is already in. Opens that tab, and starts the web app, if they aren't open yet.",
    # With GROUPS_TITLE off.
    "Users, no group": "Puts the voice bot chosen above in a call with Convose users: join a call from the bot's "
                       "browser tab. Opens that tab, and starts the web app, if they aren't open yet.",
    "Team": "Puts the voice bot chosen above in a call with the Convose team: join the call from the bot's "
            "browser tab. Opens that tab, and starts the web app, if they aren't open yet.",
}
GROUPS_TITLE = "Auto create and join groups"
GROUPS_TIP = ("On: with Users, the voice bot creates a new English group and joins its call. When people there have "
              "talked with each other for 5 minutes without needing it, it leaves and does the same again. "
              "Off: it creates no groups and stays in the call you put it in. In Team calls it never creates groups.")
MEETING_TIPS = {
    False: "Your private meeting notes: both sides of the call written down, "
           "with ClaudeBot's notes and the tasks you ask it for",
    True: "Ends the meeting notes; you're asked whether to save them",
}


class Flat:
    """What a flat button and the menu share: its fill lightens under the
    pointer and darkens while pressed."""

    @objc.python_method
    def set_fill(self, fill: tuple):
        self.fill, self.hovered, self.pressed = fill, False, False
        self.setWantsLayer_(True)
        self.layer().setCornerRadius_(BUTTON_RADIUS)
        self.addTrackingArea_(AppKit.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            ((0, 0), (0, 0)), AppKit.NSTrackingMouseEnteredAndExited | AppKit.NSTrackingActiveAlways
            | AppKit.NSTrackingInVisibleRect, self, None))
        self.paint()

    @objc.python_method
    def paint(self, fade=False):
        r, g, b = self.fill
        if self.pressed:
            r, g, b = (c * 0.7 for c in self.fill)
        elif self.hovered:
            r, g, b = (c + (1 - c) * 0.15 for c in self.fill)
        layer = self.layer()
        before = layer.backgroundColor()
        layer.removeAnimationForKey_("fade")
        layer.setBackgroundColor_(Quartz.CGColorCreateGenericRGB(r, g, b, 1))
        if fade:
            animation = Quartz.CABasicAnimation.animationWithKeyPath_("backgroundColor")
            animation.setFromValue_(before)
            animation.setDuration_(FADE)
            layer.addAnimation_forKey_(animation, "fade")

    @objc.python_method
    def under_pointer(self) -> bool:
        if self.window() is None:
            return False
        point = self.convertPoint_fromView_(self.window().mouseLocationOutsideOfEventStream(), None)
        return self.mouse_inRect_(point, self.visibleRect())

    @objc.python_method
    def press(self, down: bool):
        released = self.pressed and not down
        self.pressed = down
        if not down:
            self.hovered = self.under_pointer()  # exits can go missing while the mouse is held
        self.paint(fade=released)
        if down:
            Quartz.CATransaction.flush()  # shown even if the click's action redraws at once

    @objc.python_method
    def hover(self, over: bool):
        self.hovered = over
        self.paint()


class FlatCell(AppKit.NSButtonCell):
    def highlight_withFrame_inView_(self, down, frame, view):
        """Called on press and release, and on dragging off and back on."""
        objc.super(FlatCell, self).highlight_withFrame_inView_(down, frame, view)
        view.press(bool(down))


class FlatButton(AppKit.NSButton, Flat):
    @classmethod
    def cellClass(cls):
        return FlatCell

    def updateTrackingAreas(self):
        """Laid out: a new button under a still pointer gets no enter."""
        objc.super(FlatButton, self).updateTrackingAreas()
        self.hover(self.under_pointer())

    def mouseEntered_(self, event):
        self.hover(True)

    def mouseExited_(self, event):
        self.hover(False)

    def mouseDown_(self, event):
        objc.super(FlatButton, self).mouseDown_(event)  # returns on release
        self.press(False)


class FlatMenu(AppKit.NSPopUpButton, Flat):
    def updateTrackingAreas(self):
        objc.super(FlatMenu, self).updateTrackingAreas()
        self.hover(self.under_pointer())

    def mouseEntered_(self, event):
        self.hover(True)

    def mouseExited_(self, event):
        self.hover(False)

    def mouseDown_(self, event):
        self.press(True)
        objc.super(FlatMenu, self).mouseDown_(event)  # returns when the menu closes
        self.press(False)


class PageWindow(AppKit.NSWindow):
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
        return objc.super(PageWindow, self).performKeyEquivalent_(event)


class MainDelegate(AppKit.NSObject):
    def windowShouldClose_(self, window):
        self.owner.request_close()
        return False  # request_close() closes it, if it's to close

    def callClicked_(self, sender):
        audience = sender.identifier()
        self.owner.on_call(None if audience == "remove" else audience)

    def meetingClicked_(self, sender):
        self.owner.on_meeting()

    def logClicked_(self, sender):
        self.owner.toggle_log()

    def groupsClicked_(self, sender):
        self.owner.set_auto_groups(bool(sender.state()))

    def voiceChanged_(self, sender):
        self.owner.on_voice(self.owner.voices[sender.indexOfSelectedItem()])


def fill(view, parent):
    """Put `view` in `parent`, as big as it, whatever size that gets."""
    view.setFrame_(parent.bounds())
    view.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
    parent.addSubview_(view)


class MainWindow:
    def __init__(self, on_call: Callable[[str | None], None], on_meeting: Callable[[], None],
                 voices: list[str], voice: str | None, on_voice: Callable[[str], None],
                 auto_groups: bool = True, on_auto_groups: Callable[[bool], None] = lambda on: None):
        """`on_call` puts ClaudeBot in the call for "Users" or "Team" (None
        takes it out), `on_meeting` starts or ends meeting notes (shown in
        `notes_pane`), and `on_voice` picks one of `voices` (`voice` is shown).
        `on_auto_groups` is told when that is turned on or off."""
        self.on_call = on_call
        self.on_meeting = on_meeting
        self.voices, self.voice, self.on_voice = voices, voice, on_voice
        self.auto_groups, self.on_auto_groups = auto_groups, on_auto_groups
        self.call = None  # the audience ClaudeBot is in the call for, if it is
        self.meeting = False  # meeting notes are running
        self.delegate = MainDelegate.alloc().init()
        self.delegate.owner = self

        style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable)
        self.window = PageWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (940, 760)), style, AppKit.NSBackingStoreBuffered, False)
        self.window.setTitle_(TITLE)
        self.window.setReleasedWhenClosed_(False)
        self.window.setContentMinSize_((900, 320))  # the bar fits
        self.window.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        self.window.setDelegate_(self.delegate)
        # The whole screen (bar the menu bar and Dock), every time it opens.
        screen = AppKit.NSScreen.mainScreen()
        if screen is not None:
            self.window.setFrame_display_(screen.visibleFrame(), False)
        else:
            self.window.center()
        content = self.window.contentView()

        # Side by side: the page, and the voice log when it's open.
        self.split = AppKit.NSSplitView.alloc().init()
        self.split.setVertical_(True)
        self.split.setDividerStyle_(AppKit.NSSplitViewDividerStyleThin)
        fill(self.split, content)
        page = AppKit.NSView.alloc().initWithFrame_(self.split.bounds())
        page.setWantsLayer_(True)
        page.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.08, 1))
        self.split.addSubview_(page)
        # voice_log.VoiceLog fills this in; hidden until its button is clicked.
        self.log_pane = AppKit.NSView.alloc().initWithFrame_(self.split.bounds())
        self.log_pane.setHidden_(True)
        self.split.addSubview_(self.log_pane)
        self.log_width = self.log_pane.widthAnchor().constraintEqualToAnchor_multiplier_(
            self.split.widthAnchor(), LOG_SHARE)
        self.log_width.setPriority_(AppKit.NSLayoutPriorityDefaultHigh)

        # On the page: the notes while they run (MeetingWindow fills them in), else the hint.
        self.notes_pane = AppKit.NSView.alloc().init()
        self.notes_pane.setHidden_(True)
        fill(self.notes_pane, page)
        self.hint = AppKit.NSTextField.labelWithString_(HINT)
        self.hint.setAlignment_(AppKit.NSTextAlignmentCenter)
        self.hint.setFont_(AppKit.NSFont.systemFontOfSize_(15))
        self.hint.setTextColor_(AppKit.NSColor.whiteColor().colorWithAlphaComponent_(0.5))
        self.hint.setTranslatesAutoresizingMaskIntoConstraints_(False)
        page.addSubview_(self.hint)

        # The floating bar, over the whole window, so it fits with the log open or not.
        self.bar = AppKit.NSVisualEffectView.alloc().init()
        self.bar.setMaterial_(AppKit.NSVisualEffectMaterialHUDWindow)
        self.bar.setBlendingMode_(AppKit.NSVisualEffectBlendingModeWithinWindow)
        self.bar.setState_(AppKit.NSVisualEffectStateActive)
        self.bar.setWantsLayer_(True)
        self.bar.layer().setCornerRadius_(16)
        self.bar.layer().setMasksToBounds_(True)
        self.bar.setTranslatesAutoresizingMaskIntoConstraints_(False)
        content.addSubview_(self.bar)
        self.bar_row = AppKit.NSStackView.alloc().init()
        self.bar_row.setOrientation_(AppKit.NSUserInterfaceLayoutOrientationHorizontal)
        self.bar_row.setAlignment_(AppKit.NSLayoutAttributeCenterY)
        self.bar_row.setSpacing_(10)
        # The voice above the buttons, always in sight.
        self.bar_rows = AppKit.NSStackView.alloc().init()
        self.bar_rows.setOrientation_(AppKit.NSUserInterfaceLayoutOrientationVertical)
        self.bar_rows.setSpacing_(10)
        self.bar_rows.setEdgeInsets_(AppKit.NSEdgeInsets(12, 14, 12, 14))
        self.bar_rows.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.bar_rows.addArrangedSubview_(self.voice_menu())
        self.groups_box = self.make_groups_box()
        self.bar_rows.addArrangedSubview_(self.groups_box)
        self.bar_rows.addArrangedSubview_(self.bar_row)
        self.bar.addSubview_(self.bar_rows)
        for constraint in (
            self.hint.centerXAnchor().constraintEqualToAnchor_(page.centerXAnchor()),
            self.hint.centerYAnchor().constraintEqualToAnchor_(page.centerYAnchor()),
            self.bar.centerXAnchor().constraintEqualToAnchor_(content.centerXAnchor()),
            self.bar.bottomAnchor().constraintEqualToAnchor_constant_(content.bottomAnchor(), -BAR_GAP),
            self.bar_rows.topAnchor().constraintEqualToAnchor_(self.bar.topAnchor()),
            self.bar_rows.bottomAnchor().constraintEqualToAnchor_(self.bar.bottomAnchor()),
            self.bar_rows.leadingAnchor().constraintEqualToAnchor_(self.bar.leadingAnchor()),
            self.bar_rows.trailingAnchor().constraintEqualToAnchor_(self.bar.trailingAnchor()),
        ):
            constraint.setActive_(True)
        self.build_bar()

    def add_button(self, title: str, action: str, tip: str, identifier: str | None = None) -> None:
        """A flat button in the bar: all the same colour and height."""
        button = FlatButton.buttonWithTitle_target_action_(title, self.delegate, action)
        button.setBordered_(False)
        button.set_fill(BAR_FILL)
        button.setAttributedTitle_(AppKit.NSAttributedString.alloc().initWithString_attributes_(title, {
            AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_weight_(BAR_FONT, AppKit.NSFontWeightSemibold),
            AppKit.NSForegroundColorAttributeName: AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*BAR_TEXT, 1),
        }))
        button.widthAnchor().constraintEqualToConstant_(
            button.attributedTitle().size().width + 2 * BAR_BUTTON_HEIGHT * 0.6).setActive_(True)
        button.heightAnchor().constraintEqualToConstant_(BAR_BUTTON_HEIGHT).setActive_(True)
        button.setIdentifier_(identifier)
        button.setToolTip_(tip)
        self.bar_row.addArrangedSubview_(button)

    def voice_menu(self) -> FlatMenu:
        # Looks like the buttons: no bezel, the same fill, height and font.
        menu = FlatMenu.alloc().initWithFrame_pullsDown_(((0, 0), (120, BAR_BUTTON_HEIGHT)), False)
        menu.addItemsWithTitles_([powered_by(name) for name in self.voices])
        if self.voice in self.voices:
            menu.selectItemWithTitle_(powered_by(self.voice))
        menu.setBordered_(False)
        menu.setFont_(AppKit.NSFont.systemFontOfSize_weight_(BAR_FONT, AppKit.NSFontWeightSemibold))
        menu.set_fill(BAR_FILL)
        menu.heightAnchor().constraintEqualToConstant_(BAR_BUTTON_HEIGHT).setActive_(True)
        menu.widthAnchor().constraintEqualToConstant_(
            menu.intrinsicContentSize().width + 2 * BAR_BUTTON_HEIGHT * 0.4).setActive_(True)
        menu.setTarget_(self.delegate)
        menu.setAction_("voiceChanged:")
        menu.setToolTip_("Which voice bot goes in the call, and who does what in it. "
                         "It can be changed during a call.")
        return menu

    def make_groups_box(self):
        box = AppKit.NSButton.checkboxWithTitle_target_action_(GROUPS_TITLE, self.delegate, "groupsClicked:")
        box.setFont_(AppKit.NSFont.systemFontOfSize_weight_(BAR_FONT, AppKit.NSFontWeightSemibold))
        box.setState_(self.auto_groups)
        box.setToolTip_(GROUPS_TIP)
        return box

    def set_auto_groups(self, on: bool) -> None:
        self.auto_groups = on
        self.on_auto_groups(on)
        self.build_bar()  # the Users button's tip says whether it creates a group

    def build_bar(self) -> None:
        for view in list(self.bar_row.arrangedSubviews()):
            self.bar_row.removeView_(view)
        if self.call is None:
            for audience, title in CALL_TITLES.items():
                tip = "Users, no group" if audience == "Users" and not self.auto_groups else audience
                self.add_button(title, "callClicked:", CALL_TIPS[tip], audience)
        else:
            self.add_button(f"Take the voice bot out of the call · {self.call}", "callClicked:",
                            "The voice bot stops listening, talking and writing. Its browser tab stays in the call.", "remove")
        self.add_button(MEETING_TITLES[self.meeting], "meetingClicked:", MEETING_TIPS[self.meeting])
        self.add_button(LOG_TITLES[not self.log_pane.isHidden()], "logClicked:",
                        "Exactly what Claude hears in the call and is sent, as it happens, and what the voice bot says and writes")

    def set_call(self, audience: str | None) -> None:
        self.call = audience
        if audience is not None:
            self.show_log(True)  # it stays when ClaudeBot leaves, to read back
        self.build_bar()

    def show_log(self, shown: bool) -> None:
        """Beside the notes, a third of the width. A constraint: the split view
        lays its panes out by their constraints, not by the frames they're given."""
        self.log_pane.setHidden_(not shown)
        self.log_width.setActive_(shown)
        self.split.adjustSubviews()

    def toggle_log(self) -> None:
        self.show_log(self.log_pane.isHidden())
        self.build_bar()

    def set_meeting(self, running: bool) -> None:
        """Meeting notes started (they fill the page) or ended (back to the hint)."""
        self.meeting = running
        self.build_bar()
        self.notes_pane.setHidden_(not running)
        self.hint.setHidden_(running)
        if not running:
            self.window.setTitle_(TITLE)

    def show(self) -> None:
        self.window.makeKeyAndOrderFront_(None)
        AppKit.NSApplication.sharedApplication().activate()

    def request_close(self) -> None:
        """The red button or Cmd+W: ends running notes, asking about them
        first, so nothing goes on being recorded out of sight."""
        if self.window.attachedSheet() is not None:
            return  # it's already asking
        if self.meeting:
            self.on_meeting()
        else:
            self.window.close()


if __name__ == "__main__":
    # Demo, with made-up notes and nothing recorded: uv run main_window.py
    import signal
    from datetime import datetime

    from PyObjCTools import AppHelper

    from meeting import BOT, Line, default_file_name, format_line
    from meeting_window import MeetingWindow
    from voice_log import VoiceLog

    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C quits at once
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    shown = []  # the demo's own copy of the lines, for the saved text
    words = "so the plan for next week is to finish the release notes and then check the numbers again before Friday".split()

    def add_line():
        if not window.meeting:
            return
        n, now = len(shown), datetime.now().timestamp()
        if n % 7 == 6:  # an older line turning up late goes in at the top
            line, index = Line("Me", now - 60, now - 58, f"(late) line {n}"), 0
        elif n % 5 == 4:
            line, index = Line(BOT, now, now, f"line {n}: the release notes can wait; the numbers can't."), n
        else:
            line, index = Line(("Me", "Them")[n % 2], now, now + 2, f"line {n}: " + " ".join(words[: 4 + n * 3 % len(words)])), n
        shown.insert(index, line)
        notes.insert(index, line)

    def answered(result):
        if result != "cancelled":
            notes.close()
            window.set_meeting(False)

    def start_or_end():
        if window.meeting:
            text = "\n".join(format_line(line) for line in shown) + "\n"
            notes.ask_save(text, default_file_name(datetime.now()), answered)
        else:
            shown.clear()
            notes.open(datetime.now())
            window.set_meeting(True)

    window = MainWindow(on_call=lambda audience: window.set_call(audience), on_meeting=start_or_end,
                        voices=["ElevenLabs", "Puck", "Heart"], voice="ElevenLabs", on_voice=print)
    VoiceLog(window.log_pane, bottom_space=BAR_SPACE)
    notes = MeetingWindow(window.notes_pane, on_claude=lambda: notes.set_claude("listening"), bottom_space=BAR_SPACE)
    timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.5, True, lambda timer: add_line())
    window.show()
    AppHelper.runEventLoop()
