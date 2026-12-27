import io
import subprocess
import wave

import numpy as np
import pytest

import voice_notes

URL = "https://cdn.convose.com/abc"


def opened(data, asked=None):
    def open_url(request, timeout):
        if asked is not None:
            asked.append(request.full_url)
        answer = io.BytesIO(data)
        answer.headers = {"Content-Type": "audio/mp4"}
        return answer
    return open_url


@pytest.fixture(scope="module")
def note(tmp_path_factory):
    """Two seconds of a tone, as the phone sends a voice message."""
    folder = tmp_path_factory.mktemp("note")
    with wave.open(str(folder / "a.wav"), "wb") as file:
        file.setnchannels(1), file.setsampwidth(2), file.setframerate(48000)
        file.writeframes((np.sin(np.arange(96000) * 0.05) * 9000).astype(np.int16).tobytes())
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", folder / "a.wav", folder / "a.m4a"], check=True)
    return (folder / "a.m4a").read_bytes()


def test_a_voice_message_becomes_sound_to_listen_to(note):
    audio = voice_notes.fetch(URL, opened(note))
    assert audio.dtype == np.float32 and 1.9 < len(audio) / 16000 < 2.2 and 0.2 < np.abs(audio).max() < 0.4


def test_nothing_comes_from_elsewhere_or_of_what_is_no_sound(note):
    asked = []
    assert voice_notes.fetch("https://evil.test/a", opened(note, asked)) is None and asked == []
    assert voice_notes.fetch(URL, opened(b"not sound")) is None
