"""Claude tasks window: what Claude did after a Ctrl+Fn request, to check,
what tasks left running, and a box to type a new task.

Main thread only. One row per task, all the same height: where it worked,
the first line of what it did, the time, and solid buttons on the right. The
arrow on the left opens the details (all of the summary, what it chose, what
Josh said) under that row only. "Done" moves a row down into Checked; "Open"
resumes its conversation in Terminal; "Stop" ends something left running.
"""
from datetime import datetime
from pathlib import Path
from typing import Callable

import AppKit
import objc
import Quartz

PAD = 20  # around the list and the input bar
ROW_HEIGHT = 34  # of a row's one line, so every row is the same height collapsed
ROW_PAD = 12  # inside a row's card
ROW_GAP = 8  # between rows
BUTTON_WIDTH = 76
JOBS_EVERY = 2  # seconds between looks at the running jobs
PLACEHOLDER = "Tell Claude to do something…  (Enter to send)"


def when(item: dict) -> str:
    try:
        started = datetime.fromisoformat(item["started"])
    except (KeyError, ValueError):
        return ""
    today = datetime.now().date() == started.date()
    return started.strftime("%H:%M" if today else "%d %b, %H:%M")


def where(task: dict) -> str:
    if task.get("state") == "running":
        return "Working"
    if not task.get("folder"):
        return "Didn't finish" if task.get("state") != "done" else "Done"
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

    def sendClicked_(self, sender):
        self.owner.send()


