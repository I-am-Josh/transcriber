import base64
import json
import threading
import time
import urllib.error
import urllib.request
from unittest.mock import ANY

import numpy as np
import pytest

import meeting_voice as mv


def test_file_paths_are_said_as_file_names():
    assert mv.speakable("See src/bot/elevenLabs.js:108 and meeting.py.") == "See elevenLabs.js and meeting.py."


def test_want_to_is_said_as_a_whole_question():
    assert mv.speakable("Use simple words. Want to try it?") == "Use simple words. Do you want to try it?"
    assert mv.speakable("Ashish, want a simple example?") == "Ashish, do you want a simple example?"
    assert mv.speakable("Want me to explain one?") == "Do you want me to explain one?"
    for whole in ("What do you want to try?", "If you want, we can stop. Okay?", "Would you want to?", "People want it."):
        assert mv.speakable(whole) == whole


def test_resample_length():
    assert len(mv.resample_24k_to_16k(np.zeros(2400, np.int16))) == 1600


def test_resample_keeps_the_sound():
    tone = (np.sin(np.arange(2400) / 24000 * 2 * np.pi * 440) * 10000).astype(np.int16)
    out = mv.resample_24k_to_16k(tone)
    assert out.dtype == np.int16
    expected = np.sin(np.arange(1600) / 16000 * 2 * np.pi * 440) * 10000
    assert np.abs(out[10:-10] - expected[10:-10]).max() < 300


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def fake_synthesize(text, voice):
    return f"{voice}:{text}".encode()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def voice_with_tab(tmp_path, clock):
    voice = mv.Voice(synthesize=fake_synthesize, clock=clock, settings=tmp_path / "c.json")
    voice.set_voice("Puck")
    voice.server = object()
    assert voice.next_speech(0) is None  # a tab asked: now one is known to be there
    return voice


def tone(seconds, quiet=0.3):
    """Speech for the tab: a tone with `quiet` seconds of silence on each side."""
    silence = np.zeros(int(quiet * mv.RATE), np.int16)
    return np.concatenate([silence, np.full(int(seconds * mv.RATE), 9000, np.int16), silence]).tobytes()


def seconds(item):
    return len(base64.b64decode(item["pcm"])) / 2 / mv.RATE


def test_a_reply_is_sent_from_its_first_sentence_on(voice_with_tab):
    made = []
    voice_with_tab.synthesize = lambda text, v: made.append(text) or tone(1)
    voice_with_tab.say("Good to hear you, Ann. What do you do? I'm curious.")
    first, rest = (json.loads(get_speech(voice_with_tab)) for _ in range(2))
    assert made == ["Good to hear you, Ann.", "What do you do? I'm curious."]
    assert (first["kind"], first["more"], first["text"]) == ("say", True, "Good to hear you, Ann. What do you do? I'm curious.")
    assert (rest["kind"], rest["more"], rest["id"]) == ("more", False, first["id"])
    assert seconds(first) == pytest.approx(1.35, abs=0.01) and seconds(rest) == pytest.approx(0.3 + 0.05 + 1.3, abs=0.01)
    # Its length, for when it's over, counts the rest too.
    assert voice_with_tab.lengths[first["id"]] == pytest.approx(1.35 * 51 / 22, abs=0.01)


def test_a_rest_that_cannot_be_made_is_sent_empty(voice_with_tab):
    def synthesize(text, v):
        if text == "How are you?":
            raise RuntimeError
        return tone(1)
    voice_with_tab.synthesize = synthesize
    voice_with_tab.say("Hi Ann, welcome! How are you?")
    assert json.loads(get_speech(voice_with_tab))["more"]
    assert json.loads(get_speech(voice_with_tab))["pcm"] == ""


@pytest.mark.parametrize("text, first", [
    ("Hello! Good to hear you. Who's there?", "Hello! Good to hear you."),  # too short to go alone
    ("That was good old Mr. Smith again.", "That was good old Mr. Smith again."),
    ("It costs 3.50 in U.S. dollars.", "It costs 3.50 in U.S. dollars."),
])
def test_where_a_reply_is_cut(text, first):
    assert mv.first_and_rest(text)[0] == first


