"""A Claude task in a terminal (an agent chat in the Convose app, or a Terminal
window): what it does, as it does it.

The task itself runs in Transcriber (claude_tasks.py), which fills in its card;
this only reads the log of its events, so closing the window doesn't stop it.
Once the task is over its conversation carries on here: at once with "carry-on"
(in Convose, whose agent chats are Claude's), else when Return is pressed.
"""
import json
import os
import shlex
import sys
import termios
import time
from pathlib import Path

from bg_jobs import HERE, alive

BOLD, DIM, PLAIN = "\033[1m", "\033[2m", "\033[0m"
WAIT = 0.3  # seconds between looks at the log


def command(log: Path, pid: int, claude: str, cwd: str, carry_on=False) -> str:
    """Shell command that shows the task whose claude is process `pid`, in `cwd`."""
    return shlex.join([str(HERE / ".venv/bin/python"), str(HERE / "task_terminal.py"), str(log), str(pid), claude,
                       str(cwd), *(["carry-on"] if carry_on else [])])


def clean(text) -> str:
    """Without control characters, which could drive the terminal."""
    return "".join(c for c in str(text) if c in "\n\t" or c.isprintable())


def show(event) -> str:
    """What to print for one event; empty for those that say nothing to Josh."""
    if not isinstance(event, dict):
        return ""
    if event.get("type") == "said":
        return f"{BOLD}> {clean(event['text'])}{PLAIN}\n\n"
    if event.get("type") != "assistant":
        return ""
    out = ""
    for block in event["message"]["content"]:
        if block.get("type") == "text":
            out += clean(block["text"]).strip() + "\n\n"
        elif block.get("type") == "tool_use":
            given = block.get("input") or {}
            if block["name"] == "StructuredOutput":  # its report, as on the card
                parts = [clean(given.get(key) or "").strip() for key in ("summary", "choices")]
                out += "\n" + "".join(f"{BOLD}{part}{PLAIN}\n" for part in parts if part)
            else:
                about = next((v for v in given.values() if isinstance(v, str) and v.strip()), "")
                if "file_path" in given:
                    about = given["file_path"]
                line = clean(about).strip().split("\n")[0][:150]
                out += f"{DIM}• {clean(block['name'])}  {line}{PLAIN}\n"
    return out


def events(log: Path, pid: int, alive=alive, wait=WAIT):
    """Each event in the log as it's written, until the task's process is gone."""
    with open(log, encoding="utf-8", errors="replace") as file:
        rest, working = "", True
        while working:
            working = alive(pid)  # before reading, so its last lines aren't missed
            *lines, rest = (rest + file.read()).split("\n")
            for line in lines:
                try:
                    yield json.loads(line)
                except ValueError:
                    pass
            if working:
                time.sleep(wait)


def main(log: str, pid: str, claude: str, cwd: str, carry_on: str = "") -> None:
    session = result = None
    for event in events(Path(log), int(pid)):
        print(show(event), end="", flush=True)
        if isinstance(event, dict):
            session = event.get("session_id") or session
            if event.get("type") == "result":
                result = event
    if result is None:
        print("\nStopped before it finished.")
    elif result.get("is_error"):
        print("\nDidn't finish: " + clean(result.get("result") or "no reason given"))
    else:
        print("\nFinished.")
    if session is None or not sys.stdin.isatty():
        return
    termios.tcflush(sys.stdin, termios.TCIFLUSH)  # a Return typed while it worked doesn't count
    if not carry_on:
        input("Press Return to carry on this conversation, or close the window. ")
    os.chdir(cwd)
    os.execvp(claude, [claude, "--resume", session])


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (KeyboardInterrupt, EOFError):
        print()
