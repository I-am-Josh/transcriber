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
    if found is None:
        return None
    with tempfile.TemporaryDirectory() as folder:
        note, sound = Path(folder, "note"), Path(folder, "sound.wav")
        note.write_bytes(found[1])
        # macOS reads what phones send, not what browsers record (WebM).
        for command in (["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", note, sound],
                        [FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-protocol_whitelist", "file", "-i", note,
                         "-ac", "1", "-ar", str(RATE), "-t", str(LONGEST), "-c:a", "pcm_s16le", sound]):
            try:
                subprocess.run(command, check=True, capture_output=True, timeout=20)
                with wave.open(str(sound)) as file:
                    audio = np.frombuffer(file.readframes(LONGEST * RATE), np.int16).astype(np.float32) / 32768
            except (OSError, EOFError, subprocess.SubprocessError, wave.Error):
                continue
            return audio if len(audio) >= SHORTEST * RATE else None
    print(f"[voice message] can't be played: {url[:200]}", flush=True)
    return None
