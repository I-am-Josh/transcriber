"""The button that goes to the newest line, on the meeting notes and the voice bot log."""
from datetime import datetime

import AppKit
import pytest

import jump
import main_window as mw
from meeting import Line
from meeting_window import MeetingWindow
from voice_log import VoiceLog


def notes_page(window):
    notes = MeetingWindow(window.notes_pane, on_claude=lambda: None, bottom_space=mw.BAR_SPACE)
    notes.front = lambda: None  # not on Josh's screen
    notes.open(datetime.now())
    window.set_meeting(True)
    count = iter(range(10_000))

    def add():
        n = next(count)
        notes.insert(n, Line("Me", n, n + 1, f"Line {n}."))

    return notes, add


def log_page(window):
    log = VoiceLog(window.log_pane, bottom_space=mw.BAR_SPACE)
    window.show_log(True)
    return log, lambda: log.add({"at": 1000.0, "kind": "heard", "name": "Ann", "text": "Hello."})


@pytest.fixture(params=[notes_page, log_page])
def page(request):
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=["Puck"], voice="Puck", on_voice=print)
    window.window.setFrame_display_(((-20000, -20000), (1500, 800)), False)
    shown, add = request.param(window)
    window.window.contentView().layoutSubtreeIfNeeded()
    yield window, shown, add
    if isinstance(shown, MeetingWindow):
        shown.close()
    window.window.close()


def scroll_up(shown):
    clip = shown.scroll.contentView()
    clip.scrollToPoint_((0, 0))
    shown.scroll.reflectScrolledClipView_(clip)


def test_it_shows_only_while_scrolled_up_and_goes_to_the_newest_line(page):
    window, shown, add = page
    button = shown.jump.button
    assert button.title() == jump.TITLE and button.isHidden()  # nothing to scroll yet
    for _ in range(100):
        add()
    assert shown.at_bottom() and button.isHidden()
    scroll_up(shown)
    assert not button.isHidden()
    add()  # still where you were reading
    assert not shown.at_bottom() and not button.isHidden()
    button.performClick_(None)
    assert shown.at_bottom() and button.isHidden()
    add()  # and new lines are followed again
    assert shown.at_bottom() and button.isHidden()


def test_it_sits_inside_the_text_above_the_bar(page):
    window, shown, add = page
    for _ in range(100):
        add()
    scroll_up(shown)
    for size in ((1500, 800), (900, 500)):
        window.window.setFrame_display_(((-20000, -20000), size), False)
        window.window.contentView().layoutSubtreeIfNeeded()
        button = shown.jump.button
        content = window.window.contentView()
        frame = button.convertRect_toView_(button.bounds(), content)
        text = shown.scroll.convertRect_toView_(shown.scroll.bounds(), content)
        assert AppKit.NSContainsRect(text, frame)
        assert not AppKit.NSIntersectsRect(frame, window.bar.frame())


def test_a_new_meeting_starts_without_it():
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=["Puck"], voice="Puck", on_voice=print)
    window.window.setFrame_display_(((-20000, -20000), (1500, 800)), False)
    notes, add = notes_page(window)
    for _ in range(100):
        add()
    scroll_up(notes)
    assert not notes.jump.button.isHidden()
    notes.open(datetime.now())
    notes.at_bottom()
    assert notes.jump.button.isHidden()
    notes.close()
    window.window.close()