def get_speech(voice, wait=5):
    voice.work.join()  # whatever was said has been made into audio
    return voice.next_speech(wait)


def test_nothing_is_spoken_without_a_tab(tmp_path, clock):
    made = []
    voice = mv.Voice(synthesize=lambda t, v: made.append(t) or b"xx", clock=clock, settings=tmp_path / "c.json")
    voice.server = object()
    assert not voice.say("hello")
    assert not voice.post("hello")
    voice.work.join()
    assert made == []


def test_a_tab_that_stopped_asking_counts_as_gone(voice_with_tab, clock):
    assert voice_with_tab.say("hello")
    clock.advance(mv.LISTENER_GONE + 1)
    assert not voice_with_tab.say("again")


def test_say_item_carries_text_and_audio(voice_with_tab):
    voice_with_tab.say("hi")
    item = json.loads(get_speech(voice_with_tab))
    assert item["kind"] == "say" and item["text"] == "hi" and base64.b64decode(item["pcm"])


def test_say_uses_the_chosen_voice(voice_with_tab):
    voice_with_tab.set_voice("Heart")
    voice_with_tab.say("hi")
    item = json.loads(get_speech(voice_with_tab))
    assert base64.b64decode(item["pcm"]) == b"af_heart:hi"


def test_post_item_has_no_audio(voice_with_tab):
    voice_with_tab.post("Takeaways: x")
    item = json.loads(get_speech(voice_with_tab))
    assert item == {"id": ANY, "kind": "post", "text": "Takeaways: x", "pcm": None, "more": False, "to": None,
                    "typed": None, "wipe": False, "pin": False, "ratio": None, "link": None}


def test_a_gif_and_a_drawing_reach_the_tab(voice_with_tab):
    voice_with_tab.send_gif("https://media.giphy.com/a.gif", 1.5)
    voice_with_tab.send_drawing("<svg/>")
    gif, drawing = json.loads(get_speech(voice_with_tab)), json.loads(get_speech(voice_with_tab))
    assert (gif["kind"], gif["text"], gif["ratio"]) == ("gif", "https://media.giphy.com/a.gif", 1.5)
    assert (drawing["kind"], drawing["text"]) == ("drawing", "<svg/>")


def test_items_keep_their_order_and_ids_grow(voice_with_tab):
    voice_with_tab.say("one")
    voice_with_tab.post("two")
    first, second = json.loads(get_speech(voice_with_tab)), json.loads(get_speech(voice_with_tab))
    assert [first["text"], second["text"]] == ["one", "two"]
    assert second["id"] > first["id"]


def test_stale_items_are_dropped(voice_with_tab, clock):
    voice_with_tab.say("old")
    clock.advance(31)
    assert get_speech(voice_with_tab, wait=0) is None


def test_forget_drops_what_was_not_yet_spoken(voice_with_tab):
    voice_with_tab.say("one")
    voice_with_tab.post("two")
    voice_with_tab.work.join()
    voice_with_tab.forget()
    assert get_speech(voice_with_tab, wait=0) is None


def test_voice_choice_persists(tmp_path):
    mv.Voice(settings=tmp_path / "c.json").set_voice("Heart")
    assert mv.Voice(settings=tmp_path / "c.json").voice_name == "Heart"
    assert json.loads((tmp_path / "c.json").read_text()) == {"voice": "Heart"}


def test_elevenlabs_is_the_default_voice(tmp_path):
    assert mv.Voice(settings=tmp_path / "missing" / "c.json").voice_name == "ElevenLabs"
    (tmp_path / "bad.json").write_text("{not json")
    assert mv.Voice(settings=tmp_path / "bad.json").voice_name == "ElevenLabs"


def test_a_choice_saved_under_its_old_name_still_counts(tmp_path):
    (tmp_path / "c.json").write_text('{"voice": "Covo"}')
    assert mv.Voice(settings=tmp_path / "c.json").voice_name == "ElevenLabs"


def test_unknown_voice_is_refused(tmp_path):
    with pytest.raises(ValueError):
        mv.Voice(settings=tmp_path / "c.json").set_voice("Samantha")


