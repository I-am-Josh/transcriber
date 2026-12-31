"""Transcriber's window: the notes' page, closing it, and the bar's buttons
answering the pointer: hover, press, and back."""
from datetime import datetime

import AppKit
import Quartz

import main_window as mw
from flat import FlatButton, FlatMenu
from meeting import Line
from meeting_voice import CHOICES, powered_by
from meeting_window import MeetingWindow

app = AppKit.NSApplication.sharedApplication()
app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)


def rgb(button):
    colour = button.layer().backgroundColor()
    parts = Quartz.CGColorGetComponents(colour)
    return tuple(round(parts[i], 3) for i in range(3))


def offscreen():
    """A window never shown, far from any pointer, and the clicks on its bar."""
    done = []
    window = mw.MainWindow(on_call=done.append, on_meeting=lambda: done.append("meeting"),
                           voices=["Puck", "Heart"], voice="Puck", on_voice=done.append)
    window.window.setFrame_display_(((-20000, -20000), (1500, 760)), False)
    window.window.contentView().layoutSubtreeIfNeeded()
    return window, done


def find(view, title):
    if isinstance(view, FlatButton) and view.title() == title:
        return view
    return next((found for sub in view.subviews() if (found := find(sub, title))), None)


def mouse(window, kind, point):
    return AppKit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
        kind, point, 0, 0, window.window.windowNumber(), None, 0, 1, 1)


def click(window, button, *then):
    """Press the button, then the `then` events (kind, inside), in its own
    tracking loop. Returns the fills it showed on the way."""
    seen, press = [], button.press

    def record(down):
        press(down)
        seen.append(rgb(button))

    button.press = record
    inside = button.convertPoint_toView_((10, 10), None)
    for kind, is_inside in then:
        app.postEvent_atStart_(mouse(window, kind, inside if is_inside else (900, 700)), False)
    button.mouseDown_(mouse(window, AppKit.NSEventTypeLeftMouseDown, inside))
    return seen


USERS = mw.CALL_TITLES["Users"]


def test_hover_and_exit():
    window, _ = offscreen()
    button = find(window.window.contentView(), USERS)
    normal = rgb(button)
    button.mouseEntered_(None)
    assert rgb(button) > normal
    button.mouseExited_(None)
    assert rgb(button) == normal


def test_press_darkens_then_restores_and_fires():
    window, done = offscreen()
    button = find(window.window.contentView(), USERS)
    normal = rgb(button)
    seen = click(window, button, (AppKit.NSEventTypeLeftMouseUp, True))
    assert seen[0] < normal and seen[-1] == normal == rgb(button)
    assert done == ["Users"]


def test_dragged_off_is_not_left_pressed():
    window, done = offscreen()
    button = find(window.window.contentView(), USERS)
    normal = rgb(button)
    seen = click(window, button, (AppKit.NSEventTypeLeftMouseDragged, False),
                 (AppKit.NSEventTypeLeftMouseUp, False))
    assert seen[0] < normal and seen[-1] == normal == rgb(button)
    assert done == []


def test_new_button_under_the_pointer_shows_hover():
    window, _ = offscreen()
    button = find(window.window.contentView(), USERS)
    normal = rgb(button)
    button.under_pointer = lambda: True
    button.updateTrackingAreas()
    assert rgb(button) != normal


def test_button_removed_by_its_own_click():
    window, _ = offscreen()
    window.on_call = window.set_call  # redraws the bar
    button = find(window.window.contentView(), USERS)
    click(window, button, (AppKit.NSEventTypeLeftMouseUp, True))
    assert window.call == "Users" and not button.pressed and not button.hovered


def voice_menu(window):
    return next(v for v in window.bar_rows.arrangedSubviews() if isinstance(v, FlatMenu))


def test_menu_keeps_the_fill_and_hovers():
    window, _ = offscreen()
    menu = voice_menu(window)
    normal = rgb(menu)
    menu.mouseEntered_(None)
    assert rgb(menu) > normal
    menu.press(True)
    assert rgb(menu) < normal
    menu.press(False)
    assert rgb(menu) == normal


def test_the_voice_picked_stays_shown():
    window, done = offscreen()
    voice_menu(window).selectItemWithTitle_(powered_by("Heart"))
    window.delegate.voiceChanged_(voice_menu(window))
    window.toggle_log()  # redraws the bar
    assert done == ["Heart"] and voice_menu(window).titleOfSelectedItem() == powered_by("Heart")


def on_show(view):
    """What there is to read in a view, hidden parts left out."""
    if view.isHidden():
        return []
    own = [view.title()] if isinstance(view, AppKit.NSButton) else [view.string()] if isinstance(
        view, AppKit.NSTextView) else [view.stringValue()] if isinstance(view, AppKit.NSTextField) else []
    return own + [text for sub in view.subviews() for text in on_show(sub)]


