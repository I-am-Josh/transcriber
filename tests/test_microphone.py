"""Which microphone dictation listens to."""
import dictate


def microphone(monkeypatch, default, busy=lambda: False):
    """A Microphone whose opens are counted; `default` is a one-item list: the Mac's input."""
    monkeypatch.setattr(dictate, "default_input", lambda: default[0])
    opened = []

    class Stream:
        def __init__(self, **options):
            opened.append(default[0])

        def start(self):
            pass

        def close(self, ignore_errors=True):
            pass

    monkeypatch.setattr(dictate.sd, "InputStream", Stream)
    monkeypatch.setattr(dictate.sd, "_terminate", lambda: None)
    monkeypatch.setattr(dictate.sd, "_initialize", lambda: None)
    monkeypatch.setattr(dictate.sd, "query_devices", lambda kind: {"name": "a mic"})
    mic = dictate.Microphone(lambda *args: None, busy)
    mic.open()
    return mic, opened


def test_moves_to_the_headset_when_it_is_plugged_in(monkeypatch):
    """The MacBook's own mic keeps sending audio then, so nothing looks broken:
    95 takes went through it with the headset in (2026-12-31)."""
    default = [1]
    mic, opened = microphone(monkeypatch, default)
    mic.check()
    assert opened == [1]
    default[0] = 2
    mic.check()
    mic.check()
    assert opened == [1, 2]


def test_does_not_change_mic_in_the_middle_of_a_take(monkeypatch):
    default, talking = [1], [True]
    mic, opened = microphone(monkeypatch, default, lambda: talking[0])
    default[0] = 2
    mic.check()
    assert opened == [1]
    talking[0] = False
    mic.check()
    assert opened == [1, 2]


def test_keeps_its_mic_when_the_mac_cannot_say_which_is_in_use(monkeypatch):
    default = [1]
    mic, opened = microphone(monkeypatch, default)
    default[0] = None
    mic.check()
    assert opened == [1]


def test_the_mac_says_which_input_is_in_use():
    assert dictate.default_input() is None or dictate.default_input() > 0