def test_say_before_model_loaded_does_not_block(voice_with_tab):
    loaded = threading.Event()

    def slow_synthesize(text, voice):
        loaded.wait(5)  # the model is still loading
        return b"pcm"

    voice_with_tab.synthesize = slow_synthesize
    start = time.monotonic()
    assert voice_with_tab.say("hi")
    assert time.monotonic() - start < 0.5
    loaded.set()
    item = json.loads(get_speech(voice_with_tab))
    assert base64.b64decode(item["pcm"]) == b"pcm"


def test_load_runs_in_the_background_once(tmp_path):
    started, release, calls = threading.Event(), threading.Event(), []

    class Synth:
        def load(self):
            calls.append(1)
            started.set()
            release.wait(5)

        def __call__(self, text, voice):
            return b""

    voice = mv.Voice(synthesize=Synth(), settings=tmp_path / "c.json")
    voice.load()
    assert calls == []  # ElevenLabs talks
    voice.in_call = True
    voice.set_voice("Puck")
    start = time.monotonic()
    voice.load()
    voice.load()
    assert time.monotonic() - start < 0.5
    assert started.wait(5)
    release.set()
    voice.load()
    assert calls == [1]


@pytest.fixture
def served(monkeypatch, tmp_path):
    monkeypatch.setattr(mv, "PORT", 8793)
    monkeypatch.setattr(mv, "WAIT", 0.2)
    voice = mv.Voice(synthesize=lambda t, v: t.encode(), settings=tmp_path / "c.json")
    voice.set_voice("Puck")
    assert voice.start()
    yield voice
    voice.server.shutdown()
    voice.server.server_close()


def ask(origin="http://localhost:3000"):
    request = urllib.request.Request("http://127.0.0.1:8793/speech", headers={"Origin": origin})
    return urllib.request.urlopen(request, timeout=5)


def test_the_tab_gets_what_claude_says(served):
    assert ask().status == 204  # nothing to say yet; now a tab is known to be there
    assert served.say("hello")
    reply = ask()
    assert reply.status == 200 and reply.headers["Content-Type"] == "application/json"
    item = json.loads(reply.read())
    assert item["kind"] == "say" and item["text"] == "hello" and base64.b64decode(item["pcm"]) == b"hello"
    assert reply.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"


def test_other_websites_are_refused(served):
    with pytest.raises(urllib.error.HTTPError):
        ask("https://example.com")


def test_audience_choice_persists_alongside_the_voice(tmp_path):
    settings = tmp_path / "c.json"
    mv.Voice(settings=settings).set_voice("Heart")
    mv.Voice(settings=settings).set_audience("Users")
    again = mv.Voice(settings=settings)
    assert (again.voice_name, again.audience) == ("Heart", "Users")


def test_team_is_the_default_audience_and_unknown_is_refused(tmp_path):
    assert mv.Voice(settings=tmp_path / "missing.json").audience == "Team"
    with pytest.raises(ValueError):
        mv.Voice(settings=tmp_path / "c.json").set_audience("Everyone")


def send_room(text, origin="http://localhost:3001"):
    request = urllib.request.Request(
        "http://127.0.0.1:8793/room", data=text.encode(), method="POST",
        headers={"Origin": origin, "Content-Type": "text/plain;charset=UTF-8"})
    return urllib.request.urlopen(request, timeout=5)


def test_room_notes_from_the_tab_reach_on_room(served):
    heard = []
    served.on_room = heard.append
    reply = send_room("Sarah is speaking right now.")
    assert reply.status == 204
    assert reply.headers["Access-Control-Allow-Origin"] == "http://localhost:3001"
    assert heard == ["Sarah is speaking right now."]


def test_room_notes_from_other_websites_are_refused(served):
    heard = []
    served.on_room = heard.append
    with pytest.raises(urllib.error.HTTPError):
        send_room("Sarah joined the call.", "https://example.com")
    assert heard == []


def send_hear(samples, origin="http://localhost:3001"):
    body = np.asarray(samples, np.int16).tobytes()
    request = urllib.request.Request(
        "http://127.0.0.1:8793/hear", data=body, method="POST",
        headers={"Origin": origin, "Content-Type": "text/plain;charset=x-user-defined"})
    return urllib.request.urlopen(request, timeout=5)


