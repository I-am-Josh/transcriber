"""The dashboard's buttons answer the pointer: hover, press, and back."""
import AppKit
import Quartz

import tasks_window as tw

app = AppKit.NSApplication.sharedApplication()
app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)


def rgb(button):
    colour = button.layer().backgroundColor()
    parts = Quartz.CGColorGetComponents(colour)
    return tuple(round(parts[i], 3) for i in range(3))


def offscreen():
    """A dashboard never shown, far from any pointer."""
    done = []
    task = {"id": "1", "said": "x", "started": "2026-01-01T10:00:00", "state": "done", "checked": False}
    window = tw.TasksWindow(lambda: [task], done.append, lambda task: None,
                            on_call=lambda audience: None, voices=["Puck"])
    window.timer.invalidate()
    window.window.setFrame_display_(((-20000, -20000), (940, 760)), False)
    window.window.contentView().layoutSubtreeIfNeeded()
    return window, done


def find(view, title):
    if isinstance(view, tw.FlatButton) and view.title() == title:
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


def test_hover_and_exit():
    window, _ = offscreen()
    for title, lighter in (("Done", False), (tw.CALL_TITLES["Users"], True)):
        button = find(window.window.contentView(), title)
        normal = rgb(button)
        button.mouseEntered_(None)
        assert (rgb(button) > normal) == lighter and rgb(button) != normal
        button.mouseExited_(None)
        assert rgb(button) == normal


def test_press_darkens_then_restores_and_fires():
    window, done = offscreen()
    button = find(window.window.contentView(), "Done")
    normal = rgb(button)
    seen = click(window, button, (AppKit.NSEventTypeLeftMouseUp, True))
    assert seen[0] < normal and seen[-1] == normal == rgb(button)
    assert done == ["1"]


def test_dragged_off_is_not_left_pressed():
    window, done = offscreen()
    button = find(window.window.contentView(), "Done")
    normal = rgb(button)
    seen = click(window, button, (AppKit.NSEventTypeLeftMouseDragged, False),
                 (AppKit.NSEventTypeLeftMouseUp, False))
    assert seen[0] < normal and seen[-1] == normal == rgb(button)
    assert done == []


def test_new_button_under_the_pointer_shows_hover():
    window, _ = offscreen()
    button = find(window.window.contentView(), "Done")
    normal = rgb(button)
    button.under_pointer = lambda: True
    button.updateTrackingAreas()
    assert rgb(button) != normal


def test_button_removed_by_its_own_click():
    window, done = offscreen()
    window.on_done = lambda task_id: (done.append(task_id), window.refresh())
    button = find(window.window.contentView(), "Done")
    click(window, button, (AppKit.NSEventTypeLeftMouseUp, True))
    assert done == ["1"] and not button.pressed and not button.hovered


def test_menu_keeps_the_fill_and_hovers():
    window, _ = offscreen()
    menu = next(v for v in window.bar_row.arrangedSubviews() if isinstance(v, tw.FlatMenu))
    normal = rgb(menu)
    menu.mouseEntered_(None)
    assert rgb(menu) > normal
    menu.press(True)
    assert rgb(menu) < normal
    menu.press(False)
    assert rgb(menu) == normal
