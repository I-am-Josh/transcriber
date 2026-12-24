"""Asking the Convose desktop app for a Claude agent chat, over its socket."""
import json
import socket
import tempfile
import threading
from pathlib import Path

import convose_app


def app(reply):
    """A stand-in for the app: answers one request with `reply`."""
    path = Path(tempfile.mkdtemp(dir="/tmp")) / "s"  # a socket's path can't be long
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    server.listen()
    got = []

    def serve():
        connection, _ = server.accept()
        with connection:
            got.append(json.loads(connection.makefile().readline()))
            connection.sendall(reply)
    threading.Thread(target=serve, daemon=True).start()
    return path, got


def test_asks_for_a_chat_in_the_folder():
    path, got = app(b'{"ok": true}\n')
    assert convose_app.open_agent_chat("Fix it", "/x", "echo hi", path=path)
    assert got == [{"title": "Fix it", "cwd": "/x", "command": "echo hi"}]


def test_false_when_the_app_says_no_or_hangs_up_or_isnt_there(tmp_path):
    for reply in (b'{"ok": false}\n', b"", b"what?\n"):
        path, _ = app(reply)
        assert not convose_app.open_agent_chat("t", "/x", "c", path=path)
    assert not convose_app.open_agent_chat("t", "/x", "c", path=tmp_path / "none")
