import pytest

import bot_name
import call_events
import call_help
import call_log
import flashcards
import private_english


@pytest.fixture(autouse=True)
def first_name(monkeypatch):
    """A Voice() takes the name saved on this Mac, which must not reach the next test."""
    monkeypatch.setattr(bot_name, "name", bot_name.FIRST)


@pytest.fixture(autouse=True)
def private_call_log(tmp_path, monkeypatch):
    """Tests never write into the real call log."""
    monkeypatch.setattr(call_log, "FOLDER", tmp_path / "calls")
    monkeypatch.setattr(call_events, "_path", None)
    monkeypatch.setattr(call_events, "listener", None)
    monkeypatch.setattr(call_help, "FILE", tmp_path / "recaps.json")
    monkeypatch.setattr(flashcards, "FILE", tmp_path / "flashcards.json")
    monkeypatch.setattr(private_english, "FILE", tmp_path / "private-english.json")
