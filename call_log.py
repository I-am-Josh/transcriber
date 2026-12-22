"""A private running record of every call, so Claude (in a terminal session)
can read what was said when Josh refers to a recent call: one file a day in
~/Library/Logs/Transcriber-calls, kept for KEEP_DAYS. Meeting notes and the
call ClaudeBot both write here, whether or not the notes are saved."""
import threading
import time
from datetime import datetime
from pathlib import Path

FOLDER = Path.home() / "Library" / "Logs" / "Transcriber-calls"
KEEP_DAYS = 14

_lock = threading.Lock()


def write(source: str, speaker: str, text: str, at: float | None = None, folder: Path | None = None) -> None:
    """`source`: "notes" (meeting notes) or "call" (the call ClaudeBot). Never raises."""
    when = datetime.fromtimestamp(time.time() if at is None else at)
    folder = FOLDER if folder is None else folder
    try:
        with _lock:
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / f"{when:%Y-%m-%d}.txt", "a", encoding="utf-8") as f:
                f.write(f"[{when:%H:%M:%S}] {source:5} {speaker}: {text}\n")
    except OSError:
        pass


def prune(folder: Path | None = None, now: float | None = None) -> None:
    """Delete days older than KEEP_DAYS."""
    folder = FOLDER if folder is None else folder
    cutoff = (time.time() if now is None else now) - KEEP_DAYS * 86400
    for path in [*folder.glob("*.txt"), *folder.glob("*.jsonl")]:
        try:
            if datetime.strptime(path.stem[:10], "%Y-%m-%d").timestamp() < cutoff:
                path.unlink()
        except (ValueError, OSError):
            pass