def test_call_audio_is_answered_with_how_likely_it_is_speech(served):
    heard = []
    served.on_call = lambda pcm, speech, *_: heard.append(pcm) or speech
    served.detect_speech = lambda pcm: 0.875
    reply = send_hear([1000] * 4000)
    assert reply.status == 200
    assert reply.headers["Access-Control-Allow-Origin"] == "http://localhost:3001"
    assert json.loads(reply.read()) == {"speech": 0.875, "withdrawn": 0, "voice": "Puck", "hums": 0, "elevenLabs": False, "face": False}
    assert len(heard) == 1 and len(heard[0]) == 4000


def test_call_audio_still_goes_through_when_the_speech_check_fails(served):
    heard = []
    served.on_call = lambda pcm, speech, *_: heard.append(pcm) or speech

    def broken(pcm):
        raise RuntimeError("no model")
    served.detect_speech = broken
    assert json.loads(send_hear([0] * 4000).read()) == {"withdrawn": 0, "voice": "Puck", "hums": 0, "elevenLabs": False, "face": False}
    assert len(heard) == 1


def test_speech_detector_runs_whole_windows_and_carries_the_rest_over():
    windows = []

    def model(window):
        windows.append(len(window))
        return 0.9 if window.max() > 0 else 0.1
    detector = mv.SpeechDetector(model=model)
    assert detector(np.zeros(700, np.float32)) == 0.1  # one window, 188 samples left over
    assert detector(np.ones(400, np.float32)) == 0.9  # 188 + 400: one more window
    assert windows == [512, 512]


def test_speech_detector_reports_none_before_a_whole_window():
    detector = mv.SpeechDetector(model=lambda window: 1.0)
    assert detector(np.zeros(100, np.float32)) is None


def test_the_tab_is_told_the_version_of_its_code(tmp_path):
    voice = mv.Voice(settings=tmp_path / "c.json")
    assert "code" not in voice.wanted()
    voice.code = "abc"
    assert voice.wanted()["code"] == "abc"


def test_speech_detector_tells_speech_from_noise():
    """The real Silero model: steady noise and hum are not speech."""
    detector = mv.SpeechDetector()
    rng = np.random.default_rng(0)
    assert detector((rng.standard_normal(8000) * 0.1).astype(np.float32)) < 0.5
    hum = (0.2 * np.sin(2 * np.pi * 120 * np.arange(8000) / 16000)).astype(np.float32)
    assert detector(hum) < 0.5


def test_the_tabs_log_lines_go_into_transcribers_log(served, capsys):
    request = urllib.request.Request(
        "http://127.0.0.1:8793/log", data="[bot] mic is not live — holding".encode(), method="POST",
        headers={"Origin": "http://localhost:3001", "Content-Type": "text/plain;charset=UTF-8"})
    assert urllib.request.urlopen(request, timeout=5).status == 200
    assert "[tab] [bot] mic is not live — holding" in capsys.readouterr().out


def test_a_line_is_kept_for_the_next_tab_when_the_asking_one_has_gone(voice_with_tab):
    # A reloaded tab: the old page's request is still open but nobody's there.
    assert voice_with_tab.say("hello")
    voice_with_tab.work.join()
    assert voice_with_tab.next_speech(5, alive=lambda: False) is None
    body = voice_with_tab.next_speech(5)
    assert body is not None and json.loads(body)["text"] == "hello"


def test_a_gone_tab_stops_waiting_without_an_item(voice_with_tab):
    started = time.monotonic()
    assert voice_with_tab.next_speech(5, alive=lambda: False) is None
    assert time.monotonic() - started < 2


def test_a_reloaded_tabs_open_request_does_not_take_the_next_line(served, monkeypatch):
    import socket as sk
    monkeypatch.setattr(mv, "WAIT", 3)
    old = sk.create_connection(("127.0.0.1", 8793))
    old.sendall(b"GET /speech HTTP/1.1\r\nHost: x\r\nOrigin: http://localhost:3000\r\n\r\n")
    time.sleep(0.3)
    old.close()  # the page reloaded
    time.sleep(0.2)
    assert served.say("hello")
    served.work.join()
    time.sleep(0.8)  # the old request notices it's gone
    body = json.loads(ask().read())
    assert body["text"] == "hello"


