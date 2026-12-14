import urllib.request
import urllib.error

import pytest

import meeting_voice as mv


def test_file_paths_are_said_as_file_names():
    assert mv.speakable("See src/bot/elevenLabs.js:108 and meeting.py.") == "See elevenLabs.js and meeting.py."


def test_say_makes_16k_speech():
    pcm = mv.synthesize("Hello there.")
    seconds = len(pcm) / 2 / mv.RATE
    assert 0.3 < seconds < 5


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def test_nothing_is_spoken_without_a_tab():
    made = []
    voice = mv.Voice(synthesize=lambda t: made.append(t) or b"xx", clock=Clock())
    voice.server = object()
    assert not voice.say("hello")
    assert made == []


def test_a_tab_that_stopped_asking_counts_as_gone():
    clock = Clock()
    voice = mv.Voice(synthesize=lambda t: b"xx", clock=clock)
    voice.server = object()
    assert voice.next_speech(0) is None
    assert voice.say("hello")
    clock.now += mv.LISTENER_GONE + 1
    assert not voice.say("again")


@pytest.fixture
def served(monkeypatch):
    monkeypatch.setattr(mv, "PORT", 8793)
    monkeypatch.setattr(mv, "WAIT", 0.2)
    voice = mv.Voice(synthesize=lambda t: t.encode())
    assert voice.start()
    yield voice
    voice.server.shutdown()
    voice.server.server_close()


def ask(origin="http://localhost:3000"):
    request = urllib.request.Request(f"http://127.0.0.1:8793/speech", headers={"Origin": origin})
    return urllib.request.urlopen(request, timeout=5)


def test_the_tab_gets_what_claude_says(served):
    assert ask().status == 204  # nothing to say yet; now a tab is known to be there
    assert served.say("hello")
    reply = ask()
    assert reply.status == 200 and reply.read() == b"hello"
    assert reply.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"


def test_other_websites_are_refused(served):
    with pytest.raises(urllib.error.HTTPError):
        ask("https://example.com")
