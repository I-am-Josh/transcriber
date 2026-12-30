"""What each call with the call ClaudeBot was like for the people in it.

While it's in a call every step is recorded with its time (`add`), one JSON
object a line, in call_log's folder. When it leaves, a report is written next
to it: the talk in the order it was HEARD, how long each reply took and where
the time went, with the problems found on top. For a call still going, or an
old one: `.venv/bin/python call_events.py [file.jsonl]` (default: the latest).

Read the report before the other logs: they are in the order things were
written, so a reply that waited, or two in a row, don't show there.
"""
import difflib
import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import call_log

SLOW = 3.0  # seconds from the end of the talk to its reply being heard
ALIKE = 0.8  # how alike two replies are before one counts as a repeat
ELEVENLABS = "[bot] line 0 playing: "  # the tab's log line for what ElevenLabs says; Claude's lines count from 1
# What it heard as it took someone to have finished, and why nothing was said then
ELEVENLABS_SILENT = ("[bot] ElevenLabs heard: ", "[bot] ElevenLabs skipped ", "[bot] what ElevenLabs said ")
NEVER_PLAYED = "[bot] what ElevenLabs said "
SMALL = 3  # words: a line this short ("Yeah, okay.") needs no reply
ANSWER_WITHIN = 10.0  # seconds: someone who speaks to ElevenLabs and hears nothing for this long was missed
DROPPED_WITHIN = 17.0  # seconds: the tab drops a reply that has waited 13 s for quiet (eleven-labs-gate.ts)
GOES_ON = 2.0  # seconds: a pause this short in what someone says doesn't end their turn

_lock = threading.Lock()
_path: Path | None = None  # the call being recorded
listener = None  # called with each event too, from any thread (the window's voice log)


def _version() -> str:
    try:
        return subprocess.run(["git", "log", "-1", "--format=%h %s"], cwd=Path(__file__).parent, text=True,
                              capture_output=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


VERSION = _version()  # when the app started: the code that is really running


def start(now: float | None = None) -> None:
    global _path
    now = time.time() if now is None else now
    _path = call_log.FOLDER / f"{datetime.fromtimestamp(now):%Y-%m-%d_%H%M%S}-call.jsonl"
    add("start", now, version=VERSION)


def add(kind: str, at: float | None = None, **fields) -> None:
    """Never raises; nothing is kept outside a call."""
    path = _path
    if path is None:
        return
    event = {"kind": kind, "at": time.time() if at is None else at, **fields}
    if listener is not None:
        listener(event)
    try:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event) + "\n")
    except (OSError, TypeError, ValueError):
        pass


def stop() -> None:
    """The call is over: write its report."""
    global _path
    path, _path = _path, None
    if path is None:
        return
    try:
        path.with_suffix(".txt").write_text(report(read(path)), encoding="utf-8")
    except Exception as error:  # a report must never get in the way of leaving a call
        print(f"[call] no report: {error}", flush=True)


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def replies_in(events: list[dict]) -> list[dict]:
    """Each reply, with the lines it answers and the time of each step."""
    heard = {e["start"]: e for e in events if e["kind"] == "heard"}
    replies, look, playing = {}, None, None
    for e in sorted(events, key=lambda e: e["at"]):
        kind, at = e["kind"], e["at"]
        if kind == "look":
            look = e
        elif kind == "said":
            lines = [heard[s] for s in (look or {}).get("lines", []) if s in heard]
            replies[e["id"]] = {"id": e["id"], "text": e["text"], "lines": lines, "said": at,
                                "look": look["at"] if look else at, "made": None, "handed": None,
                                "play": None, "end": None, "seconds": 0.0, "paused": None, "fate": "", "resumed": False}
        elif kind in ("made", "handed") and e["id"] in replies:
            replies[e["id"]][kind] = at
            if kind == "made":
                replies[e["id"]]["seconds"] = e["seconds"]
        elif kind == "withdrawn":
            for reply in replies.values():
                if reply["id"] <= e["id"] and not reply["play"] and not reply["fate"]:
                    reply["fate"] = "withdrawn"
        elif kind == "tab":
            text = e["text"]
            found = re.match(r"\[bot\] line (\d+) (playing|replaced|too late)", text)
            reply = replies.get(int(found[1])) if found else None
            if reply and found[2] == "playing":
                playing = reply
                reply["play"], reply["end"] = at, at + reply["seconds"]
            elif reply:
                reply["fate"] = found[2]
            elif playing and "— pausing" in text:
                playing["paused"] = at
            elif playing and "— carrying on" in text and playing["paused"]:
                playing["end"] += at - playing["paused"]
                playing["paused"], playing["resumed"] = None, True
            elif playing and "giving the line up" in text:
                playing["end"], playing["fate"] = at, "cut off"
    return list(replies.values())