def test_the_tab_saying_a_line_started_playing_is_passed_on(served):
    played = []
    served.on_played = lambda text, seconds: played.append(text)
    request = urllib.request.Request(
        "http://127.0.0.1:8793/log", data="[bot] line 7 playing: Hi Josh, how are you?".encode(),
        method="POST", headers={"Origin": "http://localhost:3001", "Content-Type": "text/plain;charset=UTF-8"})
    assert urllib.request.urlopen(request, timeout=5).status == 200
    assert played == ["Hi Josh, how are you?"]


def test_the_tab_giving_way_is_passed_on(served):
    seen = []
    served.on_give_way = seen.append
    for text in ("[bot] someone started talking — pausing", "[bot] they kept talking — giving the line up",
                 "[bot] context: Josh is speaking right now."):
        request = urllib.request.Request(
            "http://127.0.0.1:8793/log", data=text.encode(), method="POST",
            headers={"Origin": "http://localhost:3001", "Content-Type": "text/plain;charset=UTF-8"})
        assert urllib.request.urlopen(request, timeout=5).status == 200
    assert seen == ["paused", "cut off"]


def test_the_tab_is_told_which_lines_are_withdrawn(served):
    served.detect_speech = lambda pcm: None
    assert served.next_speech(0) is None  # a tab is there
    assert served.say("Sorry about that.")
    served.withdraw()
    assert json.loads(send_hear([0] * 4000).read()) == {"withdrawn": 1, "voice": "Puck", "hums": 0, "elevenLabs": False, "face": False}
    assert served.next_speech(0.3) is None  # and it's never handed over
    assert served.say("A newer one.")
    assert json.loads(get_speech(served))["text"] == "A newer one."


def test_call_audio_says_who_the_call_shows_speaking(served):
    shown = []
    served.on_call = lambda pcm, speech, names, *_: shown.append(names) or speech
    served.detect_speech = lambda pcm: None
    for query in ("", "?speaking=%5B%5D", "?speaking=%5B%22Josh%20%26%20Co%22%5D", "?speaking=1"):
        urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8793/hear" + query, data=bytes(800), method="POST",
            headers={"Origin": "http://localhost:3001"}), timeout=5)
    assert shown == [None, frozenset(), frozenset({"Josh & Co"}), None]


def test_call_audio_says_when_it_is_only_people_behind_someone(served):
    told = []
    served.on_call = lambda pcm, speech, names, levels, behind: told.append(behind) or speech
    served.detect_speech = lambda pcm: None
    for query in ("", "?behind=true", "?speaking=%5B%5D&behind=true", "?behind=no"):
        urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8793/hear" + query, data=bytes(800), method="POST",
            headers={"Origin": "http://localhost:3001"}), timeout=5)
    assert told == [False, True, True, False]


def test_what_is_typed_in_the_chat_arrives(served):
    typed = []
    served.on_chat = lambda *said: typed.append(said)
    urllib.request.urlopen(urllib.request.Request(
        "http://127.0.0.1:8793/chat", data=json.dumps({"name": "Jamal", "text": "Hi 👋", "id": "m1", "earlier": ["Yo"]}).encode(), method="POST",
        headers={"Origin": "http://localhost:3001"}), timeout=5)
    assert typed == [("Jamal", "Hi 👋", "m1", ["Yo"])]


def test_a_picture_in_the_chat_comes_back_in_words(served):
    typed = []
    served.on_chat = lambda *said, **more: typed.append((said, more)) or ("A red bus." if more else None)
    for image, answer in (("https://azcdn.convose.com/a", {"shows": "A red bus."}), (None, None)):
        with urllib.request.urlopen(urllib.request.Request(
                "http://127.0.0.1:8793/chat", data=json.dumps({"name": "Sam", "text": "look", "id": "m1", "image": image}).encode(),
                method="POST", headers={"Origin": "http://localhost:3001"}), timeout=5) as response:
            body = response.read()
        assert (json.loads(body) if body else None) == answer
    assert typed == [(("Sam", "look", "m1", []), {"image": "https://azcdn.convose.com/a"}), (("Sam", "look", "m1", []), {})]


