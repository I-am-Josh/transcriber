"""Keeping what was dictated, and saying whether it was written down right."""
import json
import os
import wave

import numpy as np

import dictate
import takes
from speech import SAMPLE_RATE


def test_keeps_the_sound_and_what_was_made_of_it(tmp_path):
    path = takes.save(np.full(SAMPLE_RATE, 0.5, np.float32), tmp_path, text="Hello", mic="a mic")
    assert json.loads(path.read_text()) == {"text": "Hello", "mic": "a mic", "right": None}
    with wave.open(str(path.with_suffix(".wav"))) as f:
        assert (f.getframerate(), f.getnframes()) == (SAMPLE_RATE, SAMPLE_RATE)
        assert abs(np.frombuffer(f.readframes(1), "<i2")[0] / 32767 - 0.5) < 0.001


def test_a_click_marks_the_take_and_closes_the_box(tmp_path):
    marked = []
    box = takes.CheckBox(lambda: marked.append(True))
    for button, right in zip(box.buttons, (True, False)):
        path = takes.save(np.zeros(10, np.float32), tmp_path, text="Hello")
        box.path = path
        button.clicked_(None)
        assert json.loads(path.read_text())["right"] is right
        assert box.path is None
    assert len(marked) == 2


def test_old_takes_are_deleted(tmp_path):
    old, new = (takes.save(np.zeros(10, np.float32), tmp_path, text=t) for t in "ab")
    for path in (old, old.with_suffix(".wav")):
        os.utime(path, (0, 0))
    takes.prune(tmp_path)
    assert sorted(tmp_path.iterdir()) == sorted([new, new.with_suffix(".wav")])


def dictation(monkeypatch, clicks, touched):
    monkeypatch.setattr(dictate, "clicks", lambda: clicks)
    monkeypatch.setattr(dictate, "key_pressed_at", lambda: touched)
    d = dictate.Dictation.__new__(dictate.Dictation)
    d.unstopped_at, d.clicks_then = 100.0, 7
    return d


def test_marking_a_take_does_not_count_as_moving_away_from_it(monkeypatch):
    """Or its full stop wouldn't come back when the next take carries on."""
    d = dictation(monkeypatch, clicks=8, touched=50.0)
    d.take_marked()
    assert d.unstopped_at > 100


def test_clicking_or_typing_elsewhere_first_still_does(monkeypatch):
    d = dictation(monkeypatch, clicks=9, touched=50.0)
    d.take_marked()
    assert d.unstopped_at == 100
    d = dictation(monkeypatch, clicks=8, touched=150.0)
    d.take_marked()
    assert d.unstopped_at == 100
