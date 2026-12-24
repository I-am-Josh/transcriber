"""Asking the Convose Terminal app for a Claude chat, over its socket."""
import json
import socket
import tempfile
import threading
import time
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
    assert convose_app.open_agent_chat("Fix it", "/x", "echo hi", path=path, start=lambda: None)
    assert got == [{"title": "Fix it", "cwd": "/x", "command": "echo hi"}]


def test_false_when_the_app_says_no_or_hangs_up_or_isnt_there(tmp_path):
    for reply in (b'{"ok": false}\n', b"", b"what?\n"):
        path, _ = app(reply)
        assert not convose_app.open_agent_chat("t", "/x", "c", path=path, start=lambda: None)
    assert not convose_app.open_agent_chat("t", "/x", "c", path=tmp_path / "none", start=lambda: None, wait=0.3)


def test_waits_for_the_app_to_start():
    folder = Path(tempfile.mkdtemp(dir="/tmp"))

    def start():
        def later():
            time.sleep(0.4)
            app(b'{"ok": true}\n')[0].rename(folder / "s")
        threading.Thread(target=later, daemon=True).start()
    assert convose_app.open_agent_chat("t", "/x", "c", path=folder / "s", start=start, wait=5)


def test_false_when_the_app_isnt_installed(tmp_path):
    def start():
        raise OSError
    assert not convose_app.open_agent_chat("t", "/x", "c", path=tmp_path / "s", start=start, wait=5)
