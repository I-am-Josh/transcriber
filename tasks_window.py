"""Claude tasks window: what Claude did after a Ctrl+Fn request, to check.

Main thread only. Shown as text, newest first, so it can be selected and
copied like the meeting notes. "Done" moves a card down into Checked; "Open"
resumes its conversation in Terminal.
"""
from datetime import datetime
from pathlib import Path
from typing import Callable

import AppKit
import Quartz

PAD = 18
GAP = 14  # pt between cards
LINK = "task://"
JOBS_EVERY = 2  # seconds between looks at the running jobs


def when(task: dict) -> str:
    try:
        started = datetime.fromisoformat(task["started"])
    except (KeyError, ValueError):
        return ""
    today = datetime.now().date() == started.date()
    return started.strftime("%H:%M" if today else "%d %b %H:%M")


def heading(task: dict) -> str:
    state = task.get("state")
    if state == "running":
        return "… Working"
    mark = "✓" if state == "done" else "✗"
    where = Path(task["folder"]).name if task.get("folder") else "Didn't finish" if state != "done" else "Done"
    if task.get("branch"):
        where += f" · {task['branch']}"
    return f"{mark} {where}"


class TasksDelegate(AppKit.NSObject):
    def textView_clickedOnLink_atIndex_(self, view, link, index):
        url = link if isinstance(link, str) else link.absoluteString()
        if not url.startswith(LINK):
            return False
        action, _, task_id = url[len(LINK):].partition("/")
        self.owner.clicked(action, task_id)
        return True