def test_the_page_is_a_hint_until_the_notes_start_and_again_after():
    window, _ = offscreen()
    page = window.notes_pane.superview()
    assert on_show(page) == [mw.HINT] and window.window.title() == "Transcriber"
    notes = MeetingWindow(window.notes_pane, on_claude=lambda: None, bottom_space=mw.BAR_SPACE)
    assert on_show(page) == [mw.HINT]  # none of the notes' controls yet
    notes.front = lambda: None  # not on Josh's screen
    notes.open(datetime.now())
    window.set_meeting(True)
    notes.insert(0, Line("Me", 0, 1, "Hello."))
    notes.set_claude("listening")
    shown = on_show(page)
    assert mw.HINT not in shown and "Dismiss ClaudeBot" in shown and any("Hello." in text for text in shown)
    assert "Meeting notes" in window.window.title()
    assert find(window.bar, "End meeting notes")
    notes.close()
    window.set_meeting(False)
    assert on_show(page) == [mw.HINT] and window.window.title() == "Transcriber"
    assert find(window.bar, "Start meeting notes")


def press_cmd_w(window):
    window.window.performKeyEquivalent_(
        AppKit.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
            AppKit.NSEventTypeKeyDown, (0, 0), AppKit.NSEventModifierFlagCommand, 0,
            window.window.windowNumber(), None, "w", "w", False, 13))


def test_closing_ends_running_notes_and_only_hides_an_idle_window():
    window, done = offscreen()
    closed = []
    window.window.close = lambda: closed.append(True)
    ways = (lambda: press_cmd_w(window), lambda: window.window.performClose_(None))
    for close in ways:
        close()
    assert len(closed) == 2 and done == []
    window.set_meeting(True)
    for close in ways:
        close()
    assert len(closed) == 2 and done == ["meeting", "meeting"]  # which asks whether to save them


def test_the_voice_menu_says_what_powers_each_voice():
    done = []
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=list(CHOICES), voice="Heart", on_voice=done.append)
    titles = ["ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat",
              "Puck voice · Claude decides what to say and does the chat (spoken by Kokoro on this Mac)",
              "Heart voice · Claude decides what to say and does the chat (spoken by Kokoro on this Mac)"]
    menu = voice_menu(window)
    assert list(menu.itemTitles()) == titles and menu.titleOfSelectedItem() == titles[2]
    for title in titles:
        menu.selectItemWithTitle_(title)
        window.delegate.voiceChanged_(menu)
    assert done == ["ElevenLabs", "Puck", "Heart"]
    window.set_call("Users")  # the bar is rebuilt: still the one chosen
    assert voice_menu(window).titleOfSelectedItem() == titles[2]


def test_the_bar_fits_the_smallest_window():
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=list(CHOICES), voice="ElevenLabs", on_voice=print)
    smallest = window.window.contentMinSize().width
    for call in (None, "Users", "Team"):
        window.set_call(call)
        for meeting in (False, True):
            window.set_meeting(meeting)
            size = window.bar.fittingSize()
            assert size.width <= smallest and size.height + mw.BAR_GAP < mw.BAR_SPACE


def test_the_buttons_say_what_they_do():
    window, _ = offscreen()
    content = window.window.contentView()
    assert find(content, "Start voice bot · Users") and find(content, "Start voice bot · Team")
    window.set_call("Users")
    assert find(content, "Stop voice bot · Users")


def test_auto_groups_can_be_turned_off_and_the_users_tip_says_what_it_does_then():
    done = []
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=["Puck"], voice="Puck", on_voice=print,
                           auto_groups=True, on_auto_groups=done.append)
    content = window.window.contentView()
    assert window.groups_box.title() == "Auto create and join groups" and window.groups_box.state()
    assert "new English group" in find(content, USERS).toolTip()
    window.groups_box.performClick_(None)
    assert done == [False] and not window.groups_box.state()
    tip = find(content, USERS).toolTip()
    assert "new English group" not in tip and "doesn't join a call by itself" in tip and "calls it" in tip
    assert "someone calls it" in window.groups_box.toolTip()
    window.groups_box.performClick_(None)
    assert done == [False, True]
    assert not mw.MainWindow(on_call=print, on_meeting=print, voices=["Puck"], voice="Puck", on_voice=print,
                             auto_groups=False).groups_box.state()


def test_its_face_on_camera_is_off_until_its_turned_on():
    done = []
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=["Puck"], voice="Puck", on_voice=print, on_face=done.append)
    assert window.face_box.title() == "Show expressions on camera" and not window.face_box.state()
    window.face_box.performClick_(None)
    window.face_box.performClick_(None)
    assert done == [True, False]
