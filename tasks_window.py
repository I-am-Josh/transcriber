"""Claude tasks window, Transcriber's dashboard: what Claude did after a
Ctrl+Fn request, to check, and what tasks left running. A bar floats at the
bottom with what you can start: ClaudeBot in the Convose call (for users or
for the team), meeting notes and ClaudeBot's voice.

Main thread only. One row per task, all the same height: where it worked,
the first line of what it did, the time, and solid buttons on the right. The
arrow on the left opens the details (all of the summary, what it chose, what
Josh said) under that row only. "Done" moves a row down into Checked; "Open"
resumes its conversation in Terminal; "Stop" ends something left running.
Clicking a row anywhere but its buttons opens it too. Checked tasks are folded
away under their heading until it's clicked.
"""
from datetime import datetime
from pathlib import Path
from typing import Callable

import AppKit
import objc
import Quartz

from meeting_window import VOICE_PREFIX

PAD = 20  # around the list
ROW_HEIGHT = 34  # of a row's one line, so every row is the same height collapsed
ROW_PAD = 12  # inside a row's card
ROW_GAP = 8  # between rows
BUTTON_WIDTH = 76
TITLE = "Transcriber dashboard"
NOTES_SHARE = 1 / 3  # of the window's width the meeting notes take when open
JOBS_EVERY = 2  # seconds between looks at the running jobs
BUTTON_HEIGHT = 30
BUTTON_RADIUS = 6
FADE = 0.15  # s a button takes to come back after a press
BAR_SPACE = 110  # pt kept clear under the list, so its last row can scroll above the bar
BAR_GAP = 18  # pt between the bar and the window's bottom edge
BAR_BUTTON_HEIGHT = 44  # every control in the bar, menu included
BAR_FONT = 15
BAR_FILL = (0.25, 0.25, 0.28)  # one colour for the whole bar
BAR_TEXT = (0.97, 0.97, 0.97)
# What things do, shown on hover.
BUTTON_TIPS = {
    "Stop": "Shuts down this thing a task left running",
    "Cancel": "Stops this task and removes it from the list. Changes it has already made stay.",
    "Undo": "Asks Claude to put back everything this task changed",
    "Open": "Carries on this task's conversation in the Convose app, or in Terminal if that's closed",
    "Done": "Marks this as looked at and moves it to Checked. Nothing in your code changes.",
}
CALL_TITLES = {"Users": "Claude → call · Users", "Team": "Claude → call · Team"}
LOG_TITLES = {False: "Claude voice log", True: "Hide Claude voice log"}
MEETING_TITLES = {False: "Start meeting notes", True: "End meeting notes"}
CALL_TIPS = {
    "Users": "Puts Claude in the Convose call to talk with Convose users: a friendly guest that "
             "never talks about the code. The bot tab (?bot=1&voice=claude) must be in the call.",
    "Team": "Puts Claude in the Convose call to talk with the Convose team. "
            "The bot tab (?bot=1&voice=claude) must be in the call.",
}
SECTION_TIPS = {
    "Running": "Things tasks started that are still running, such as a dev server",
    "To check": "Tasks you haven't marked Done yet",
    "Checked": "Tasks you've marked Done. Click to show or hide them.",
}
MARK_TIPS = {
    "running": "Still working",
    "undoing": "Undoing its changes",
    "done": "Finished",
    "undone": "Its changes were undone",
}


def when(item: dict) -> str:
    try:
        started = datetime.fromisoformat(item["started"])
    except (KeyError, ValueError):
        return ""
    today = datetime.now().date() == started.date()
    return started.strftime("%H:%M" if today else "%d %b, %H:%M")


def where(task: dict) -> str:
    by = f"{task['by']} · " if task.get("by") else ""  # ClaudeBot's, from a meeting
    if task.get("state") == "running":
        return by + "Working"
    if task.get("state") == "undoing":
        return by + "Undoing"
    if not task.get("folder"):
        return by + {"done": "Done", "undone": "Undone"}.get(task.get("state"), "Didn't finish")
    name = Path(task["folder"]).name
    return f"{name} · {task['branch']}" if task.get("branch") else name


