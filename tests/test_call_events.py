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


ELEVENLABS = {"kind": "voice", "at": 0.0, "text": "ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat"}


def said_to_it(start, end, text="Hey Claude, are you there?", name="Sam", called=True):
    return {"kind": "heard", "at": end + 1, "start": start, "end": end, "text": text, "name": name, "called": called}


def tab(at, text):
    return {"kind": "tab", "at": at, "text": f"[bot] {text}"}


def found(*events):
    return [text for _, text in ce.problems([ELEVENLABS, *events])]


def test_elevenlabs_missing_someone_who_called_it_is_a_problem():
    assert found(said_to_it(10, 12), tab(40, "line 0 playing: Hi all.")) == [
        "NO REPLY: to 'Hey Claude, are you there?' (Sam): why isn't known, and the room was quiet"]
    assert found(said_to_it(10, 12), tab(14, "line 0 playing: Yes, hi Sam.")) == []
    # What isn't said to it needs no reply.
    assert found(said_to_it(10, 12, "I went to the beach.", called=False), tab(40, "line 0 playing: Hi all.")) == []


def test_why_elevenlabs_did_not_answer():
    call = said_to_it(10, 12)

    def why(*events):
        return next(t for t in found(*events) if t.startswith("NO REPLY")).split("(Sam): ")[1]

    assert why(call, said_to_it(13, 15, "No, I was asking you.", "Ann", False)) == "why isn't known, and people went on talking"
    assert why(call, tab(20, "what ElevenLabs said waited too long — never played")) == "its reply was never played"
    # The tab drops a reply once it has waited 13 s, so that comes later.
    assert why(call, tab(27, "what ElevenLabs said waited too long — never played")) == "its reply was never played"
    assert why(call, tab(24, "line 0 playing: Hi Ann."),
               tab(27, "what ElevenLabs said waited too long — never played")).startswith("why isn't known")
    assert why(call, tab(13, "ElevenLabs skipped its turn")) == "it chose to say nothing"
    assert why(call, tab(13, "ElevenLabs heard: Hey Claude, are you there?")) == "it heard them, and nothing came"
    assert why(tab(5, "ElevenLabs heard: Hi."), call) == "it didn't notice that they had finished"
    assert why(tab(5, "ElevenLabs disconnected — connecting again in 1s"), call) == "it was disconnected"
    assert why(tab(5, "mic is not live — holding what ElevenLabs has to say until it is"), call) == "its mic was off"
    assert why(tab(5, "mic is not live — holding"), tab(6, "mic is live"), call).startswith("why isn't known")


def test_a_slow_answer_of_elevenlabs_is_a_problem_but_not_the_time_they_went_on():
    assert found(said_to_it(10, 12), tab(17, "line 0 playing: Yes, hi Sam.")) == [
        "SLOW: 5.0s before 'Yes, hi Sam.', the answer to 'Hey Claude, are you there?'"]
    assert found(said_to_it(10, 12), said_to_it(13, 16, "I have a question.", called=False),
                 tab(17, "line 0 playing: Go on.")) == []


def test_one_slow_answer_to_two_lines_is_one_problem():
    texts = found(said_to_it(10, 12), said_to_it(15, 16, "Hello, Claude?"), tab(20, "line 0 playing: Yes, hi Sam."))
    assert texts == ["SLOW: 8.0s before 'Yes, hi Sam.', the answer to 'Hey Claude, are you there?'"]


def test_replies_of_elevenlabs_nobody_heard_and_lost_connections_are_problems():
    assert found(tab(20, "what ElevenLabs said waited too long — never played (6.1s, sound from Ann 90% of it): Hi Ann.")) == [
        "NEVER HEARD: what ElevenLabs said waited too long — never played (6.1s, sound from Ann 90% of it): Hi Ann."]
    lost = tab(20, "ElevenLabs disconnected — connecting again in 1s")
    assert found(lost, tab(50, "ElevenLabs is connected")) == ["DISCONNECTED: ElevenLabs was gone for 30s"]
    assert found(lost, tab(21, "ElevenLabs is connected")) == []  # over before anyone noticed
    assert found(lost, tab(21, "ElevenLabs is disconnected until someone joins the call"),
                 tab(90, "ElevenLabs is connected")) == []  # nobody was there


def test_the_report_says_how_often_elevenlabs_answered():
    report = ce.report([ELEVENLABS, said_to_it(10, 12), tab(14, "line 0 playing: Yes, hi Sam."), said_to_it(60, 62)])
    assert "Spoken to 2 times, answered 1. Wait: middle 2.0s, longest 2.0s" in report
    assert "user_transcript" in report  # what it heard isn't in the log
    assert "user_transcript" not in ce.report([ELEVENLABS, said_to_it(10, 12), tab(13, "ElevenLabs heard: Hey Claude")])


def test_each_voice_is_judged_by_its_own_rules():
    puck = {"kind": "voice", "at": 100.0, "text": "Puck voice · Claude decides what to say and does the chat"}
    texts = found(said_to_it(10, 12, "I went to the beach.", called=False), tab(13, "line 0 playing: Nice."),
                  puck, said_to_it(110, 112, "I went to the beach again.", called=False))
    assert texts == ["NO REPLY: to 'I went to the beach again.'"]


def test_the_log_says_who_spoke_to_it():
    bot = CallBot("Users", FakeVoice(), wake=lambda: None, claude=FakeClaude)
    ce.start()  # not bot.start(), which loads the speech models
    path = ce._path
    bot.claude.called = lambda line: "Claude" in line.text
    for i, text in enumerate(("Hey Claude, hello.", "Is it raining there?", "It is raining here.")):
        bot.write_down(Utterance(CALL, 100.0 + i, 100.5 + i, None), text)
    bot.claude.alone_with = True  # just the two of them: a question is for it
    bot.write_down(Utterance(CALL, 110.0, 111.0, None), "Is it raining there?")
    ce.stop()
    assert [e["called"] for e in ce.read(path) if e["kind"] == "heard"] == [True, False, False, True]
