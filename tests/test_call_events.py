import call_events as ce
from call_bot import CallBot
from meeting import CALL
from speech import Utterance
from test_call_bot import FakeClaude, FakeVoice


def the_1752_call():
    """Josh's call of 2026-12-22, seconds after 17:52:00, from the logs."""
    out = [{"kind": "start", "at": 27.0, "version": "abc"}]

    def heard(start, end, at, text, own=False):
        out.append({"kind": "heard", "start": start, "end": end, "at": at, "text": text, "own": own, "name": "Josh"})

    def reply(n, look, lines, said, made, seconds, play, text):
        out.extend([{"kind": "look", "at": look, "lines": lines}, {"kind": "said", "at": said, "id": n, "text": text},
                    {"kind": "made", "at": made, "id": n, "seconds": seconds}, {"kind": "handed", "at": made, "id": n},
                    {"kind": "tab", "at": play, "text": f"[bot] line {n} playing: {text}"}])

    def tab(at, text):
        out.append({"kind": "tab", "at": at, "text": text})

    heard(42, 46.0, 48.3, "Uh I'm just wondering how quickly you're responding these days.")
    reply(2, 48.4, [42], 50.1, 53.5, 5.3, 54, "Pretty quickly, Josh. Is it feeling slow to you?")
    tab(57, "[bot] someone started talking — pausing")
    tab(58, "[bot] quiet again — carrying on")
    heard(54.5, 58.5, 59.8, "Can you hear me? Whoa, that was very slow.")
    reply(3, 59.9, [54.5], 61, 61.8, 4.4, 65, "Sorry about that, Josh. Can you hear me okay now?")
    heard(61, 64.4, 65.0, "Yeah, this product should be fine.")
    reply(4, 65.1, [61], 65.9, 66.2, 5.2, 70, "Glad to hear it, Josh. What brings you to Convose today?")
    return out


def test_it_finds_what_josh_complained_about():
    found = [text for _, text in ce.problems(the_1752_call())]
    assert any(t.startswith("SLOW: 8.0s before 'Pretty quickly") and "making the voice (3.4s)" in t for t in found)
    assert any(t.startswith("CARRIED ON: 'Pretty quickly") for t in found)
    assert any(t.startswith("STALE: 'Sorry about that") for t in found)
    assert any(t.startswith("DOUBLE: 'Glad to hear it") for t in found)


def test_where_the_time_went_adds_up_to_the_wait():
    for r in ce.replies_in(the_1752_call()):
        wait = r["play"] - max(l["end"] for l in r["lines"])
        assert abs(sum(took for _, took in ce.stages(r)) - wait) < 0.01


def test_a_quick_reply_to_each_line_has_no_problems():
    events = [
        {"kind": "heard", "start": 1, "end": 2, "at": 2.8, "text": "What is your name then?"},
        {"kind": "look", "at": 2.9, "lines": [1]}, {"kind": "said", "at": 3.7, "id": 1, "text": "ClaudeBot."},
        {"kind": "made", "at": 3.9, "id": 1, "seconds": 1.0}, {"kind": "handed", "at": 3.9, "id": 1},
        {"kind": "tab", "at": 4.0, "text": "[bot] line 1 playing: ClaudeBot."},
    ]
    assert ce.problems(events) == []


def test_repeats_unheard_replies_and_unanswered_lines_are_found():
    events = the_1752_call()
    events += [{"kind": "look", "at": 80, "lines": []},
               {"kind": "said", "at": 81, "id": 5, "text": "Glad to hear it, Josh! What brings you to Convose today?"},
               {"kind": "tab", "at": 82, "text": "[bot] line 5 playing: Glad"},
               {"kind": "said", "at": 90, "id": 6, "text": "Hm."},
               {"kind": "tab", "at": 91, "text": "[bot] line 6 too late — never played"},
               {"kind": "said", "at": 92, "id": 7, "text": "Made way."}, {"kind": "withdrawn", "at": 93, "id": 7},
               {"kind": "heard", "start": 95, "end": 96, "at": 97, "text": "Is anyone still there please?"}]
    found = "\n".join(text for _, text in ce.problems(events))
    assert "REPEAT: 'Glad" in found and "NEVER HEARD: 'Hm.' (too late)" in found and "Made way" not in found
    assert "NO REPLY: to 'Is anyone" in found


def test_a_call_is_recorded_and_its_report_written_when_it_leaves():
    ce.add("heard", text="before any call")  # not kept
    bot = CallBot("Users", FakeVoice(), wake=lambda: None, claude=FakeClaude)
    bot.start()
    path = ce._path
    bot.write_down(Utterance(CALL, 100.0, 101.0, None), "Hello there, how are you?")
    bot.stop()
    assert [e["kind"] for e in ce.read(path)] == ["start", "voice", "heard"]
    assert "NO REPLY: to 'Hello there" in path.with_suffix(".txt").read_text()
    bot.stop()  # again, on quitting: fine


def test_a_report_of_an_empty_call_is_fine():
    assert "PROBLEMS (0)" in ce.report([])


def test_filler_sounds_are_in_the_report():
    events = [{"kind": "start", "at": 27.0, "version": "abc"},
              {"kind": "tab", "at": 30.0, "text": "[bot] filler: beep-up"}]
    assert "(filler sound: beep-up)" in ce.report(events)


def test_what_elevenlabs_said_is_in_the_report_and_its_answers_are_not_missed():
    report = ce.report([
        {"kind": "voice", "at": 100.0, "text": "ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat"},
        {"kind": "heard", "at": 103.0, "start": 101.0, "end": 102.0, "text": "What did you do last night?", "name": "Sam"},
        {"kind": "tab", "at": 105.0, "text": "[bot] line 0 playing: I watched Heat."}])
    assert "ElevenLabs decides" in report and "ElevenLabs: I watched Heat." in report and "NO REPLY" not in report
    assert report.index("last night?") < report.index("I watched Heat.")