def first_line(text: str) -> str:
    return (text or "").strip().split("\n")[0]


def white(alpha=1.0):
    return AppKit.NSColor.whiteColor().colorWithAlphaComponent_(alpha)


def label(text: str, size=14, weight=None, color=None, wraps=False):
    field = AppKit.NSTextField.wrappingLabelWithString_(text) if wraps else AppKit.NSTextField.labelWithString_(text)
    field.setFont_(AppKit.NSFont.systemFontOfSize_weight_(size, weight or AppKit.NSFontWeightRegular))
    field.setTextColor_(color or white())
    if not wraps:
        field.setLineBreakMode_(AppKit.NSLineBreakByTruncatingTail)
        field.cell().setUsesSingleLineMode_(True)
    return field


def pin_width(view, to, inset=0.0):
    view.widthAnchor().constraintEqualToAnchor_constant_(to.widthAnchor(), -inset).setActive_(True)


class FlippedView(AppKit.NSView):
    """The list's document view: flipped, so the rows start at the top."""

    def isFlipped(self):
        return True


class Flat:
    """What a flat button and the menu share: its fill lightens under the
    pointer (a near-white one darkens) and darkens while pressed."""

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
        elif self.hovered and min(self.fill) > 0.8:
            r, g, b = (c * 0.9 for c in self.fill)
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
        """Laid out or scrolled: a new button under a still pointer gets no enter."""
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


class TasksDelegate(AppKit.NSObject):
    def toggleClicked_(self, sender):
        self.owner.toggle(sender.identifier())

    def doneClicked_(self, sender):
        self.owner.on_done(sender.identifier())

    def openClicked_(self, sender):
        task = next((t for t in self.owner.items() if t["id"] == sender.identifier()), None)
        if task is not None:
            self.owner.on_open(task)

    def stopClicked_(self, sender):
        self.owner.on_stop(sender.identifier())
        self.owner.refresh()

    def undoClicked_(self, sender):
        self.owner.on_undo(sender.identifier())

    def cancelClicked_(self, sender):
        self.owner.on_cancel(sender.identifier())

    def rowClicked_(self, recognizer):
        """A click on a row, not on one of its buttons: opens or closes it."""
        card = recognizer.view()
        hit = card.hitTest_(card.convertPoint_toView_(recognizer.locationInView_(card), card.superview()))
        while hit is not None and hit is not card:
            if isinstance(hit, AppKit.NSButton):
                return
            hit = hit.superview()
        self.owner.toggle(card.identifier())

    def checkedClicked_(self, sender):
        self.owner.show_checked = not self.owner.show_checked
        self.owner.refresh()

    def callClicked_(self, sender):
        audience = sender.identifier()
        self.owner.on_call(None if audience == "remove" else audience)

    def meetingClicked_(self, sender):
        self.owner.on_meeting()

    def logClicked_(self, sender):
        self.owner.toggle_log()

    def voiceChanged_(self, sender):
        self.owner.on_voice(sender.titleOfSelectedItem()[len(VOICE_PREFIX):])


