import pytest

import call_events
import call_log
import corrections
import private_english


@pytest.fixture(autouse=True)
def private_call_log(tmp_path, monkeypatch):
    """Tests never write into the real call log."""
    monkeypatch.setattr(call_log, "FOLDER", tmp_path / "calls")
    monkeypatch.setattr(call_events, "_path", None)
    monkeypatch.setattr(call_events, "listener", None)
    monkeypatch.setattr(corrections, "FILE", tmp_path / "uncorrected.json")
    monkeypatch.setattr(private_english, "FILE", tmp_path / "private-english.json")