def test_a_groups_chat_is_told_from_a_private_one(served):
    asked = []
    served.on_direct = lambda *said, **more: asked.append(more) or {"text": "Hi"}
    for group in (True, None):
        urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8793/direct", data=json.dumps({"name": "Book club", "messages": [{"text": "hey"}], "group": group}).encode(),
            method="POST", headers={"Origin": "http://localhost:3001"}), timeout=5)
    assert asked == [{"group": True}, {"group": False}]


def test_a_removal_outlives_a_withdrawn_reply(voice_with_tab):
    assert voice_with_tab.remove("Sam", "an ad", "m1", True)
    voice_with_tab.work.join()
    voice_with_tab.withdraw()
    item = json.loads(voice_with_tab.next_speech(5))
    assert [item[k] for k in ("kind", "to", "text", "typed", "wipe")] == ["remove", "Sam", "an ad", "m1", True]


def test_a_level_for_someones_profile_outlives_a_withdrawn_reply(voice_with_tab):
    assert voice_with_tab.rate_english("Ann", 3)
    voice_with_tab.work.join()
    voice_with_tab.withdraw()
    item = json.loads(voice_with_tab.next_speech(5))
    assert (item["kind"], item["to"], item["text"], item["pcm"]) == ("level", "Ann", "3", None)


def test_a_gap_before_it_turns_to_someone():
    text = "The team will read it. Sarah, want to chat? It is e.g. fun. Really."
    assert mv.TURN_TO.split(text) == ["The team will read it.", "Sarah, want to chat? It is e.g. fun. Really."]
    quiet, loud = np.zeros(12000, np.float32), np.full(2400, 0.5, np.float32)
    joined = mv.with_gap(np.concatenate([loud, quiet]), np.concatenate([quiet, loud]))
    silent = np.count_nonzero(joined == 0) / mv.KOKORO_RATE
    assert abs(silent - mv.TURN_GAP) < 0.01


def test_a_message_to_someone_outlives_a_withdrawn_reply(voice_with_tab):
    assert voice_with_tab.message("Josh", "B2 mistake")
    voice_with_tab.work.join()
    voice_with_tab.withdraw()
    item = json.loads(voice_with_tab.next_speech(5))
    assert (item["kind"], item["to"], item["text"], item["pcm"]) == ("message", "Josh", "B2 mistake", None)


def test_a_comma_is_heard():
    from types import SimpleNamespace as Token
    loud, dip = np.full(12000, 0.5, np.float32), np.full(480, 0.05, np.float32)
    audio = np.concatenate([loud, dip, loud])  # "be, Josh", with hardly a dip at 0.5 s
    tokens = [Token(text="be", start_ts=0.0), Token(text=",", start_ts=0.48), Token(text="Josh", start_ts=0.55)]
    spoken = mv.with_comma_gaps(audio, tokens)
    assert len(spoken) - len(audio) == int(mv.COMMA_GAP * mv.KOKORO_RATE)
    silent = np.flatnonzero(spoken == 0)
    assert 11900 <= silent[0] and silent[-1] <= 12600 + int(mv.COMMA_GAP * mv.KOKORO_RATE)
    assert len(mv.with_comma_gaps(audio, tokens[:1])) == len(audio)


def test_a_name_in_capitals_is_said_as_a_name():
    assert mv.speakable("Hi MOHAMMED, welcome.") == "Hi Mohammed, welcome."
    assert mv.speakable("Hi SARA.") == "Hi Sara."
    for initials in ("Hi AJ.", "Hi AJK.", "It uses HTTPS.", "The IELTS exam."):
        assert mv.speakable(initials) == initials


def test_a_private_message_is_answered_in_the_same_request(served):
    def write(messages):
        return urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8793/direct", data=json.dumps({"name": "Sam", "messages": messages}).encode(),
            method="POST", headers={"Origin": "http://localhost:3012"}), timeout=5)

    assert write([{"me": False, "text": "hi"}]).status == 204  # ClaudeBot isn't there
    served.on_direct = lambda name, messages, call, chat, invite, group: (
        {"text": f"Hi {name}, {messages[-1]['text']}!"} if len(messages) == 1 else None)
    assert json.loads(write([{"me": False, "text": "hi"}]).read()) == {"text": "Hi Sam, hi!"}
    assert write([{"me": False, "text": "hi"}] * 2).status == 204