class TasksWindow:
    def __init__(self, items: Callable[[], list[dict]], on_done: Callable[[str], None],
                 on_open: Callable[[dict], None], jobs: Callable[[], list[dict]] = list,
                 on_stop: Callable[[str], None] = lambda job_id: None,
                 on_undo: Callable[[str], None] = lambda task_id: None,
                 on_cancel: Callable[[str], None] = lambda task_id: None,
                 on_call: Callable[[str | None], None] | None = None,
                 on_meeting: Callable[[], None] | None = None,
                 voices: list[str] | None = None, voice: str | None = None,
                 on_voice: Callable[[str], None] | None = None):
        """`jobs` lists what tasks left running (see bg_jobs.py), `on_stop`
        ends one, `on_undo` has a task undo everything it changed, and
        `on_cancel` stops one that's still working. The bar: `on_call` puts
        ClaudeBot in the call for "Users" or "Team" (None takes it out),
        `on_meeting` starts or ends meeting notes (shown in `notes_pane`, beside
        the tasks), and `on_voice` picks one of `voices` (`voice` is shown)."""
        self.items = items
        self.on_done = on_done
        self.on_open = on_open
        self.jobs = jobs
        self.on_stop = on_stop
        self.on_undo = on_undo
        self.on_cancel = on_cancel
        self.on_call = on_call
        self.on_meeting = on_meeting
        self.voices, self.voice, self.on_voice = voices or [], voice, on_voice
        self.call = None  # the audience ClaudeBot is in the call for, if it is
        self.meeting = False  # meeting notes are running
        self.show_checked = False  # the Checked list is folded away until asked for
        self.expanded: set[str] = set()  # ids of the rows showing their details
        self.shown_jobs = None  # the job ids last shown, so the poll only redraws on a change
        self.delegate = TasksDelegate.alloc().init()
        self.delegate.owner = self

        style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable)
        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (940, 760)), style, AppKit.NSBackingStoreBuffered, False)
        self.window.setTitle_(TITLE)
        self.window.setReleasedWhenClosed_(False)
        self.window.setContentMinSize_((560, 320))
        self.window.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        # The whole screen (bar the menu bar and Dock), every time it opens.
        screen = AppKit.NSScreen.mainScreen()
        if screen is not None:
            self.window.setFrame_display_(screen.visibleFrame(), False)
        else:
            self.window.center()

        # Side by side: the tasks, and the meeting notes while they run.
        self.split = AppKit.NSSplitView.alloc().initWithFrame_(self.window.contentView().bounds())
        self.split.setVertical_(True)
        self.split.setDividerStyle_(AppKit.NSSplitViewDividerStyleThin)
        self.split.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        self.window.contentView().addSubview_(self.split)
        content = AppKit.NSView.alloc().initWithFrame_(self.split.bounds())
        content.setWantsLayer_(True)
        content.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.07, 1))
        self.split.addSubview_(content)
        # MeetingWindow fills this in (see its `pane`); hidden until notes start.
        self.notes_pane = AppKit.NSView.alloc().initWithFrame_(self.split.bounds())
        self.notes_pane.setHidden_(True)
        self.split.addSubview_(self.notes_pane)
        # voice_log.VoiceLog fills this in; hidden until its button is clicked.
        self.log_pane = AppKit.NSView.alloc().initWithFrame_(self.split.bounds())
        self.log_pane.setHidden_(True)
        self.split.addSubview_(self.log_pane)
        self.widths = {}  # pane -> the constraint keeping it a third of the width (see show_pane)

        self.scroll = AppKit.NSScrollView.alloc().init()
        self.scroll.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setDrawsBackground_(False)
        content.addSubview_(self.scroll)
        document = FlippedView.alloc().init()
        document.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.scroll.setDocumentView_(document)
        self.list = AppKit.NSStackView.alloc().init()
        self.list.setOrientation_(AppKit.NSUserInterfaceLayoutOrientationVertical)
        self.list.setAlignment_(AppKit.NSLayoutAttributeLeading)
        self.list.setSpacing_(ROW_GAP)
        self.list.setTranslatesAutoresizingMaskIntoConstraints_(False)
        document.addSubview_(self.list)

        clip = self.scroll.contentView()
        for constraint in (
            self.scroll.topAnchor().constraintEqualToAnchor_(content.topAnchor()),
            self.scroll.leadingAnchor().constraintEqualToAnchor_(content.leadingAnchor()),
            self.scroll.trailingAnchor().constraintEqualToAnchor_(content.trailingAnchor()),
            self.scroll.bottomAnchor().constraintEqualToAnchor_(content.bottomAnchor()),
            document.topAnchor().constraintEqualToAnchor_(clip.topAnchor()),
            document.leadingAnchor().constraintEqualToAnchor_(clip.leadingAnchor()),
            document.widthAnchor().constraintEqualToAnchor_(clip.widthAnchor()),
            self.list.topAnchor().constraintEqualToAnchor_constant_(document.topAnchor(), PAD),
            self.list.leadingAnchor().constraintEqualToAnchor_constant_(document.leadingAnchor(), PAD),
            self.list.trailingAnchor().constraintEqualToAnchor_constant_(document.trailingAnchor(), -PAD),
            self.list.bottomAnchor().constraintEqualToAnchor_constant_(
                document.bottomAnchor(), -(BAR_SPACE if on_call else PAD)),
        ):
            constraint.setActive_(True)

        # The floating bar, over the bottom of the list.
        self.bar = None
        if on_call is not None:
            self.bar = AppKit.NSVisualEffectView.alloc().init()
            self.bar.setMaterial_(AppKit.NSVisualEffectMaterialHUDWindow)
            self.bar.setBlendingMode_(AppKit.NSVisualEffectBlendingModeWithinWindow)
            self.bar.setState_(AppKit.NSVisualEffectStateActive)
            self.bar.setWantsLayer_(True)
            self.bar.layer().setCornerRadius_(16)
            self.bar.layer().setMasksToBounds_(True)
            self.bar.setTranslatesAutoresizingMaskIntoConstraints_(False)
            # Over the whole window, tasks and notes alike, so it fits either way.
            self.window.contentView().addSubview_(self.bar)
            self.bar_row = AppKit.NSStackView.alloc().init()
            self.bar_row.setOrientation_(AppKit.NSUserInterfaceLayoutOrientationHorizontal)
            self.bar_row.setAlignment_(AppKit.NSLayoutAttributeCenterY)
            self.bar_row.setSpacing_(10)
            self.bar_row.setEdgeInsets_(AppKit.NSEdgeInsets(12, 14, 12, 14))
            self.bar_row.setTranslatesAutoresizingMaskIntoConstraints_(False)
            self.bar.addSubview_(self.bar_row)
            for constraint in (
                self.bar.centerXAnchor().constraintEqualToAnchor_(self.window.contentView().centerXAnchor()),
                self.bar.bottomAnchor().constraintEqualToAnchor_constant_(
                    self.window.contentView().bottomAnchor(), -BAR_GAP),
                self.bar_row.topAnchor().constraintEqualToAnchor_(self.bar.topAnchor()),
                self.bar_row.bottomAnchor().constraintEqualToAnchor_(self.bar.bottomAnchor()),
                self.bar_row.leadingAnchor().constraintEqualToAnchor_(self.bar.leadingAnchor()),
                self.bar_row.trailingAnchor().constraintEqualToAnchor_(self.bar.trailingAnchor()),
            ):
                constraint.setActive_(True)
            self.build_bar()

        self.refresh()
        # Jobs start in another process (the task's), so look for changes.
        self.timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            JOBS_EVERY, True, lambda timer: self.poll_jobs())

    # Building blocks

    def button(self, title: str, action: str, item_id: str | None, fill: tuple, text: tuple,
               width: float | None = BUTTON_WIDTH, tip: str | None = None,
               height: float = BUTTON_HEIGHT, size: float = 13):
        """A flat button with small corners: `fill` and `text` are RGB, 0-1.
        `width` None: as wide as its title needs."""
        button = FlatButton.buttonWithTitle_target_action_(title, self.delegate, action)
        button.setBordered_(False)
        button.set_fill(fill)
        button.setAttributedTitle_(AppKit.NSAttributedString.alloc().initWithString_attributes_(title, {
            AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_weight_(size, AppKit.NSFontWeightSemibold),
            AppKit.NSForegroundColorAttributeName: AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(*text, 1),
        }))
        if width is None:
            width = button.attributedTitle().size().width + 2 * height * 0.6
        button.widthAnchor().constraintEqualToConstant_(width).setActive_(True)
        button.heightAnchor().constraintEqualToConstant_(height).setActive_(True)
        if item_id is not None:
            button.setIdentifier_(item_id)
        button.setToolTip_(tip or BUTTON_TIPS.get(title))
        return button

    # The bar

    def bar_button(self, title: str, action: str, item_id: str | None, tip: str):
        """A button of the bar: all the same colour and height."""
        return self.button(title, action, item_id, BAR_FILL, BAR_TEXT, width=None, tip=tip,
                           height=BAR_BUTTON_HEIGHT, size=BAR_FONT)

    def build_bar(self) -> None:
        if self.bar is None:
            return
        for view in list(self.bar_row.arrangedSubviews()):
            self.bar_row.removeView_(view)
        if self.call is None:
            for audience in ("Users", "Team"):
                self.bar_row.addArrangedSubview_(self.bar_button(
                    CALL_TITLES[audience], "callClicked:", audience, CALL_TIPS[audience]))
        else:
            self.bar_row.addArrangedSubview_(self.bar_button(
                f"Take Claude out of the call · {self.call}", "callClicked:", "remove",
                "Claude stops listening and talking in the Convose call"))
        if self.voices:
            # Looks like the buttons: no bezel, the same fill, height and font.
            menu = FlatMenu.alloc().initWithFrame_pullsDown_(((0, 0), (120, BAR_BUTTON_HEIGHT)), False)
            menu.addItemsWithTitles_([VOICE_PREFIX + name for name in self.voices])
            if self.voice in self.voices:
                menu.selectItemWithTitle_(VOICE_PREFIX + self.voice)
            menu.setBordered_(False)
            menu.setFont_(AppKit.NSFont.systemFontOfSize_weight_(BAR_FONT, AppKit.NSFontWeightSemibold))
            menu.set_fill(BAR_FILL)
            menu.heightAnchor().constraintEqualToConstant_(BAR_BUTTON_HEIGHT).setActive_(True)
            menu.widthAnchor().constraintEqualToConstant_(
                menu.intrinsicContentSize().width + 2 * BAR_BUTTON_HEIGHT * 0.4).setActive_(True)
            menu.setTarget_(self.delegate)
            menu.setAction_("voiceChanged:")
            menu.setToolTip_("The voice Claude uses when it speaks in the call")
            self.bar_row.addArrangedSubview_(menu)
        self.bar_row.addArrangedSubview_(self.bar_button(
            MEETING_TITLES[self.meeting], "meetingClicked:", None,
            "Your private meeting notes, beside the tasks: both sides of the call written down, "
            "with ClaudeBot's notes and the tasks you ask it for" if not self.meeting else
            "Ends the meeting notes; you're asked whether to save them"))
        self.bar_row.addArrangedSubview_(self.bar_button(
            LOG_TITLES[not self.log_pane.isHidden()], "logClicked:", None,
            "Exactly what Claude hears in the call and is sent, as it happens, and what it answers"))

    def set_call(self, audience: str | None) -> None:
        self.call = audience
        if audience is not None and self.log_pane.isHidden():
            self.show_pane(self.log_pane, True)  # it stays when ClaudeBot leaves, to read back
        self.build_bar()

    def show_pane(self, pane, shown: bool) -> None:
        """A pane beside the tasks, a third of the width. A constraint: the
        split view lays its panes out by their constraints, and left to itself
        it gave the tasks only their narrowest and the notes the rest."""
        width = self.widths.get(pane)
        if width is None:
            width = self.widths[pane] = pane.widthAnchor().constraintEqualToAnchor_multiplier_(
                self.split.widthAnchor(), NOTES_SHARE)
            width.setPriority_(AppKit.NSLayoutPriorityDefaultHigh)
        pane.setHidden_(not shown)
        width.setActive_(shown)
        self.split.adjustSubviews()

    def toggle_log(self) -> None:
        self.show_pane(self.log_pane, self.log_pane.isHidden())
        self.build_bar()

    def set_meeting(self, running: bool) -> None:
        """Meeting notes started (shown beside the tasks) or ended (hidden)."""
        self.meeting = running
        self.build_bar()
        if running == self.notes_pane.isHidden():
            self.show_pane(self.notes_pane, running)
            if not running:
                self.window.setTitle_(TITLE)

    def section(self, title: str, count: int, folded: bool | None = None):
        """A heading; `folded` True or False makes it a button that shows or hides its rows."""
        text = f"{title}  {count}".upper()
        if folded is None:
            heading = label(text, size=12, weight=AppKit.NSFontWeightBold, color=white(0.4))
        else:
            heading = AppKit.NSButton.buttonWithTitle_target_action_("", self.delegate, "checkedClicked:")
            heading.setBordered_(False)
            heading.setAlignment_(AppKit.NSTextAlignmentLeft)
            heading.setAttributedTitle_(AppKit.NSAttributedString.alloc().initWithString_attributes_(
                ("▸  " if folded else "▾  ") + text, {
                    AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_weight_(12, AppKit.NSFontWeightBold),
                    AppKit.NSForegroundColorAttributeName: white(0.4)}))
        heading.setToolTip_(SECTION_TIPS.get(title))
        self.add(heading, top_gap=10)

    def add(self, view, top_gap=0.0):
        if top_gap and self.list.arrangedSubviews():
            self.list.setCustomSpacing_afterView_(ROW_GAP + top_gap, self.list.arrangedSubviews()[-1])
        self.list.addArrangedSubview_(view)
        pin_width(view, self.list)

    def row(self, item_id: str, mark: str, mark_color, title: str, line: str, time: str,
            buttons: list, details=None, dim=False, mark_tip=None, title_tip=None):
        """A card: one line, and under it the details if the row is open."""
        card = AppKit.NSStackView.alloc().init()
        card.setOrientation_(AppKit.NSUserInterfaceLayoutOrientationVertical)
        card.setAlignment_(AppKit.NSLayoutAttributeLeading)
        card.setSpacing_(10)
        card.setEdgeInsets_(AppKit.NSEdgeInsets(ROW_PAD - 4, ROW_PAD, ROW_PAD - 4, ROW_PAD))
        card.setWantsLayer_(True)
        card.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.13, 1))
        card.layer().setCornerRadius_(12)
        if details is not None:
            card.setIdentifier_(item_id)
            click = AppKit.NSClickGestureRecognizer.alloc().initWithTarget_action_(self.delegate, "rowClicked:")
            card.addGestureRecognizer_(click)

        header = AppKit.NSStackView.alloc().init()
        header.setOrientation_(AppKit.NSUserInterfaceLayoutOrientationHorizontal)
        header.setAlignment_(AppKit.NSLayoutAttributeCenterY)
        header.setSpacing_(10)
        header.heightAnchor().constraintEqualToConstant_(ROW_HEIGHT).setActive_(True)

        arrow = AppKit.NSButton.alloc().init()
        arrow.setBezelStyle_(AppKit.NSBezelStyleDisclosure)
        arrow.setButtonType_(AppKit.NSButtonTypePushOnPushOff)
        arrow.setTitle_("")
        arrow.setIdentifier_(item_id)
        arrow.setTarget_(self.delegate)
        arrow.setAction_("toggleClicked:")
        arrow.setState_(AppKit.NSControlStateValueOn if item_id in self.expanded else AppKit.NSControlStateValueOff)
        arrow.setHidden_(details is None)
        arrow.setToolTip_("Shows or hides the full summary and what was asked (or click the row)")
        header.addArrangedSubview_(arrow)

        badge = label(mark, size=15, weight=AppKit.NSFontWeightBold, color=mark_color)
        title_label = label(title, size=14, weight=AppKit.NSFontWeightSemibold, color=white(0.5 if dim else 1))
        title_label.setContentCompressionResistancePriority_forOrientation_(
            AppKit.NSLayoutPriorityDefaultHigh + 1, AppKit.NSLayoutConstraintOrientationHorizontal)
        line_label = label(line, size=14, color=white(0.4 if dim else 0.72))
        line_label.setContentHuggingPriority_forOrientation_(1, AppKit.NSLayoutConstraintOrientationHorizontal)
        line_label.setContentCompressionResistancePriority_forOrientation_(
            1, AppKit.NSLayoutConstraintOrientationHorizontal)
        time_label = label(time, size=13, color=white(0.4))
        time_label.setFont_(AppKit.NSFont.monospacedDigitSystemFontOfSize_weight_(13, AppKit.NSFontWeightRegular))
        badge.setToolTip_(mark_tip)
        title_label.setToolTip_(title_tip)
        time_label.setToolTip_("When it started")
        for view in (badge, title_label, line_label, time_label, *buttons):
            header.addArrangedSubview_(view)
        card.addArrangedSubview_(header)
        header.widthAnchor().constraintEqualToAnchor_constant_(card.widthAnchor(), -2 * ROW_PAD).setActive_(True)

        if details is not None and item_id in self.expanded:
            text = AppKit.NSTextField.wrappingLabelWithString_("")
            text.setAttributedStringValue_(details)
            text.setSelectable_(True)
            card.addArrangedSubview_(text)
            text.widthAnchor().constraintEqualToAnchor_constant_(card.widthAnchor(), -2 * ROW_PAD).setActive_(True)
            card.setCustomSpacing_afterView_(6, header)
            text.setContentHuggingPriority_forOrientation_(
                AppKit.NSLayoutPriorityDefaultHigh, AppKit.NSLayoutConstraintOrientationVertical)
            header.setContentHuggingPriority_forOrientation_(
                AppKit.NSLayoutPriorityDefaultHigh, AppKit.NSLayoutConstraintOrientationVertical)
            card.setEdgeInsets_(AppKit.NSEdgeInsets(ROW_PAD - 4, ROW_PAD, ROW_PAD, ROW_PAD))
        self.add(card)

    def details(self, task: dict):
        out = AppKit.NSMutableAttributedString.alloc().init()
        paragraph = AppKit.NSMutableParagraphStyle.alloc().init()
        paragraph.setParagraphSpacing_(8)
        paragraph.setLineSpacing_(2)

        def add(text, color, weight=AppKit.NSFontWeightRegular):
            out.appendAttributedString_(AppKit.NSAttributedString.alloc().initWithString_attributes_(text, {
                AppKit.NSFontAttributeName: AppKit.NSFont.systemFontOfSize_weight_(14, weight),
                AppKit.NSForegroundColorAttributeName: color,
                AppKit.NSParagraphStyleAttributeName: paragraph,
            }))
        if task.get("undo_summary"):
            add("Undo  ", white(0.92), AppKit.NSFontWeightSemibold)
            add(task["undo_summary"].strip() + "\n", white(0.92))
            if task.get("undo_choices"):
                add(task["undo_choices"].strip() + "\n", AppKit.NSColor.systemYellowColor().colorWithAlphaComponent_(0.85))
            add("The task  ", white(0.6), AppKit.NSFontWeightSemibold)
        if task.get("summary"):
            add(task["summary"].strip() + "\n", white(0.6 if task.get("undo_summary") else 0.92))
        if task.get("choices"):
            add("Chose  ", AppKit.NSColor.systemYellowColor(), AppKit.NSFontWeightSemibold)
            add(task["choices"].strip() + "\n", AppKit.NSColor.systemYellowColor().colorWithAlphaComponent_(0.85))
        asked = f"{task['by']} was asked  " if task.get("by") else "You said  "
        add(asked, white(0.45), AppKit.NSFontWeightSemibold)
        add(f"“{task.get('said', '')}”", white(0.45))
        return out

    # Showing it

    def show(self) -> None:
        self.refresh()
        self.window.makeKeyAndOrderFront_(None)
        AppKit.NSApplication.sharedApplication().activate()

    def poll_jobs(self) -> None:
        if [j["id"] for j in self.jobs()] != self.shown_jobs:
            self.refresh()

    def toggle(self, item_id: str) -> None:
        self.expanded ^= {item_id}
        self.refresh()

    def refresh(self) -> None:
        tasks = self.items()
        jobs = self.jobs()
        self.shown_jobs = [j["id"] for j in jobs]
        for view in list(self.list.arrangedSubviews()):
            self.list.removeView_(view)

        # Marks: soft, so they read on the dark cards without shouting.
        green = AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.45, 0.82, 0.58, 1)
        red = AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.95, 0.45, 0.45, 1)
        yellow = AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.95, 0.8, 0.35, 1)
        # Buttons (fill, text): white text on the dark fills, dark text on the light one.
        blue_button = ((0.18, 0.42, 0.92), (1, 1, 1))
        light_button = ((0.92, 0.92, 0.93), (0.1, 0.1, 0.12))
        red_button = ((0.8, 0.22, 0.22), (1, 1, 1))
        grey_button = ((0.3, 0.3, 0.32), (0.95, 0.95, 0.95))

        if jobs:
            self.section("Running", len(jobs))
            for job in jobs:
                self.row(job["id"], "▶", green, job["name"], f"{Path(job['cwd']).name}: {job['command']}",
                         when(job), [self.button("Stop", "stopClicked:", job["id"], *red_button)],
                         mark_tip="Still running")

        to_check = [t for t in tasks if not t.get("checked")]
        checked = [t for t in tasks if t.get("checked")]
        if to_check:
            self.section("To check", len(to_check))
        for task in to_check + checked:
            if task is (checked[0] if checked else None):
                self.section("Checked", len(checked), folded=not self.show_checked)
            if task.get("checked") and not self.show_checked:
                continue
            state = task.get("state")
            running = state in ("running", "undoing")
            mark, color = {"running": ("…", yellow), "undoing": ("…", yellow), "done": ("✓", green),
                           "undone": ("↩", white(0.6))}.get(state, ("✗", red))
            buttons = []
            if state == "running":
                buttons.append(self.button("Cancel", "cancelClicked:", task["id"], *red_button))
            if state in ("done", "failed") and task.get("session_id"):
                buttons.append(self.button("Undo", "undoClicked:", task["id"], *grey_button))
            if task.get("session_id") and not running:
                buttons.append(self.button("Open", "openClicked:", task["id"],
                                           *(grey_button if task.get("checked") else blue_button)))
            if not running and not task.get("checked"):
                buttons.append(self.button("Done", "doneClicked:", task["id"], *light_button))
            if state == "running":
                line = task.get("said", "")
            elif state == "undone":
                line = "Undone: " + first_line(task.get("undo_summary"))
            else:
                line = first_line(task.get("summary"))
            tips = []
            if task.get("by"):
                tips.append(f"{task['by']}: it was asked for in a meeting.")
            if task.get("folder") and not running:
                tips.append("The folder it worked in" + (
                    ", then the git branch (the line of saved history its changes went into)."
                    if task.get("branch") else "."))
            self.row(task["id"], mark, color, where(task), line, when(task), buttons,
                     details=None if running else self.details(task), dim=task.get("checked", False),
                     mark_tip=MARK_TIPS.get(state, "Didn't finish"), title_tip=" ".join(tips) or None)

        if not tasks and not jobs:
            empty = label("Nothing yet. Hold fn, talk, and press Control before you let go.", size=14, color=white(0.45), wraps=True)
            self.add(empty)