class TasksWindow:
    def __init__(self, items: Callable[[], list[dict]], on_done: Callable[[str], None],
                 on_open: Callable[[dict], None], jobs: Callable[[], list[dict]] = list,
                 on_stop: Callable[[str], None] = lambda job_id: None):
        """`jobs` lists what tasks left running (see bg_jobs.py); `on_stop` ends one."""
        self.items = items
        self.jobs = jobs
        self.on_stop = on_stop
        self.shown_jobs = None  # the job ids last shown, so the poll only redraws on a change
        self.on_done = on_done
        self.on_open = on_open
        style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                 | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable)
        self.window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (560, 640)), style, AppKit.NSBackingStoreBuffered, False)
        self.window.setTitle_("Claude tasks")
        self.window.setReleasedWhenClosed_(False)
        self.window.setContentMinSize_((320, 200))
        self.window.setAppearance_(AppKit.NSAppearance.appearanceNamed_(AppKit.NSAppearanceNameDarkAqua))
        self.window.center()
        self.window.setFrameAutosaveName_("ClaudeTasks")

        view = self.window.contentView()
        view.setWantsLayer_(True)
        view.layer().setBackgroundColor_(Quartz.CGColorCreateGenericGray(0.08, 0.97))
        scroll = AppKit.NSScrollView.alloc().initWithFrame_(view.bounds())
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        self.text = AppKit.NSTextView.alloc().initWithFrame_(((0, 0), scroll.contentSize()))
        self.text.setEditable_(False)
        self.text.setSelectable_(True)
        self.text.setDrawsBackground_(False)
        self.text.setTextContainerInset_((PAD, PAD))
        self.text.setAutoresizingMask_(AppKit.NSViewWidthSizable)
        self.text.setLinkTextAttributes_({
            AppKit.NSForegroundColorAttributeName: AppKit.NSColor.systemBlueColor(),
            AppKit.NSCursorAttributeName: AppKit.NSCursor.pointingHandCursor(),
        })
        self.delegate = TasksDelegate.alloc().init()
        self.delegate.owner = self
        self.text.setDelegate_(self.delegate)
        scroll.setDocumentView_(self.text)
        view.addSubview_(scroll)

        font = AppKit.NSFont.monospacedDigitSystemFontOfSize_weight_(14, AppKit.NSFontWeightRegular)
        white = AppKit.NSColor.whiteColor()
        self.styles = {
            "section": {AppKit.NSFontAttributeName: AppKit.NSFont.boldSystemFontOfSize_(12),
                        AppKit.NSForegroundColorAttributeName: white.colorWithAlphaComponent_(0.45)},
            "head": {AppKit.NSFontAttributeName: AppKit.NSFont.monospacedDigitSystemFontOfSize_weight_(
                         14, AppKit.NSFontWeightSemibold),
                     AppKit.NSForegroundColorAttributeName: white},
            "body": {AppKit.NSFontAttributeName: font, AppKit.NSForegroundColorAttributeName: white},
            "chose": {AppKit.NSFontAttributeName: font,
                      AppKit.NSForegroundColorAttributeName: AppKit.NSColor.systemYellowColor()},
            "dim": {AppKit.NSFontAttributeName: font,
                    AppKit.NSForegroundColorAttributeName: white.colorWithAlphaComponent_(0.45)},
        }
        self.gap = AppKit.NSMutableParagraphStyle.alloc().init()
        self.gap.setParagraphSpacing_(GAP)
        self.refresh()
        # Jobs start in another process (the task's), so look for changes.
        self.timer = AppKit.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
            JOBS_EVERY, True, lambda timer: self.poll_jobs())

    def poll_jobs(self) -> None:
        if [j["id"] for j in self.jobs()] != self.shown_jobs:
            self.refresh()

    def show(self) -> None:
        self.refresh()
        self.window.makeKeyAndOrderFront_(None)
        AppKit.NSApplication.sharedApplication().activate()

    def refresh(self) -> None:
        tasks = self.items()
        jobs = self.jobs()
        self.shown_jobs = [j["id"] for j in jobs]
        out = AppKit.NSMutableAttributedString.alloc().init()
        if jobs:
            self._add(out, f"RUNNING ({len(jobs)})\n", "section", gap=True)
            for job in jobs:
                self._add(out, f"▶ {job['name']}    {when(job)}\n", "head")
                self._add(out, f"{Path(job['cwd']).name}: {job['command']}\n", "dim")
                self._add(out, "Stop", "body", link=f"{LINK}stop/{job['id']}")
                self._add(out, "\n", "body", gap=True)
        to_check = [t for t in tasks if not t.get("checked")]
        checked = [t for t in tasks if t.get("checked")]
        if not tasks and not jobs:
            self._add(out, "Nothing yet. Hold fn, talk, and press Control before you let go "
                           "to hand the job to Claude.\n", "dim")
        if to_check:
            self._add(out, f"TO CHECK ({len(to_check)})\n", "section", gap=True)
            for task in to_check:
                self._card(out, task, dim=False)
        if checked:
            self._add(out, f"CHECKED ({len(checked)})\n", "section", gap=True)
            for task in checked:
                self._card(out, task, dim=True)
        self.text.textStorage().setAttributedString_(out)

    def _card(self, out, task: dict, dim: bool) -> None:
        body = "dim" if dim else "body"
        self._add(out, f"{heading(task)}    {when(task)}\n", "dim" if dim else "head")
        if task.get("summary"):
            self._add(out, task["summary"] + "\n", body)
        if task.get("choices"):
            self._add(out, "Chose: " + task["choices"] + "\n", "dim" if dim else "chose")
        self._add(out, f"You said: “{task.get('said', '')}”\n", "dim")
        links = []
        if not dim and task.get("state") != "running":
            links.append(("Done", "done"))
        if task.get("session_id"):
            links.append(("Open", "open"))
        for i, (title, action) in enumerate(links):
            if i:
                self._add(out, "    ", "dim")
            self._add(out, title, "body", link=f"{LINK}{action}/{task['id']}")
        self._add(out, "\n", "body", gap=True)

    def _add(self, out, text: str, style: str, link: str | None = None, gap: bool = False) -> None:
        attributes = dict(self.styles[style])
        if link:
            attributes[AppKit.NSLinkAttributeName] = link
        if gap:
            attributes[AppKit.NSParagraphStyleAttributeName] = self.gap
        out.appendAttributedString_(AppKit.NSAttributedString.alloc().initWithString_attributes_(text, attributes))

    def clicked(self, action: str, task_id: str) -> None:
        if action == "stop":
            self.on_stop(task_id)
            self.refresh()
            return
        task = next((t for t in self.items() if t["id"] == task_id), None)
        if task is None:
            return
        if action == "done":
            self.on_done(task_id)
        elif action == "open":
            self.on_open(task)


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
         "choices": "Control counts only at the moment fn is released.", "checked": False},
        {"id": "3", "said": "tidy the readme", "started": now, "state": "done", "folder": "/tmp",
         "summary": "Tidied the README.", "choices": "", "session_id": "y", "checked": True},
    ]

    def done(task_id):
        next(t for t in demo if t["id"] == task_id)["checked"] = True
        window.refresh()

    window = TasksWindow(lambda: demo, done, lambda task: print("open", task["id"]))
    window.show()
    AppHelper.runEventLoop()
