"""Runs the helper that records what the Mac plays, and keeps it running."""

import pathlib
import subprocess
import sys
import threading
import time
from typing import Callable

import numpy as np

HELPER = pathlib.Path(__file__).with_name("build") / "system-audio-tap"
RESTART_AFTER = 2.0  # seconds to wait before starting the helper again

MISSING = "The meeting notes helper is missing. Run ./build_app.sh."
# The helper crashed (or keeps quitting at once): the other side may be going
# unheard, and the silence check can't tell if it heard them earlier.
LOST = "Lost the other side of the call; still trying."
SHORT_RUN = 5.0  # seconds: a run shorter than this didn't really get going
SHORT_RUNS_BEFORE_WARNING = 5  # in a row
READ_BYTES = 1600 * 4  # 100 ms of 16 kHz float32
SAMPLE_BYTES = 4


class SystemAudio:
    """Streams the Mac's output audio to on_audio, restarting the helper.

    on_audio and on_problem are called from the reader thread.
    """

    def __init__(
        self,
        on_audio: Callable[[np.ndarray, float], None],
        on_problem: Callable[[str], None],
        command: list[str] | None = None,
    ):
        self._on_audio = on_audio
        self._on_problem = on_problem
        self._command = command
        self._stopping = threading.Event()
        self._lock = threading.Lock()  # guards _proc against stop() racing a spawn
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._reported: set[str] = set()

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stopping.set()
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                # A stuck helper must not hang the app.
                proc.kill()
                proc.wait()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def _report(self, text: str):
        if text not in self._reported:
            self._reported.add(text)
            self._on_problem(text)

    def _run(self):
        short_runs = 0
        while not self._stopping.is_set():
            began = time.monotonic()
            code = self._run_once()
            if code is not None and code != 2 and not self._stopping.is_set():
                # 0 = told to stop, 3 = the output device changed: normal,
                # unless it keeps happening the moment it starts.
                short_runs = short_runs + 1 if time.monotonic() - began < SHORT_RUN else 0
                if code not in (0, 3) or short_runs >= SHORT_RUNS_BEFORE_WARNING:
                    self._report(LOST)
            # Event.wait returns early on stop(), so stopping never waits out the delay.
            self._stopping.wait(RESTART_AFTER)

    def _run_once(self) -> int | None:
        """Run the helper until it exits; its exit code (negative for a
        signal), or None if it never started."""
        command = self._command or [str(HELPER)]
        if self._command is None and not HELPER.exists():
            self._report(MISSING)
            return
        with self._lock:
            if self._stopping.is_set():
                return
            try:
                # bufsize=0 so read() returns what has arrived instead of
                # waiting for a full block; audio would otherwise lag.
                proc = subprocess.Popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    bufsize=0,
                )
            except OSError:
                self._report(MISSING)
                return
            self._proc = proc

        # Read stderr on its own thread so a chatty helper can't fill the pipe
        # and stall. What it says goes to the app's log too.
        last_line = [""]

        def read_stderr():
            for line in proc.stderr:
                text = line.decode("utf-8", "replace").strip()
                if text:
                    last_line[0] = text
                    print(text, file=sys.stderr, flush=True)

        stderr_thread = threading.Thread(target=read_stderr, daemon=True)
        stderr_thread.start()

        # The stream can end mid-sample. Keep the partial sample only within
        # this process; carrying it into the next one would misalign every
        # later sample.
        pending = b""
        while True:
            data = proc.stdout.read(READ_BYTES)
            if not data:
                break
            pending += data
            usable = len(pending) - len(pending) % SAMPLE_BYTES
            if usable:
                samples = np.frombuffer(pending[:usable], dtype="<f4").astype(np.float32)
                pending = pending[usable:]
                if not self._stopping.is_set():
                    self._on_audio(samples, time.time())

        proc.wait()
        stderr_thread.join(timeout=1)
        proc.stdout.close()
        proc.stderr.close()
        if proc.returncode == 2 and not self._stopping.is_set():
            self._report(last_line[0] or "system-audio-tap: setup failed (2)")
        return proc.returncode
