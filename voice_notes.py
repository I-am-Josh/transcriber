"""Voice messages people send on Convose, as sound for Transcriber to write down."""
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

import pictures

RATE = 16000  # what the speech model takes
LONGEST = 180  # seconds listened to; Convose stops recording after 60
SHORTEST = 0.3
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def fetch(url, open_url=None) -> np.ndarray | None:
    """The sound of a voice message, or None when it can't be had."""
    found = pictures.download(url, **({"open_url": open_url} if open_url else {}))
    heard = None if found is None else sound(found[1])
    if found is not None and heard is None:
        print(f"[voice message] can't be played: {url[:200]}", flush=True)
    return heard


def sound(recording: bytes) -> np.ndarray | None:
    """A recording, as a phone or a browser made it, for the speech model. None when there's nothing in it to hear."""
    with tempfile.TemporaryDirectory() as folder:
        note, wav = Path(folder, "note"), Path(folder, "sound.wav")
        note.write_bytes(recording)
        # macOS reads what phones send, not what browsers record (WebM).
        for command in (["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", note, wav],
                        [FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-protocol_whitelist", "file", "-i", note,
                         "-ac", "1", "-ar", str(RATE), "-t", str(LONGEST), "-c:a", "pcm_s16le", wav]):
            try:
                subprocess.run(command, check=True, capture_output=True, timeout=20)
                with wave.open(str(wav)) as file:
                    audio = np.frombuffer(file.readframes(LONGEST * RATE), np.int16).astype(np.float32) / 32768
            except (OSError, EOFError, subprocess.SubprocessError, wave.Error):
                continue
            return audio if len(audio) >= SHORTEST * RATE else None
    return None
