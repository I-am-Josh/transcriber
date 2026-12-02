from datetime import datetime

from meeting import Line, Transcript, default_file_name, format_line, is_echo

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