def test_the_tab_asks_for_someones_level_in_a_request_of_its_own(served):
    def ask():
        return urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8793/direct", data=json.dumps({"chat": "a-b", "judge": True}).encode(),
            method="POST", headers={"Origin": "http://localhost:3012"}), timeout=5)

    assert ask().status == 204
    served.on_direct_level = lambda chat: {"text": f"B1 in {chat}", "points": 2}
    assert json.loads(ask().read()) == {"text": "B1 in a-b", "points": 2}


def test_a_group_waits_for_the_tab_and_is_handed_over_once(tmp_path, clock, monkeypatch):
    voice = mv.Voice(synthesize=fake_synthesize, clock=clock, settings=tmp_path / "c.json")
    monkeypatch.setattr(mv.group_icon, "pick", lambda last: ("sheet-01/05.png", b"png"))
    voice.open_group()  # no tab yet
    clock.advance(60)
    assert voice.next_speech(5, alive=lambda: False) is None  # a page that's gone doesn't use it up
    item = json.loads(voice.next_speech(5))
    assert [item[k] for k in ("kind", "text", "icon")] == ["group", "English group", "cG5n"]
    assert voice.next_speech(0.1) is None  # a reload opens no second one
    assert voice.saved()["icon"] == "sheet-01/05.png"
    voice.open_group()
    clock.advance(mv.GROUP_WAIT + 1)
    assert voice.next_speech(0.1) is None  # a tab opened much later doesn't either


def test_with_auto_groups_off_none_is_opened_and_the_choice_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr(mv.group_icon, "pick", lambda last: None)
    voice = mv.Voice(settings=tmp_path / "c.json")
    assert voice.auto_groups  # on until it's turned off
    voice.open_group()
    voice.set_auto_groups(False)
    assert voice.next_speech(0.1) is None  # also one the tab hasn't opened yet
    voice.open_group()  # put in the call for users
    voice.open_group(bye="Bye!")  # people don't need it any more
    assert voice.next_speech(0.1) is None
    voice.open_group(asked=True)  # someone calls it
    assert json.loads(voice.next_speech(5))["kind"] == "group"
    voice = mv.Voice(settings=tmp_path / "c.json")
    assert not voice.auto_groups
    voice.set_auto_groups(True)
    voice.open_group()
    assert json.loads(voice.next_speech(5))["kind"] == "group"


def test_a_group_waits_for_the_page_when_the_dev_server_is_starting(served, monkeypatch):
    # 2026-12-24 18:48: it was opened, then the page reloaded and dropped its call.
    monkeypatch.setattr(mv.group_icon, "pick", lambda last: None)
    served.open_group(after_load=True)
    assert served.next_speech(0.1) is None
    urllib.request.urlopen(urllib.request.Request(
        "http://127.0.0.1:8793/log", data="[bot] ready — speaking for Claude".encode(), method="POST",
        headers={"Origin": "http://localhost:3012"}))
    assert json.loads(served.next_speech(5))["kind"] == "group"


def tell(path, data=b"[bot] ready"):
    request = urllib.request.Request("http://127.0.0.1:8793" + path, data=data, method="POST",
                                     headers={"Origin": "http://localhost:3012", "Content-Type": "text/plain"})
    return json.loads(urllib.request.urlopen(request, timeout=5).read())


@pytest.mark.parametrize("path, data", [("/log", b"[bot] ready"), ("/hear", bytes(3200))])
def test_the_tab_is_told_when_elevenlabs_is_to_talk(served, path, data):
    def told():
        return tell(path, data)["elevenLabs"]

    assert not told()
    served.in_call = True
    assert not told()  # Puck talks
    served.set_voice("ElevenLabs")
    assert told()
    served.in_call = False
    assert not told()


@pytest.mark.parametrize("path, data", [("/log", b"[bot] ready"), ("/hear", bytes(3200))])
def test_the_tab_is_told_whether_to_show_its_face_and_the_choice_is_remembered(served, path, data):
    assert tell(path, data)["face"] is False  # until it's turned on
    served.set_face(True)
    assert tell(path, data)["face"] is True
    assert mv.Voice(settings=served.settings).face
    served.set_face(False)
    assert tell(path, data)["face"] is False


