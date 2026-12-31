import base64
import io
import json

import numpy as np
import pytest

import card_voice
from card_voice import CardVoice

CARD = {"audio": base64.b64encode(b"recording").decode(), "front": "Wenn ich Zeit habe, rufe ich dich an.", "back": "If I have time, I'll call you."}


def make(tmp_path, monkeypatch, heard="", judged='{"right": true, "note": ""}', secret="k"):
    asked, fetched = [], []
    monkeypatch.setattr(card_voice.voice_notes, "sound", lambda recording: np.zeros(16000) if recording == b"recording" else None)

    def ask(prompt, text, model):
        asked.append(text)
        return judged

    def open_url(request, timeout):
        fetched.append(json.loads(request.data)["text"])
        return io.BytesIO(b"mp3")

    return CardVoice(lambda sound: heard, ask, open_url, tmp_path / "kept", lambda: secret), asked, fetched


def test_an_answer_is_read_out_and_paid_for_once(tmp_path, monkeypatch):
    voice, _, fetched = make(tmp_path, monkeypatch)
    for _ in range(2):
        assert voice.answer({"say": " I  agree. "}) == {"audio": base64.b64encode(b"mp3").decode()}
    assert fetched == ["I agree."]
    assert make(tmp_path / "2", monkeypatch, secret=None)[0].answer({"say": "Hi"}) is None
    assert voice.answer({}) == {"on": True}


def test_the_cards_own_words_need_no_claude(tmp_path, monkeypatch):
    voice, asked, _ = make(tmp_path, monkeypatch, heard="if i have time Ill call you")
    assert voice.answer(CARD) == {"heard": "if i have time Ill call you", "right": True, "note": ""}
    assert asked == []


def test_other_words_are_judged_by_claude(tmp_path, monkeypatch):
    voice, asked, _ = make(tmp_path, monkeypatch, heard="When I have time I call you", judged='Sure: {"right": false, "note": "Say \\"I\'ll call\\"."}')
    assert voice.answer(CARD) == {"heard": "When I have time I call you", "right": False, "note": 'Say "I\'ll call".'}
    assert asked == [f"The card asks: {CARD['front']}\nThe right English: {CARD['back']}\nThey said: When I have time I call you"]
    with pytest.raises(ValueError):
        make(tmp_path, monkeypatch, heard="Hm", judged="no idea")[0].answer(CARD)


def test_nothing_said_or_nothing_to_hear_it_with(tmp_path, monkeypatch):
    nothing = {"heard": "", "right": False, "note": ""}
    assert make(tmp_path, monkeypatch, heard=" ")[0].answer(CARD) == nothing
    assert make(tmp_path, monkeypatch)[0].answer({**CARD, "audio": "AAAA"}) == nothing
    assert make(tmp_path, monkeypatch, heard=None)[0].answer(CARD) is None
