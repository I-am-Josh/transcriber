from datetime import datetime

import numpy as np

from meeting import BOT, CALL_BOT, is_claude_voice
from meeting import (SILENCE_WARN_SECONDS, Line, SilenceWatch, Transcript, default_file_name,
                     format_line, is_echo)

START = datetime(2026, 12, 2, 14, 30)
T0 = START.timestamp()


def them(text, start, end):
    return Line("Them", start, end, text)


def me(text, start, end):
    return Line("Me", start, end, text)


def test_echo_detected():
    assert is_echo(me("about the release next week", 0.2, 3.1),
                   them("So about the release next week", 0, 3))


def test_echo_needs_overlap():
    assert not is_echo(me("about the release next week", 10, 13),
                       them("So about the release next week", 0, 3))


def test_echo_needs_matching_words():
    assert not is_echo(me("Yeah I've got the artwork ready", 0.2, 3.1),
                       them("So about the release next week", 0, 3))


def test_format_line():
    assert format_line(me("Yeah", T0 + 60, T0 + 62)) == "[14:31] Me:   Yeah"
    assert format_line(them("Great.", T0 + 60, T0 + 62)) == "[14:31] Them: Great."


def test_format_line_for_the_window():
    # Spaces can't line the words up in a proportional font; a tab stop can.
    assert format_line(me("Yeah", T0 + 60, T0 + 62), tab=True) == "[14:31] Me:\tYeah"
    assert format_line(them("Great.", T0 + 60, T0 + 62), tab=True) == "[14:31] Them:\tGreat."


def test_them_then_echo_me_dropped():
    t = Transcript()
    a = them("So about the release next week", 0, 3)
    t.add(a)
    t.add(me("about the release next week", 0.2, 3.1))
    t.release(None)
    assert t.lines == [a]


def test_me_then_echo_them_dropped():
    t = Transcript()
    t.add(me("about the release next week", 0.2, 3.1))
    a = them("So about the release next week", 0, 3)
    t.add(a)
    t.release(None)
    assert t.lines == [a]


def test_me_held_while_them_open():
    t = Transcript()
    m = me("Yeah", 3, 5)
    t.add(m)
    t.release(them_open_since=4.0)
    assert t.lines == []
    t.release(None)
    assert t.lines == [m]


def test_lines_in_start_order_and_indices():
    t = Transcript()
    a = them("Hello there", 10, 12)
    m = me("Something else entirely", 8, 9)
    t.add(a)
    t.add(m)
    t.release(None)
    assert t.lines == [m, a]
    assert t.take_new() == [(0, a), (0, m)]
    assert t.take_new() == []


def test_empty_counts_held_lines():
    t = Transcript()
    assert t.empty()
    t.add(me("Hello", 0, 1))
    t.release(0.5)  # Them still talking: the Me line is held back, not shown
    assert t.lines == [] and not t.empty()


def test_save_text():
    t = Transcript()
    t.add(them("Hi.", T0, T0 + 1))
    t.add(me("Hello.", T0 + 60, T0 + 61))
    t.release_all()
    ended = datetime(2026, 12, 2, 15, 12)
    assert t.save_text(START, ended) == (
        "Meeting — Wednesday 2 December 2026, 14:30\n"
        "\n"
        "[14:30] Them: Hi.\n"
        "[14:31] Me:   Hello.\n"
        "\n"
        "Ended 15:12 (42 min)\n"
    )


def test_default_file_name():
    assert default_file_name(START) == "Meeting 2026-12-02 14.30.txt"


def second_of(value=0.0):
    """One second of 16 kHz audio, all `value`."""
    return np.full(16_000, value, dtype=np.float32)


def test_silence_watch_warns_on_zeros():
    watch = SilenceWatch(T0)
    warnings = [watch.feed(second_of(0.0), T0 + s) for s in range(1, 62)]
    assert warnings.count("warn") == 1
    assert warnings.index("warn") == SILENCE_WARN_SECONDS - 1  # the feed at T0 + 60
    assert set(warnings) == {None, "warn"}
    assert not watch.stale(T0 + 120)


def test_silence_watch_quiet_on_sound():
    watch = SilenceWatch(T0)
    for s in range(1, 121):
        chunk = second_of(0.0)
        if s == 10:
            chunk[100] = 1e-6  # a single sample is enough: real audio is never exact zeros
        assert not watch.feed(chunk, T0 + s)
        assert not watch.stale(T0 + s)


def test_silence_watch_warns_when_nothing_arrives():
    watch = SilenceWatch(T0)
    assert not watch.stale(T0 + 59)
    assert watch.stale(T0 + 61)
    assert not watch.stale(T0 + 62)