def test_with_elevenlabs_no_speech_is_made_but_posts_go_out(voice_with_tab):
    made = []
    voice_with_tab.synthesize = lambda text, v: made.append(text) or b"pcm"
    voice_with_tab.set_voice("ElevenLabs")
    voice_with_tab.say("Hi.")
    voice_with_tab.warm()
    voice_with_tab.post("Topic: Tea?")
    assert json.loads(get_speech(voice_with_tab))["kind"] == "post" and made == []


def test_a_line_not_yet_spoken_is_dropped_when_another_voice_is_chosen(voice_with_tab):
    voice_with_tab.say("Hi.")
    voice_with_tab.work.join()
    voice_with_tab.set_voice("ElevenLabs")
    assert voice_with_tab.next_speech(0) is None


def test_the_menu_says_what_powers_each_voice():
    assert [mv.powered_by(name) for name in mv.CHOICES] == [
        "ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat",
        "Puck voice · Claude decides what to say and does the chat (spoken by Kokoro on this Mac)",
        "Heart voice · Claude decides what to say and does the chat (spoken by Kokoro on this Mac)"]


def test_how_loud_each_person_is_comes_with_the_audio():
    assert mv.levels_in("speaking=%5B%5D&levels=%7B%22Ann%22%3A0.2%7D") == {"Ann": 0.2}
    for query in ("speaking=%5B%5D", "levels=no", "levels=%5B1%5D", "levels=%7B%22Ann%22%3A%22x%22%7D"):
        assert mv.levels_in(query) is None


@pytest.mark.parametrize("asked, hook", [("invited", "on_invited"), ("called", "on_called")])
def test_the_tab_asks_whether_it_may_go_where_it_is_invited_and_open_a_group_for_who_calls(served, asked, hook):
    def ask():
        return urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8793/direct", data=json.dumps({asked: True}).encode(),
            method="POST", headers={"Origin": "http://localhost:3012"}), timeout=5)

    assert ask().status == 204
    setattr(served, hook, lambda: False)
    assert ask().status == 204
    setattr(served, hook, lambda: True)
    assert json.loads(ask().read()) == {"go": True}


def test_the_call_it_was_invited_to_or_opened_is_a_new_one(served):
    moves = []
    served.on_moved = lambda: moves.append(1)
    for line in (mv.MOVED + ": English group", mv.INVITED + ": Chess", mv.OPENED + ": English group", "[bot] couldn't join Chess"):
        urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:8793/log", data=line.encode(), method="POST",
            headers={"Origin": "http://localhost:3012"}), timeout=5)
    assert len(moves) == 3


def test_the_web_app_asks_about_a_flashcard(served):
    served.on_cards = lambda asked: {"audio": "bXAz"} if asked.get("say") else None

    def ask(body, origin="http://localhost:3000"):
        request = urllib.request.Request("http://127.0.0.1:8793/cards", data=json.dumps(body).encode(), headers={"Origin": origin})
        with urllib.request.urlopen(request, timeout=5) as answer:
            return answer.status, answer.read(), answer.headers.get("Access-Control-Allow-Origin")

    assert ask({"say": "Hi"}) == (200, b'{"audio": "bXAz"}', "http://localhost:3000")
    assert ask({"audio": ""})[0] == 204
    with pytest.raises(urllib.error.HTTPError):
        ask({"say": "Hi"}, "https://example.com")


def test_a_private_chats_picture_and_greeting(served):
    def ask(path, body):
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:8793/{path}", data=json.dumps(body).encode(),
                                                           headers={"Origin": "http://localhost:3000"}), timeout=5) as answer:
            return json.loads(answer.read() or b"null")

    greeting = {"greet": {"person": "p", "name": "Sam", "messages": []}}
    assert ask("direct", {"draw": "a cat", "chat": "a-b"}) is None and ask("cards", greeting) is None
    served.on_drawing = lambda of, chat: {"svg": f"{of} in {chat}"}
    served.on_greet = lambda asked: {"text": f"Hi {asked['name']}!"}
    assert ask("direct", {"draw": "a cat", "chat": "a-b"}) == {"svg": "a cat in a-b"}
    assert ask("cards", greeting) == {"text": "Hi Sam!"}