def stages(reply: dict) -> list[tuple[str, float]]:
    """Where the time went, from the end of the talk to the reply being heard."""
    last = max(reply["lines"], key=lambda l: l["end"])
    steps = [("noticing the end and transcribing", max(l["at"] for l in reply["lines"])),
             ("waiting to think", reply["look"]), ("thinking", reply["said"]), ("making the voice", reply["made"]),
             ("getting to the tab", reply["handed"]), ("waiting for quiet", reply["play"])]
    out, before = [], last["end"]
    for name, at in steps:
        if at is not None:
            out.append((name, max(0.0, at - before)))
            before = max(before, at)
    return out


def with_elevenlabs(events: list[dict], at: float) -> bool:
    """Whether ElevenLabs did the talking then: it can change during a call."""
    voices = [e["text"] for e in events if e["kind"] == "voice" and e["at"] <= at]
    return bool(voices) and "ElevenLabs" in voices[-1]


def answers(events: list[dict]) -> list[dict]:
    """Each line said to ElevenLabs, with its answer: `play` is None when there
    was none in time. ElevenLabs doesn't say what it answers, so that is the
    next thing it says; and only lines surely said to it count (`called`)."""
    lines = sorted((e for e in events if e["kind"] == "heard" and not e.get("own")), key=lambda e: e["start"])
    plays = [e for e in events if e["kind"] == "tab" and e["text"].startswith(ELEVENLABS)]
    out = []
    for i, line in enumerate(lines):
        if not line.get("called") or not with_elevenlabs(events, line["end"]):
            continue
        play = next((p for p in plays if p["at"] > line["end"] - 1), None)
        end = line["end"]
        for more in lines[i + 1:]:
            if more["start"] - end > GOES_ON or play and more["start"] >= play["at"]:
                break
            if more.get("name") == line.get("name"):
                end = max(end, more["end"])
        if play and play["at"] - end > ANSWER_WITHIN:
            play = None
        out.append({"line": line, "end": end, "play": play, "wait": max(0.0, play["at"] - end) if play else None})
    return out


def why_silent(events: list[dict], answer: dict) -> str:
    """Why ElevenLabs didn't answer, as far as the tab's log tells."""
    start, until = answer["line"]["start"], answer["end"] + ANSWER_WITHIN
    tab = [(e["at"], e["text"].removeprefix("[bot] ")) for e in events if e["kind"] == "tab" and e["at"] <= until]
    since = [text for at, text in tab if at >= start]
    connection = [text for _, text in tab if text.startswith(("ElevenLabs is connected", "ElevenLabs disconnected", "ElevenLabs is disconnected"))]
    mic = [text for _, text in tab if text.startswith(("mic is live", "mic is not live"))]
    later = next((e["text"] for e in events if e["kind"] == "tab" and start <= e["at"] <= answer["end"] + DROPPED_WITHIN
                  and (e["text"].startswith(NEVER_PLAYED) or e["text"].startswith(ELEVENLABS) and e["at"] > until)), "")
    if later.startswith(NEVER_PLAYED):
        return "its reply was never played"
    if connection and "disconnected" in connection[-1]:
        return "it was disconnected"
    if mic and mic[-1].startswith("mic is not live"):
        return "its mic was off"
    if any(text.startswith("ElevenLabs skipped ") for text in since):
        return "it chose to say nothing"
    if any(text.startswith("ElevenLabs heard: ") for text in since):
        return "it heard them, and nothing came"
    if any(text.startswith("ElevenLabs heard: ") for _, text in tab):
        return "it didn't notice that they had finished"
    talk = any(e["kind"] == "heard" and answer["end"] < e["start"] <= until for e in events)
    return "why isn't known, and " + ("people went on talking" if talk else "the room was quiet")