def test_echo_spanning_two_them_lines_dropped():
    # On speakers, the room's echo fills Them's short pause, so the mic hears
    # two Them lines as one Me line: half its words match each.
    t = Transcript()
    a = them("we should ship the release on monday morning", 0, 4)
    b = them("and then send the notes to the whole team", 4.8, 9)
    t.add(a)
    t.add(b)
    t.add(me("we should ship the release on monday morning and then send the notes to the whole team", 0.1, 9.1))
    t.release(None)
    assert t.lines == [a, b]


def test_echo_spanning_two_them_lines_arriving_after_me():
    t = Transcript()
    a = them("we should ship the release on monday morning", 0, 4)
    t.add(a)
    t.add(me("we should ship the release on monday morning and then send the notes to the whole team", 0.1, 9.1))
    t.release(them_open_since=4.8)  # Them's second line is still being spoken
    b = them("and then send the notes to the whole team", 4.8, 9)
    t.add(b)
    t.release(None)
    assert t.lines == [a, b]


def test_short_reply_is_not_echo():
    # On headphones, "Okay." over a Them line that also says "okay" is a reply.
    t = Transcript()
    a = them("right so I think we can ship it on Monday okay", 0, 8)
    m = me("Okay.", 5, 6)
    t.add(a)
    t.add(m)
    t.release(None)
    assert t.lines == [a, m]
    assert not is_echo(me("Monday okay", 5, 6), a)
    assert is_echo(me("Monday okay ship", 5, 6), a)


def test_silence_watch_says_when_sound_arrives_after_warning():
    # Notes started a while before joining the call: the warning was wrong.
    watch = SilenceWatch(T0)
    assert watch.feed(second_of(0.0), T0 + 61) == "warn"
    assert watch.feed(second_of(0.0), T0 + 62) is None
    assert watch.feed(second_of(0.01), T0 + 63) == "heard"
    assert watch.feed(second_of(0.01), T0 + 64) is None
    assert watch.feed(second_of(0.0), T0 + 200) is None
    assert not watch.stale(T0 + 300)


def test_claude_lines_are_shown_at_once_and_saved():
    t = Transcript()
    t.add(them("What does the gate do?", T0, T0 + 2))
    t.add(Line(BOT, T0 + 5, T0 + 5, "It drops speech below the room's noise."))
    assert [l.speaker for _, l in t.take_new()] == ["Them", BOT]
    assert "[14:30] ClaudeBot: It drops speech" in t.save_text(START, datetime(2026, 12, 2, 15, 0))


def test_a_claude_line_is_never_taken_for_an_echo():
    t = Transcript()
    t.add(Line(BOT, T0, T0, "the gate is in speech dot py"))
    t.add(me("the gate is in speech dot py", T0, T0 + 2))
    t.release_all()
    assert [l.speaker for l in t.lines] == [BOT, "Me"]


SAID = Line(BOT, T0, T0, "A keep-alive probably won't help, because it's already there. Check the bot tab's console when Covo cuts out.")


def test_claude_voice_coming_back_is_recognised_in_pieces():
    assert is_claude_voice(them("A keepalive probably won't help because it's already there.", T0 + 8, T0 + 12), [SAID])
    assert is_claude_voice(them("Check the bot tabs console when Covo cuts out.", T0 + 13, T0 + 16), [SAID])


def test_a_reply_to_claude_is_not_its_voice():
    assert not is_claude_voice(them("Okay, I'll check the console then, thanks.", T0 + 20, T0 + 22), [SAID])
    assert not is_claude_voice(them("Okay.", T0 + 20, T0 + 21), [SAID])


def test_the_same_words_much_later_are_not_its_voice():
    assert not is_claude_voice(them("Check the bot tabs console when Covo cuts out.", T0 + 600, T0 + 603), [SAID])


def test_a_short_claude_line_coming_back_garbled_is_its_voice():
    from meeting import is_claude_voice
    said = [Line(CALL_BOT, 100, 100, "Hmmmmmmm.")]
    assert is_claude_voice(Line("Them", 100.5, 102, "Itch mm mm mm mm mm."), said)
    assert is_claude_voice(Line("Them", 101, 101.5, "Hum."), [Line(CALL_BOT, 100, 100, "Hum.")])
    assert not is_claude_voice(Line("Them", 110, 112, "What do you mean?"), said)  # later: a reply
    go_on = [Line(CALL_BOT, 100, 100, "Go on.")]
    assert not is_claude_voice(Line("Them", 101, 105, "so the thing I wanted to ask was this"), go_on)
