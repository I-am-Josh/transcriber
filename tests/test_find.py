"""Cmd+F in the meeting notes and the voice bot log."""
import AppKit
import pytest

import main_window as mw
from dictate import build_main_menu
from test_jump import log_page, notes_page

app = AppKit.NSApplication.sharedApplication()


def item(key):
    edit = build_main_menu(None).itemWithTitle_("Edit").submenu()
    return next(i for i in edit.itemArray() if i.keyEquivalent() == key)


def offscreen():
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=["Puck"], voice="Puck", on_voice=print)
    window.window.setFrame_display_(((-20000, -20000), (1500, 800)), False)
    return window


@pytest.fixture(params=[notes_page, log_page])
def page(request):
    window = offscreen()
    shown, add = request.param(window)
    window.window.contentView().layoutSubtreeIfNeeded()
    yield window, shown, add
    if request.param is notes_page:
        shown.close()
    window.window.close()


@pytest.fixture
def search_for():
    """Sets the word Find looks for, which every Mac app shares: put back after."""
    board = AppKit.NSPasteboard.pasteboardWithName_(AppKit.NSPasteboardNameFind)
    before = board.stringForType_(AppKit.NSPasteboardTypeString)

    def put(word):
        board.clearContents()
        board.setString_forType_(word, AppKit.NSPasteboardTypeString)

    yield put
    put(before or "")


def selected(shown):
    return shown.text.string()[slice(*(lambda r: (r.location, r.location + r.length))(shown.text.selectedRange()))]


def test_it_opens_the_find_bar_without_clicking_the_text_first(page):
    window, shown, add = page
    add()
    window.window.makeFirstResponder_(None)
    assert window.window.validateMenuItem_(item("f"))
    window.window.performTextFinderAction_(item("f"))
    assert shown.scroll.isFindBarVisible()


def test_new_lines_are_still_followed_with_the_find_bar_open(page):
    window, shown, add = page
    for _ in range(100):
        add()
    window.window.performTextFinderAction_(item("f"))
    window.window.contentView().layoutSubtreeIfNeeded()
    assert shown.at_bottom()
    add()
    assert shown.at_bottom()


def test_find_next_reaches_lines_added_since(page, search_for):
    window, shown, add = page
    add()
    search_for("Line 1." if hasattr(shown, "lengths") else "Hello")
    window.window.performTextFinderAction_(item("f"))
    window.window.performTextFinderAction_(item("g"))
    add()
    window.window.performTextFinderAction_(item("g"))
    window.window.performTextFinderAction_(item("g"))
    assert selected(shown) in ("Line 1.", "Hello")


def test_nothing_to_search_on_the_empty_page():
    window = offscreen()
    assert not window.window.validateMenuItem_(item("f"))
    window.window.close()
