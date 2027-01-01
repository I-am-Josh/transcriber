"""convose-web-next's dev server, for ClaudeBot's voice tab: the meeting window's
dev server button starts and stops it, and inviting ClaudeBot starts it if
nothing is listening on its port. Only a server this app started is stopped.
"""
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

# The voice bot's own checkout (branch feat/claude-voice-bot), until that is in
# convose-web-next's dev branch.
FOLDER = Path.home() / "Desktop" / "convose-web-next-voice-bot"
PORT = 3012  # a login belongs to its port: changing this logs the bot account out
TAB = f"http://localhost:{PORT}/?bot=1"  # the voice bot's tab
LOG = Path.home() / "Library" / "Logs" / "Transcriber-devserver.log"
START_TIMEOUT = 180  # seconds for the port to start listening
STARTING = "starting dev server…"  # the note ensure() gives while it starts
TAB_RECONNECTS = 3  # seconds an open tab gets to find a server that just started
KILL_AFTER = 5  # seconds after SIGTERM before SIGKILL


def code() -> str | None:
    """The version of the voice tab's code: its last commit."""
    found = subprocess.run(["/usr/bin/git", "-C", str(FOLDER), "rev-parse", "HEAD"], capture_output=True, text=True)
    return found.stdout.strip() or None


def port_listens(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def tab_is_open(port: int) -> bool:
    """A browser tab is on the dev server: each keeps a connection to it open
    (for live reload)."""
    found = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:ESTABLISHED"],
                           capture_output=True, timeout=10)
    return bool(found.stdout.strip())


def open_tab(wait: float = 0) -> None:
    """Open the voice tab in the browser window used last, unless a tab is on
    the dev server already. Returns at once."""
    def work():
        time.sleep(wait)
        if not tab_is_open(PORT):
            subprocess.run(["/usr/bin/open", TAB])
    threading.Thread(target=work, daemon=True).start()


def _version(path: Path):
    return tuple(int(n) for n in re.findall(r"\d+", path.parent.parent.name))


def find_npm(home: Path | None = None) -> str | None:
    """Opened from Finder the app doesn't get your shell's PATH, so look
    where node's installers put npm too."""
    found = shutil.which("npm")
    if found:
        return found
    home = home or Path.home()
    nvm = sorted((home / ".nvm/versions/node").glob("*/bin/npm"), key=_version, reverse=True)
    for place in [*nvm, Path("/opt/homebrew/bin/npm"), Path("/usr/local/bin/npm")]:
        if place.exists():
            return str(place)
    return None


class DevServer:
    def __init__(self, folder=FOLDER, port=PORT, popen=subprocess.Popen, is_listening=None,
                 clock=time.time, find=find_npm, killpg=os.killpg, log=LOG, interval=1.0):
        self.folder = Path(folder)
        self.port = port
        self.popen = popen
        self.is_listening = is_listening or (lambda: port_listens(port))
        self.clock = clock
        self.find = find
        self.killpg = killpg
        self.log = Path(log)
        self.interval = interval
        self.lock = threading.Lock()
        self.proc = None  # only a server we started
        self.gone = threading.Event()  # stop() was called
        self.thread = None  # waits for the port
        self.reaper = None  # kills after SIGTERM if needed

    def ours(self) -> bool:
        """A server this app started is running (or starting)."""
        with self.lock:
            return self.proc is not None

    def ensure(self, status) -> None:
        """Start the server if nothing listens on the port; returns at once.
        `status(text)` is called from another thread: a note while it starts,
        None once it's up, or a problem."""
        with self.lock:
            if self.proc is not None:
                return
            if self.is_listening():
                return  # someone else's: left alone
            npm = self.find()
            if npm is None:
                status("npm not found, so the dev server can't start")
                return
            env = dict(os.environ, PORT=str(self.port), BROWSER="none")
            env["PATH"] = os.pathsep.join([str(Path(npm).parent), env.get("PATH", "")])
            self.log.parent.mkdir(parents=True, exist_ok=True)
            self.gone.clear()
            try:
                with open(self.log, "ab") as out:
                    self.proc = self.popen(
                        [npm, "run", "dev"], cwd=self.folder, env=env, stdout=out,
                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
                    )
            except OSError as error:
                print(f"[devserver] couldn't start: {error}", flush=True)
                status("dev server didn't start (see Transcriber-devserver.log)")
                return
            status(STARTING)
            self.thread = threading.Thread(target=self.wait, args=(self.proc, status), daemon=True)
            self.thread.start()

    def wait(self, proc, status):
        started = self.clock()
        while not self.gone.is_set() and self.proc is proc:  # not stopped, or replaced
            if proc.poll() is not None or self.clock() - started >= START_TIMEOUT:
                status("dev server didn't start (see Transcriber-devserver.log)")
                return
            if self.is_listening():
                status(None)
                return
            self.gone.wait(self.interval)

    def stop(self, wait=False) -> None:
        """Stop the server we started, if any: SIGTERM to its process group,
        SIGKILL if it's still there after 5 s (`wait`: this call waits for that)."""
        with self.lock:
            proc, self.proc = self.proc, None
        self.gone.set()
        if proc is None:
            return
        try:
            self.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            return
        self.reaper = threading.Thread(target=self.reap, args=(proc,), daemon=True)
        self.reaper.start()
        if wait:
            self.reaper.join()

    def reap(self, proc):
        try:
            proc.wait(KILL_AFTER)
        except subprocess.TimeoutExpired:
            try:
                self.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