def elevenlabs_problems(events: list[dict]) -> list[tuple[float, str]]:
    out, slow = [], set()
    for a in answers(events):
        said = repr(a["line"]["text"][:60])
        if a["play"] is None:
            who = f" ({a['line']['name']})" if a["line"].get("name") else ""
            out.append((a["end"], f"NO REPLY: to {said}{who}: {why_silent(events, a)}"))
        elif a["wait"] > SLOW and a["play"]["at"] not in slow:  # once, for the first line it answers
            slow.add(a["play"]["at"])
            text = a["play"]["text"][len(ELEVENLABS):]
            out.append((a["play"]["at"], f"SLOW: {a['wait']:.1f}s before {text[:50]!r}, the answer to {said}"))
    gone = None
    for e in [*(e for e in events if e["kind"] == "tab"), {"at": events[-1]["at"], "text": "the end"}] if events else []:
        if e["text"].startswith(NEVER_PLAYED):
            out.append((e["at"], f"NEVER HEARD: {e['text'].removeprefix('[bot] ')}"))
        elif e["text"].startswith("[bot] ElevenLabs disconnected"):
            gone = e["at"] if gone is None else gone
        elif e["text"].startswith("[bot] ElevenLabs is disconnected until"):
            gone = None  # nobody is in the call
        elif gone is not None and (e["text"].startswith("[bot] ElevenLabs is connected") or e["text"] == "the end"):
            if e["at"] - gone > SLOW:
                out.append((gone, f"DISCONNECTED: ElevenLabs was gone for {e['at'] - gone:.0f}s"))
            gone = None
    return out


def problems(events: list[dict]) -> list[tuple[float, str]]:
    replies = replies_in(events)
    lines = [e for e in events if e["kind"] == "heard" and not e.get("own")]
    played = sorted((r for r in replies if r["play"]), key=lambda r: r["play"])
    out = elevenlabs_problems(events)
    for i, r in enumerate(played):
        short = repr(r["text"][:50])
        if r["lines"]:
            wait = r["play"] - max(l["end"] for l in r["lines"])
            if wait > SLOW:
                name, took = max(stages(r), key=lambda s: s[1])
                out.append((r["play"], f"SLOW: {wait:.1f}s before {short}, most of it {name} ({took:.1f}s)"))
            newest = max(l["start"] for l in r["lines"])
            since = [l["text"] for l in lines if newest < l["start"] < r["play"] and len(l["text"].split()) > SMALL]
            if since:
                out.append((r["play"], f"STALE: {short} played after they had said {since[-1]!r}"))
        if i and not any(played[i - 1]["play"] <= l["start"] < r["play"] for l in lines):
            out.append((r["play"], f"DOUBLE: {short} came after another reply with nothing said in between"))
        if r["resumed"]:
            out.append((r["play"], f"CARRIED ON: {short} after someone talked over it"))
        for before in played[max(0, i - 5):i]:
            if difflib.SequenceMatcher(None, before["text"].lower(), r["text"].lower()).ratio() >= ALIKE:
                out.append((r["play"], f"REPEAT: {short} is much like {before['text'][:50]!r}"))
                break
    for r in replies:
        if not r["play"] and r["fate"] not in ("withdrawn", "replaced"):  # those made way for a newer one
            out.append((r["said"], f"NEVER HEARD: {r['text'][:50]!r} ({r['fate'] or 'the tab never played it'})"))
    answered = {l["start"] for r in played for l in r["lines"]}
    for l in lines:
        if (l["start"] not in answered and len(l["text"].split()) > SMALL
                and not with_elevenlabs(events, l["end"])):  # that has its own
            out.append((l["end"], f"NO REPLY: to {l['text'][:60]!r}"))
    return sorted(out)


