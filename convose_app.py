"""Opens Claude chats in Convose Terminal (~/Desktop/convose-terminal), starting
it if it isn't open: what's said while holding Fn and Control goes to one.

The app listens on a socket that only this Mac user can reach: one JSON line
in, one back.
"""
import json
import os
import re
import shlex
import socket
import subprocess
import tempfile
import time
from pathlib import Path

DESKTOP = Path.home() / "Desktop"
SOCKET = Path.home() / "Library/Application Support/Convose Terminal/tasks.sock"
START_WAIT = 15  # seconds for the app to start listening
TIMEOUT = 15  # seconds for its answer; a page that is still loading comes first

# How Josh names his projects, as the transcription hears them. In this order: a
# name is taken out once found, so "convose web next" isn't also "convose web".
PROJECTS = [
    (r"convo\W?s\w* terminal( app)?", "convose-terminal"),
    (r"(convo\W?s\w* )?web ?ne\w+", "convose-web-next"),
    (r"old (convose )?web( ?app)?", "convose-web"),
    (r"(convo\W?s\w* )?web ?app|convo\W?s\w* web", "convose-web-next"),
    (r"(convo\W?s\w* )?mobile( app| latest)", "convose-mobile-latest"),
    (r"convo\W?s\w* native", "convose-native"),
    (r"(convo\W?s\w* )?animations", "convose-animations"),
    (r"meta ads", "meta-ads"),
    (r"transcriber", "transcriber"),
]


def folder_for(said: str, desktop: Path = DESKTOP) -> Path:
    """The project a request names, to start in; the Desktop if that's none,
    or more than one. Claude can still work anywhere."""
    text, found = said.lower(), set()
    for name, folder in PROJECTS:
        text, times = re.subn(rf"\b({name})\b", "|", text)
        if times:
            found.add(desktop / folder)
    if len(found) == 1 and (folder := found.pop()).is_dir():
        return folder
    return desktop


def ask_claude(said: str, **app) -> bool:
    """Start Claude on what Josh said, word for word, in a chat of its own. It
    opens minimized, and its strip shows the start of what he said.
    False if it couldn't be. The command is typed into a shell, which cuts a
    line off at 1024 bytes, so the words go through a file only he can read
    (macOS clears it away in time)."""
    try:
        handle, path = tempfile.mkstemp(prefix="to-claude-", suffix=".txt")
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(said)
    except OSError:
        return False
    return open_agent_chat(" ".join(said.split())[:200], str(folder_for(said)), f'claude -- "$(<{shlex.quote(path)})"', **app)


def start_app() -> None:
    """Bring the app to the front, opening it if needed (then without its usual
    empty chat)."""
    subprocess.run(["/usr/bin/open", "-b", "com.convose.agent-terminal", "--args", "--for-task"],
                   check=True, capture_output=True, timeout=START_WAIT)


def open_agent_chat(title: str, cwd: str, command: str, path: Path = SOCKET, start=start_app,
                    wait: float = START_WAIT) -> bool:
    """Run `command` in a new Claude chat in the folder `cwd`. False if there is
    none, as when the app isn't installed."""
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
