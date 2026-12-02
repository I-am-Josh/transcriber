import subprocess
import sys
import time

import numpy as np
import pytest

import system_audio
from system_audio import SystemAudio


@pytest.fixture(autouse=True)
def fast_restart(monkeypatch):
    monkeypatch.setattr(system_audio, "RESTART_AFTER", 0.2)


def fake(code):
    return [sys.executable, "-c", "import sys, time, numpy as np\n" + code]


def wait_for(condition, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


class Recorder:
    def __init__(self):
        self.chunks = []
        self.problems = []

    def on_audio(self, samples, when):
        assert samples.dtype == np.float32
        self.chunks.append(samples)

    def on_problem(self, text):
        self.problems.append(text)

    def samples(self):
        return np.concatenate(self.chunks) if self.chunks else np.zeros(0, np.float32)


def run(command):
    rec = Recorder()
    audio = SystemAudio(rec.on_audio, rec.on_problem, command=command)
    return rec, audio


def test_reads_samples():
    rec, audio = run(fake(
        "sys.stdout.buffer.write(np.ones(3200, '<f4').tobytes())\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(30)\n"))
    audio.start()
    try:
        assert wait_for(lambda: len(rec.samples()) >= 3200, 2)
    finally:
        audio.stop()
    got = rec.samples()
    assert len(got) == 3200
    assert (got == 1.0).all()


def test_restarts_after_exit():
    rec, audio = run(fake(
        "sys.stdout.buffer.write(np.ones(1600, '<f4').tobytes())\n"
        "sys.exit(3)\n"))
    audio.start()
    try:
        assert wait_for(lambda: len(rec.chunks) >= 2, 2.5)
    finally:
        audio.stop()
    assert rec.problems == []


def test_reports_setup_failure_once():
    rec, audio = run(fake(
        "print('system-audio-tap: tap failed (-1)', file=sys.stderr)\n"
        "sys.exit(2)\n"))
    audio.start()
    try:
        time.sleep(0.9)  # long enough for several restarts
    finally:
        audio.stop()
    assert rec.problems == ["system-audio-tap: tap failed (-1)"]


def test_missing_helper():
    rec, audio = run(["/nonexistent/system-audio-tap"])
    audio.start()
    try:
        assert wait_for(lambda: rec.problems, 2)
        time.sleep(0.6)
    finally:
        audio.stop()
    assert rec.problems == ["The meeting notes helper is missing. Run ./build_app.sh."]


def test_stop_ends_process():
    rec, audio = run(fake("time.sleep(60)\n"))
    audio.start()
    assert wait_for(lambda: audio._proc is not None, 2)
    proc = audio._proc
    begin = time.time()
    audio.stop()
    assert time.time() - begin < 2
    assert proc.poll() is not None


def test_stop_kills_helper_that_ignores_sigterm():
    rec, audio = run(fake(
        "import signal\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "print('up', file=sys.stderr, flush=True)\n"
        "time.sleep(60)\n"))
    audio.start()
    assert wait_for(lambda: audio._proc is not None, 2)
    time.sleep(0.3)  # let the child install its handler
    proc = audio._proc
    begin = time.time()
    audio.stop()
    assert time.time() - begin < 2.5
    assert proc.poll() is not None


def test_stray_bytes_do_not_leak_into_next_run(tmp_path):
    marker = tmp_path / "ran"
    rec, audio = run(fake(
        f"import os\n"
        f"m = {str(marker)!r}\n"
        f"if os.path.exists(m):\n"
        f"    sys.stdout.buffer.write(np.ones(3200, '<f4').tobytes())\n"
        f"    sys.stdout.buffer.flush()\n"
        f"    time.sleep(30)\n"
        f"open(m, 'w').close()\n"
        f"sys.stdout.buffer.write(np.full(1600, 0.5, '<f4').tobytes() + b'\\x00\\x00')\n"
        f"sys.exit(3)\n"))
    audio.start()
    try:
        assert wait_for(lambda: len(rec.samples()) >= 1600 + 3200, 3)
    finally:
        audio.stop()
    got = rec.samples()
    assert len(got) == 1600 + 3200
    assert (got[:1600] == 0.5).all()
    assert (got[1600:] == 1.0).all()


def test_reports_crash_once():
    rec, audio = run(fake(
        "import os, signal\n"
        "sys.stdout.buffer.write(np.ones(1600, '<f4').tobytes())\n"
        "sys.stdout.buffer.flush()\n"
        "os.kill(os.getpid(), signal.SIGSEGV)\n"))
    audio.start()
    try:
        assert wait_for(lambda: rec.problems, 3)
        assert wait_for(lambda: len(rec.chunks) >= 3, 3)  # still trying
    finally:
        audio.stop()
    assert rec.problems == [system_audio.LOST]


def test_reports_unexpected_exit_code_once():
    rec, audio = run(fake("sys.exit(1)\n"))
    audio.start()
    try:
        assert wait_for(lambda: rec.problems, 3)
        time.sleep(0.6)
    finally:
        audio.stop()
    assert rec.problems == [system_audio.LOST]


def test_reports_endless_quick_restarts_once():
    # Exit 3 is a normal restart (the output device changed), but not over and over.
    rec, audio = run(fake("sys.exit(3)\n"))
    audio.start()
    try:
        assert wait_for(lambda: rec.problems, 6)
        time.sleep(0.6)
    finally:
        audio.stop()
    assert rec.problems == [system_audio.LOST]


def test_restarts_after_long_runs_are_fine(monkeypatch):
    monkeypatch.setattr(system_audio, "SHORT_RUN", 0.0)  # every run counts as long
    rec, audio = run(fake("sys.exit(3)\n"))
    audio.start()
    try:
        time.sleep(2.5)
    finally:
        audio.stop()
    assert rec.problems == []


def test_helper_messages_go_to_the_log(capsys):
    rec, audio = run(fake(
        "print('system-audio-tap: the tap is 48000.0 Hz but its device runs at 44100.0 Hz', file=sys.stderr, flush=True)\n"
        "time.sleep(30)\n"))
    audio.start()
    try:
        assert wait_for(lambda: "44100.0 Hz" in capsys.readouterr().err, 3)
    finally:
        audio.stop()
    assert rec.problems == []  # a note for the log, not a problem to show