if __name__ == "__main__":
    # Demo: uv run tasks_window.py
    import signal
    from PyObjCTools import AppHelper

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    now = datetime.now().isoformat(timespec="seconds")
    demo = [
        {"id": "1", "said": "make the unread badge blue", "started": now, "state": "running", "checked": False},
        {"id": "2", "said": "in the transcriber make ctrl fn send to claude", "started": now, "state": "done",
         "folder": "/Users/josh/Desktop/transcriber", "branch": "main", "session_id": "x",
         "summary": "Ctrl+Fn now sends what you said to Claude.\nCommitted 6b1901c.",
         "choices": "Control counts any time fn is held.", "checked": False},
        {"id": "3", "said": "tidy the readme", "started": now, "state": "done", "folder": "/tmp",
         "summary": "Tidied the README.", "choices": "", "session_id": "y", "checked": True},
    ]
    jobs = [{"id": "j", "name": "convose-web-next dev server :3000", "cwd": "/Users/josh/Desktop/convose-web-next",
             "command": "npm run dev", "started": now}]

    def done(task_id):
        next(t for t in demo if t["id"] == task_id)["checked"] = True
        window.refresh()

    window = TasksWindow(lambda: demo, done, lambda task: print("open", task["id"]),
                         lambda: jobs, lambda job_id: jobs.clear(), lambda task_id: print("undo", task_id),
                         on_call=lambda audience: window.set_call(audience),
                         on_meeting=lambda: window.set_meeting(not window.meeting),
                         voices=["Puck", "Heart"], voice="Puck", on_voice=print)
    window.show()
    AppHelper.runEventLoop()
