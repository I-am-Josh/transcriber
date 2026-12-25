import AppKit

import call_events
import meeting_claude as mc
import main_window as mw
from meeting import Line
from test_meeting_claude import Clock, fake_claude
import voice_log
from voice_log import EMPTY, VoiceLog

app = AppKit.NSApplication.sharedApplication()


def make_log():
    pane = AppKit.NSView.alloc().initWithFrame_(((0, 0), (400, 600)))
    return VoiceLog(pane, bottom_space=100), pane


def test_it_shows_word_for_word_what_was_sent_to_claude(monkeypatch):
    log, _ = make_log()
    assert log.text.string() == EMPTY + "\n"
    monkeypatch.setattr(call_events, "listener", log.add)
    call_events.start()
    calls = []
    call = mc.CallClaude(say=lambda text: None, claude="claude",
                         run=fake_claude(['{"say": "Hi."}', "PASS"], calls), clock=Clock())
    call.hear_room("People in this call with you right now: Josh.", 990)
    call.ask([Line("Call", 991, 995, "Can you hear me?")], room=call.room)
    call.ask([Line("Call", 996, 997, "Never mind then.")])
    shown = log.text.string()
    for _, sent in calls:
        assert sent.strip() in shown
    assert "People in this call" in shown and EMPTY not in shown
    assert "Claude chose to say nothing" in shown


def test_what_was_skipped_said_and_played_shows_too():
    log, _ = make_log()
    for event in ({"kind": "heard", "text": "Okay.", "own": True}, {"kind": "heard", "text": "Hi.", "name": "Josh"},
                  {"kind": "said", "id": 1, "text": "Hello."}, {"kind": "made", "id": 1, "seconds": 1},
                  {"kind": "tab", "text": "[bot] filler: hmm"}, {"kind": "tab", "text": "[bot] mic is live"}):
        log.add({"at": 1000.0, **event})
    lines = [line.split("] ", 1)[1] for line in log.text.string().splitlines()]
    assert lines == ["Skipped, may be its own voice: Okay.", "Heard Josh: Hi.", "Claude: Hello.", "Filler sound: hmm"]


def test_the_windows_button_shows_and_hides_it_beside_the_notes():
    window = mw.MainWindow(on_call=print, on_meeting=print, voices=["Puck"], voice="Puck", on_voice=print)
    window.window.setFrame_display_(((-20000, -20000), (1500, 800)), False)
    VoiceLog(window.log_pane, bottom_space=mw.BAR_SPACE)

    def width(view):
        window.window.contentView().layoutSubtreeIfNeeded()
        return view.frame().size.width

    assert window.log_pane.isHidden()
    window.set_call("Team")  # opens by itself as ClaudeBot joins
    assert not window.log_pane.isHidden() and abs(width(window.log_pane) - 500) < 5
    window.set_meeting(True)
    assert abs(width(window.log_pane) - 500) < 5 and abs(width(window.notes_pane) - 1000) < 5
    assert window.bar.fittingSize().width < 1400  # all its buttons fit a laptop's screen
    window.toggle_log()
    assert window.log_pane.isHidden() and abs(width(window.notes_pane) - 1500) < 5
    window.window.close()


def test_what_claude_said_is_yellow_in_the_call_so_far_too():
    log, _ = make_log()
    log.add({"at": 1000.0, "kind": "look", "input": "[20:57] Call: Hi.\nClaude (you): Hello, Josh.\n[20:57] Call: Bye."})
    storage = log.text.textStorage()

    def color(text):
        at = storage.string().index(text)
        return storage.attribute_atIndex_effectiveRange_(AppKit.NSForegroundColorAttributeName, at, None)[0]

    assert color("Hello, Josh.") == AppKit.NSColor.systemYellowColor()
    assert color("Hi.") == color("Bye.") == AppKit.NSColor.whiteColor()


def test_with_elevenlabs_talking_a_pass_is_about_the_chat_not_the_voice(monkeypatch):
    log, _ = make_log()
    monkeypatch.setattr(call_events, "listener", log.add)
    call_events.start()
    call = mc.ChatClaude(say=lambda text: None, claude="claude", run=fake_claude(['{"topic": "Is ego good?"}', "PASS"], []), clock=Clock())
    call.ask([Line("Josh", 991, 995, "Let's talk about ego.")])
    assert "wrote nothing" not in log.text.string()  # it posted the topic
    call.ask([Line("Josh", 996, 998, "Claude, are you there?")])
    shown = log.text.string()
    assert "Claude wrote nothing in the chat (ElevenLabs does the talking)" in shown
    assert "chose to say nothing" not in shown


def test_a_call_starts_with_what_powers_the_voice_and_shows_what_elevenlabs_said():
    log, _ = make_log()
    title = "ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat"
    log.add({"at": 1000.0, "kind": "voice", "text": title})
    log.add({"at": 1001.0, "kind": "tab", "text": "[bot] line 0 playing: Hi Sam."})
    log.add({"at": 1002.0, "kind": "tab", "text": "[bot] line 3 playing: Hi."})  # shown when it was made
    lines = [line.split("] ", 1)[1] for line in log.text.string().splitlines()]
    assert lines == [title, "ElevenLabs: Hi Sam."]


def test_what_elevenlabs_heard_and_why_it_said_nothing_shows_here_and_in_the_report():
    texts = ["ElevenLabs heard: Claude, are you there?", "ElevenLabs skipped its turn",
             "what ElevenLabs said was dropped, someone talked again — never played (2.0s, sound from Sam 49% of it): Yes."]
    events = [{"at": 1000.0 + i, "kind": "tab", "text": f"[bot] {text}"} for i, text in enumerate(texts)]
    assert [voice_log.entry(e) for e in events] == [("dim", text[0].upper() + text[1:]) for text in texts]
    report = call_events.report(events)
    assert all(f"({text})" in report for text in texts)


def test_a_level_set_on_a_profile_or_not_shows():
    for text in ("English level set on their profile: Ann, 3 of 5", "English level not set: Ann (Forbidden (403))"):
        assert voice_log.entry({"at": 1000.0, "kind": "tab", "text": f"[bot] {text}"}) == ("dim", text)
