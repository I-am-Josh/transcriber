"""Claude sitting in on the meeting notes: it reads the transcript as it's
written down and now and then adds a line of its own.

It runs the Claude Code CLI (`claude -p`), one session per meeting, in the
folder that holds the Convose repos, so it can look things up in the code.
Most looks end in silence: it answers NOTHING unless it has something worth
saying.
"""
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from meeting import BOT, Line, format_line

FOLDER = Path.home() / "Desktop"  # where the Convose repos live
MODEL = "sonnet"
ASK_EVERY = 45  # seconds between looks when nobody is asking Claude anything
PAUSE = 3  # ...and only once nobody has said anything for this long
TIMEOUT = 240  # a look that takes longer is too late to help
NOTHING = "PASS"
# Parakeet hears "ClaudeBot" as any of these. Plain "Claude" must not wake it.
NAME = re.compile(r"\b(claude|claud|clawed|clod|cloud)[ -]?bot\b", re.IGNORECASE)
TOOLS = "Read Grep Glob WebSearch Bash(git log:*) Bash(git show:*) Bash(git diff:*) Bash(git blame:*)"

PROMPT = f"""\
You are ClaudeBot, sitting in on a live voice meeting about Convose, a startup's social \
app where people meet others through shared interests. "Me" runs these notes; \
"Them" is everyone else on the call, usually Eapen, the developer. You get the \
transcript in batches as it is written down. Whatever you reply appears in \
yellow in their meeting notes, as a line from "ClaudeBot".

Your job is to help them understand and solve the problems they are discussing \
faster. Speak up when:
- you can answer something they are unsure about, especially by checking the code;
- they are going down a less valuable path than one available to them: say so \
plainly and say what the better path is;
- something they say about the code or the product is wrong;
- someone talks to you ("ClaudeBot, ..."): then always answer.
Otherwise reply with exactly {NOTHING}. Most batches deserve {NOTHING}; an \
interruption has to be worth their attention.

Keep a contribution to one to three short sentences of plain text, no markdown. \
It may also be read aloud in the call, so write it the way you would say it. \
Be quick: a late answer is worth less, so only look things up when it helps.

The transcript is machine-made: words may be misheard ("Cloud bot" for "ClaudeBot"), \
and the same sentence can appear on both sides. The Convose code is in this \
folder: convose-web (the older web and Electron desktop app), \
convose-web-next, convose-mobile-latest and convose-native. Never change files.
"""


def talks_to_claudebot(line: Line) -> bool:
    return line.speaker != BOT and NAME.search(line.text) is not None


def due(new: list[Line], last_heard: float, last_asked: float | None, now: float) -> bool:
    """Time for Claude to look at `new`: someone spoke to it, it has just
    joined, or it's been a while and the talk has paused."""
    if not new:
        return False
    if last_asked is None or any(talks_to_claudebot(l) for l in new):
        return True
    return now - last_asked >= ASK_EVERY and now - last_heard >= PAUSE


def reply_text(result: str | None) -> str | None:
    """What Claude wants to say, or None for nothing."""
    text = (result or "").strip()
    if not text or text.rstrip(".").upper() == NOTHING:
        return None
    return text


def find_claude() -> str | None:
    """Opened from Finder the app doesn't get your shell's PATH, so look
    where the installers put it too."""
    found = shutil.which("claude")
    if found:
        return found
    for place in (Path.home() / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
        if (place / "claude").exists():
            return str(place / "claude")
    return None


def command(claude: str, session: str | None) -> list[str]:
    args = [
        claude, "-p",
        "--output-format", "json",
        "--model", MODEL,
        "--append-system-prompt", PROMPT,
        # No MCP servers, plugins or hooks: it only needs the code, and
        # skipping them makes every look cheaper and quicker to start.
        "--strict-mcp-config",
        "--setting-sources", "project,local",
        "--allowedTools", TOOLS,
        "--disallowedTools", "Edit Write NotebookEdit",
    ]
    if session:
        args += ["--resume", session]
    return args


class MeetingClaude:
    """Its own thread. `say(text)` and `status(text)` are called from it."""

    def __init__(self, say, status, run=subprocess.run, clock=time.time, claude=None):
        self.say = say
        self.status = status  # "listening", "thinking", or a problem to show
        self.run = run
        self.clock = clock
        self.claude = claude or find_claude()
        self.lock = threading.Lock()
        self.new: list[Line] = []  # heard, not yet shown to Claude
        self.seen: set[tuple] = set()
        self.last_heard = 0.0
        self.last_asked: float | None = None  # None until its first look
        self.session: str | None = None
        self.problem: str | None = None  # why the last look failed
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def start(self):
        if self.claude is None:
            self.status("Claude Code isn't installed, so Claude can't join")
            return
        self.status("listening")
        self.thread.start()

    def stop(self):
        self.stopped.set()

    # Any thread
    def hear(self, lines):
        with self.lock:
            for line in lines:
                key = (line.speaker, line.start, line.text)
                if line.speaker == BOT or key in self.seen:
                    continue
                self.seen.add(key)
                self.new.append(line)
                self.last_heard = self.clock()

    # Its own thread
    def loop(self):
        while not self.stopped.wait(1):
            self.step()

    def step(self):
        with self.lock:
            if not due(self.new, self.last_heard, self.last_asked, self.clock()):
                return
            batch, self.new = sorted(self.new, key=lambda l: l.start), []
        self.status("thinking")
        self.problem = None
        reply = self.ask(batch)
        self.last_asked = self.clock()
        if self.stopped.is_set():
            return
        if reply:
            self.say(reply)
        self.status(self.problem or "listening")

    def ask(self, batch):
        transcript = "\n".join(format_line(l) for l in batch)
        started = self.clock()
        try:
            done = self.run(
                command(self.claude, self.session),
                input=transcript,
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
                cwd=FOLDER,
            )
            answer = json.loads(done.stdout)
        except subprocess.TimeoutExpired:
            return self.failed(f"no answer within {TIMEOUT}s")
        except (OSError, ValueError) as error:
            return self.failed(f"couldn't run: {error}")
        self.session = answer.get("session_id") or self.session
        if answer.get("is_error"):
            return self.failed(f"error: {answer.get('result')}")
        reply = reply_text(answer.get("result"))
        print(f"[claude {self.clock() - started:.1f}s, {len(batch)} lines] {reply or NOTHING}", flush=True)
        return reply

    def failed(self, why):
        print(f"[claude] {why}", flush=True)
        self.problem = "Claude couldn't answer just now (details in the log)"
        return None
