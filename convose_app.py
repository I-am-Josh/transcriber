"""Opens Claude chats in Convose Terminal (~/Desktop/convose-terminal), starting
it if it isn't open.

The app listens on a socket that only this Mac user can reach: one JSON line
in, one back.
"""
import json
import socket
import subprocess
import time
from pathlib import Path

SOCKET = Path.home() / "Library/Application Support/Convose Terminal/tasks.sock"
START_WAIT = 15  # seconds for the app to start listening
TIMEOUT = 15  # seconds for its answer; a page that is still loading comes first


def start_app() -> None:
    """Bring the app to the front, opening it if needed (then without its usual
    empty chat)."""
    subprocess.run(["/usr/bin/open", "-b", "com.convose.agent-terminal", "--args", "--for-task"],
                   check=True, capture_output=True, timeout=START_WAIT)


def open_agent_chat(title: str, cwd: str, command: str, path: Path = SOCKET, start=start_app,
                    wait: float = START_WAIT) -> bool:
    """Run `command` in a new Claude chat in the folder `cwd`. False if there is
    none: the app isn't installed, or its page is full of chats."""
    try:
        start()
        give_up = time.monotonic() + wait
        while True:
            with socket.socket(socket.AF_UNIX) as app:
                app.settimeout(TIMEOUT)
                try:
                    app.connect(str(path))
                except OSError:
                    if time.monotonic() >= give_up:
                        return False
                    time.sleep(0.2)
                    continue
                app.sendall(json.dumps({"title": title, "cwd": cwd, "command": command}).encode() + b"\n")
                return json.loads(app.makefile().readline()).get("ok") is True
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False
