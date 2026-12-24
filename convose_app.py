"""Opens Claude agent chats in the Convose desktop app, when it's running.

The app (convose-web, public/agentRequests.js) listens on a socket in its own
folder that only this Mac user can reach: one JSON line in, one back.
"""
import json
import socket
from pathlib import Path

SOCKET = Path.home() / "Library/Application Support/convose-web/agent-chats.sock"
TIMEOUT = 5  # seconds; the app gives up on its own window sooner


def open_agent_chat(title: str, cwd: str, command: str, path: Path = SOCKET) -> bool:
    """Run `command` in a new agent chat in the folder `cwd`. False if there is
    none: the app is closed, too old to be asked, or nobody is signed in."""
    try:
        with socket.socket(socket.AF_UNIX) as app:
            app.settimeout(TIMEOUT)
            app.connect(str(path))
            app.sendall(json.dumps({"title": title, "cwd": cwd, "command": command}).encode() + b"\n")
            return json.loads(app.makefile().readline()).get("ok") is True
    except (OSError, ValueError, AttributeError):
        return False