def report(events: list[dict]) -> str:
    def clock(at):
        return f"{datetime.fromtimestamp(at):%H:%M:%S}"

    replies = replies_in(events)
    found = problems(events)
    waits = sorted(r["play"] - max(l["end"] for l in r["lines"]) for r in replies if r["play"] and r["lines"])
    begun = next((e for e in events if e["kind"] == "start"), None)
    out = [f"Voice bot on at {clock(events[0]['at'])}. Code: {begun.get('version', '') if begun else ''}"] if events else []
    if waits:
        out.append(f"{len(waits)} replies. Wait before a reply: middle {waits[len(waits) // 2]:.1f}s, "
                   f"longest {waits[-1]:.1f}s")
    to_it = answers(events)
    if to_it:
        waits = sorted(a["wait"] for a in to_it if a["play"])
        out.append(f"Spoken to {len(to_it)} times, answered {len(waits)}."
                   + (f" Wait: middle {waits[len(waits) // 2]:.1f}s, longest {waits[-1]:.1f}s" if waits else ""))
        if len(waits) < len(to_it) and not any("[bot] ElevenLabs heard: " in e.get("text", "") for e in events):
            out.append("What ElevenLabs heard isn't in the log: turn on user_transcript among the agent's client "
                       "events in its dashboard, to know why it stays silent")
    noises = sum(e["kind"] == "noise" for e in events)
    if noises:
        out.append(f"{noises} noises ignored")
    out += ["", f"PROBLEMS ({len(found)})", *(f"[{clock(at)}] {text}" for at, text in found), "", "AS IT WAS HEARD"]
    talk = []
    for e in events:
        if e["kind"] == "heard":
            who = "(its own voice?)" if e.get("own") else e.get("name") or "Them"
            talk.append((e["start"], f"[{clock(e['start'])}-{clock(e['end'])}] {who}: {e['text']}"))
        elif e["kind"] == "background":
            talk.append((e["start"], f"[{clock(e['start'])}] (ignored, the call showed nobody speaking: {e['text']})"))
        elif e["kind"] == "voice":
            talk.append((e["at"], f"[{clock(e['at'])}] ({e['text']})"))
        elif e["kind"] == "tab" and e["text"].startswith(ELEVENLABS):
            talk.append((e["at"], f"[{clock(e['at'])}] ElevenLabs: {e['text'][len(ELEVENLABS):]}"))
        elif e["kind"] == "moderated":
            talk.append((e["at"], f"[{clock(e['at'])}] (moderation, {e['action']}: {e.get('name') or 'someone'}, "
                                  f"{e['reason']}: {e['text']})"))
        elif e["kind"] == "tab" and e["text"].startswith(("[bot] removed ", "[bot] not removed", "[bot] English level ",
                                                                 *ELEVENLABS_SILENT)):
            talk.append((e["at"], f"[{clock(e['at'])}] ({e['text'][len('[bot] '):]})"))
        elif e["kind"] == "left out":
            talk.append((e["at"], f"[{clock(e['at'])}] (reply left out, the talk moved on: {e['text']})"))
        elif e["kind"] == "tab" and e["text"].startswith("[bot] filler: "):
            talk.append((e["at"], f"[{clock(e['at'])}] (filler sound: {e['text'].split(': ', 1)[1]})"))
    for r in replies:
        if r["play"]:
            how = ", ".join(f"{name} {took:.1f}s" for name, took in stages(r)) if r["lines"] else "not a reply"
            talk.append((r["play"], f"[{clock(r['play'])}-{clock(r['end'])}] Claude: {r['text']}"
                         + (f" ({r['fate']})" if r["fate"] else "") + f"\n    {how}"))
    return "\n".join(out + [text for _, text in sorted(talk)]) + "\n"


if __name__ == "__main__":
    files = [Path(a) for a in sys.argv[1:]] or sorted(call_log.FOLDER.glob("*-call.jsonl"))[-1:]
    print("\n".join(report(read(f)) for f in files) or "No calls recorded yet.")