class TasksWindow:
    def __init__(self, items: Callable[[], list[dict]], on_done: Callable[[str], None],
                 on_open: Callable[[dict], None], jobs: Callable[[], list[dict]] = list,
                 on_stop: Callable[[str], None] = lambda job_id: None,
                 on_new: Callable[[str], None] = lambda text: None):
        """`jobs` lists what tasks left running (see bg_jobs.py), `on_stop`
        ends one, and `on_new` starts a task from the text typed in the box."""
        self.items = items
        self.on_done = on_done
        self.on_open = on_open
        self.jobs = jobs
        self.on_stop = on_stop
        self.on_new = on_new
        self.expanded: set[str] = set()  # ids of the rows showing their details
        self.shown_jobs = None  # the job ids last shown, so the poll only redraws on a change
        self.delegate = TasksDelegate.alloc().init()
        self.delegate.owner = self

        style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable)
        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (940, 760)), style, AppKit.NSBackingStoreBuffered, False)
        self.window.setTitle_("Claude tasks")
        self.window.setReleasedWhenClosed_(False)
        self.window.setContentMinSize_((560, 320))
        self.window.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        screen = AppKit.NSScreen.mainScreen()
        if screen is not None:
            visible = screen.visibleFrame()
            width = min(visible.size.width * 0.95, max(1100, visible.size.width * 0.65))
            self.window.setContentSize_((width, visible.size.height * 0.85))
        self.window.center()
        # Remembers size and place from now on. A new name when the size above
        # changes, or the last one remembered wins.
        self.window.setFrameAutosaveName_("ClaudeTasksLarge")

        content = self.window.contentView()
        content.setWantsLayer_(True)
        content.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.07, 1))

        # The box at the bottom, for typing a task.
        self.input = AppKit.NSTextField.alloc().init()
        self.input.setPlaceholderString_(PLACEHOLDER)
        self.input.setFont_(AppKit.NSFont.systemFontOfSize_(15))
        self.input.setBezelStyle_(AppKit.NSTextFieldRoundedBezel)
        self.input.setTarget_(self.delegate)
        self.input.setAction_("sendClicked:")  # Enter
        send = self.button("Send", "sendClicked:", None, AppKit.NSColor.systemBlueColor())
        for view in (self.input, send):
            view.setTranslatesAutoresizingMaskIntoConstraints_(False)
            content.addSubview_(view)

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
            self.scroll.bottomAnchor().constraintEqualToAnchor_constant_(self.input.topAnchor(), -12),
            self.input.leadingAnchor().constraintEqualToAnchor_constant_(content.leadingAnchor(), PAD),
            self.input.bottomAnchor().constraintEqualToAnchor_constant_(content.bottomAnchor(), -PAD),
            self.input.heightAnchor().constraintEqualToConstant_(34),
            send.leadingAnchor().constraintEqualToAnchor_constant_(self.input.trailingAnchor(), 10),
            send.trailingAnchor().constraintEqualToAnchor_constant_(content.trailingAnchor(), -PAD),
            send.centerYAnchor().constraintEqualToAnchor_(self.input.centerYAnchor()),
            document.topAnchor().constraintEqualToAnchor_(clip.topAnchor()),
            document.leadingAnchor().constraintEqualToAnchor_(clip.leadingAnchor()),
            document.widthAnchor().constraintEqualToAnchor_(clip.widthAnchor()),
            self.list.topAnchor().constraintEqualToAnchor_constant_(document.topAnchor(), PAD),
            self.list.leadingAnchor().constraintEqualToAnchor_constant_(document.leadingAnchor(), PAD),
            self.list.trailingAnchor().constraintEqualToAnchor_constant_(document.trailingAnchor(), -PAD),
            self.list.bottomAnchor().constraintEqualToAnchor_constant_(document.bottomAnchor(), -PAD),
        ):
            constraint.setActive_(True)

        self.refresh()
        # Jobs start in another process (the task's), so look for changes.
        self.timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            JOBS_EVERY, True, lambda timer: self.poll_jobs())

    # Building blocks

    def button(self, title: str, action: str, item_id: str | None, color):
        button = AppKit.NSButton.buttonWithTitle_target_action_(title, self.delegate, action)
        button.setBezelStyle_(AppKit.NSBezelStyleRounded)
        button.setControlSize_(AppKit.NSControlSizeLarge)
        button.setBezelColor_(color)  # a solid, coloured button
        button.setFont_(AppKit.NSFont.systemFontOfSize_weight_(13, AppKit.NSFontWeightSemibold))
        button.widthAnchor().constraintGreaterThanOrEqualToConstant_(BUTTON_WIDTH).setActive_(True)
        if item_id is not None:
            button.setIdentifier_(item_id)
        return button

    def section(self, title: str):
        heading = label(title.upper(), size=12, weight=AppKit.NSFontWeightBold, color=white(0.4))
        self.add(heading, top_gap=10)

    def add(self, view, top_gap=0.0):
        if top_gap and self.list.arrangedSubviews():
            self.list.setCustomSpacing_afterView_(ROW_GAP + top_gap, self.list.arrangedSubviews()[-1])
        self.list.addArrangedSubview_(view)
        pin_width(view, self.list)

    def row(self, item_id: str, mark: str, mark_color, title: str, line: str, time: str,
            buttons: list, details=None, dim=False):
        """A card: one line, and under it the details if the row is open."""
        card = AppKit.NSStackView.alloc().init()
        card.setOrientation_(AppKit.NSUserInterfaceLayoutOrientationVertical)
        card.setAlignment_(AppKit.NSLayoutAttributeLeading)
        card.setSpacing_(10)
        card.setEdgeInsets_(AppKit.NSEdgeInsets(ROW_PAD - 4, ROW_PAD, ROW_PAD - 4, ROW_PAD))
        card.setWantsLayer_(True)
        card.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.13, 1))
        card.layer().setCornerRadius_(12)
        if dim:
            card.setAlphaValue_(0.55)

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
        header.addArrangedSubview_(arrow)

        badge = label(mark, size=15, weight=AppKit.NSFontWeightBold, color=mark_color)
        title_label = label(title, size=14, weight=AppKit.NSFontWeightSemibold)
        title_label.setContentCompressionResistancePriority_forOrientation_(
            AppKit.NSLayoutPriorityDefaultHigh + 1, AppKit.NSLayoutConstraintOrientationHorizontal)
        line_label = label(line, size=14, color=white(0.72))
        line_label.setContentHuggingPriority_forOrientation_(1, AppKit.NSLayoutConstraintOrientationHorizontal)
        line_label.setContentCompressionResistancePriority_forOrientation_(
            1, AppKit.NSLayoutConstraintOrientationHorizontal)
        time_label = label(time, size=13, color=white(0.4))
        time_label.setFont_(AppKit.NSFont.monospacedDigitSystemFontOfSize_weight_(13, AppKit.NSFontWeightRegular))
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
        if task.get("summary"):
            add(task["summary"].strip() + "\n", white(0.92))
        if task.get("choices"):
            add("Chose  ", AppKit.NSColor.systemYellowColor(), AppKit.NSFontWeightSemibold)
            add(task["choices"].strip() + "\n", AppKit.NSColor.systemYellowColor().colorWithAlphaComponent_(0.85))
        add("You said  ", white(0.45), AppKit.NSFontWeightSemibold)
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

    def send(self) -> None:
        text = self.input.stringValue().strip()
        if text:
            self.input.setStringValue_("")
            self.on_new(text)

    def refresh(self) -> None:
        tasks = self.items()
        jobs = self.jobs()
        self.shown_jobs = [j["id"] for j in jobs]
        for view in list(self.list.arrangedSubviews()):
            self.list.removeView_(view)

        green, red = AppKit.NSColor.systemGreenColor(), AppKit.NSColor.systemRedColor()
        blue, yellow = AppKit.NSColor.systemBlueColor(), AppKit.NSColor.systemYellowColor()
        grey = AppKit.NSColor.colorWithWhite_alpha_(0.32, 1)

        if jobs:
            self.section(f"Running  {len(jobs)}")
            for job in jobs:
                self.row(job["id"], "▶", green, job["name"], f"{Path(job['cwd']).name}: {job['command']}",
                         when(job), [self.button("Stop", "stopClicked:", job["id"], red)])

        to_check = [t for t in tasks if not t.get("checked")]
        checked = [t for t in tasks if t.get("checked")]
        if to_check:
            self.section(f"To check  {len(to_check)}")
        for task in to_check + checked:
            if task is (checked[0] if checked else None):
                self.section(f"Checked  {len(checked)}")
            running = task.get("state") == "running"
            mark, color = ("…", yellow) if running else ("✓", green) if task.get("state") == "done" else ("✗", red)
            buttons = []
            if task.get("session_id"):
                buttons.append(self.button("Open", "openClicked:", task["id"], grey if task.get("checked") else blue))
            if not running and not task.get("checked"):
                buttons.append(self.button("Done", "doneClicked:", task["id"], green))
            line = task.get("said", "") if running else first_line(task.get("summary"))
            self.row(task["id"], mark, color, where(task), line, when(task), buttons,
                     details=None if running else self.details(task), dim=task.get("checked", False))

        if not tasks and not jobs:
            empty = label("Nothing yet. Hold fn, talk, and press Control before you let go, "
                          "or type a task below.", size=14, color=white(0.45), wraps=True)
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
                         lambda: jobs, lambda job_id: jobs.clear(), lambda text: print("new", text))
    window.show()
    AppHelper.runEventLoop()
