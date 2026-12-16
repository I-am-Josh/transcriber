"""Things Claude tasks leave running (dev servers, watchers), listed in the
Claude tasks window with a Stop link.

A task starts one from the folder it should run in with:
    ~/Desktop/transcriber/.venv/bin/python ~/Desktop/transcriber/bg_jobs.py start "<name>" -- <command...>
It returns at once. The command runs in its own process group (so Stop ends
npm and the node it starts together), its output goes to a log file, and it
keeps running after the task ends. The list is a JSON file; a job whose
process is gone drops off it.

`everything()` adds the servers started some other way (from a terminal, say)
that listen on a port from a folder in ~/Desktop, so those get a Stop too.
"""
import fcntl
import json
import os
import signal
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DESKTOP = Path.home() / "Desktop"
SHELLS = {"zsh", "-zsh", "bash", "-bash", "sh", "-sh", "fish", "-fish", "login"}
NOT_SERVERS = {"claude", "Transcriber", "adb"}  # Claude Code, this app, Android's adb
JOBS_FILE = Path.home() / "Library/Application Support/Transcriber/jobs.json"
LOG_DIR = Path.home() / "Library/Logs/Transcriber-jobs"
HERE = Path(__file__).resolve().parent
START = f"{HERE / '.venv/bin/python'} {HERE / 'bg_jobs.py'} start"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@contextmanager
def _locked(path: Path):
    """The job list, read and written under a file lock: tasks run at once."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            jobs = json.loads(path.read_text())
            if not isinstance(jobs, list):
                jobs = []
        except (OSError, ValueError):
            jobs = []
        box = [[j for j in jobs if isinstance(j, dict) and isinstance(j.get("pid"), int) and alive(j["pid"])]]
        yield box
        path.write_text(json.dumps(box[0], indent=1))


def start(name: str, command: list[str], cwd: str, path: Path = JOBS_FILE, log_dir: Path = LOG_DIR) -> dict:
    log_dir.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex[:8]
    log = log_dir / f"{job_id}.log"
    with open(log, "ab") as out:
        process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    job = {"id": job_id, "name": name, "cwd": cwd, "command": " ".join(command), "pid": process.pid,
           "started": datetime.now().isoformat(timespec="seconds"), "log": str(log)}
    with _locked(path) as box:
        box[0].append(job)
    return job


def running(path: Path = JOBS_FILE) -> list[dict]:
    with _locked(path) as box:
        return list(box[0])


def _lines(args: list[str]) -> list[str]:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=5).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return []


def _listening() -> dict[int, tuple[str, set[int]]]:
    """pid -> (command name, ports) for every process listening on TCP."""
    found, pid = {}, None
    for line in _lines(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpcn"]):
        if line[:1] == "p":
            pid = int(line[1:])
            found[pid] = ("", set())
        elif line[:1] == "c" and pid in found:
            found[pid] = (line[1:], found[pid][1])
        elif line[:1] == "n" and pid in found and line.rsplit(":", 1)[-1].isdigit():
            found[pid][1].add(int(line.rsplit(":", 1)[-1]))
    return found


def _cwds(pids) -> dict[int, str]:
    found, pid = {}, None
    for line in _lines(["lsof", "-nP", "-a", "-d", "cwd", "-p", ",".join(map(str, pids)), "-Fpn"]) if pids else []:
        if line[:1] == "p":
            pid = int(line[1:])
        elif line[:1] == "n" and pid is not None:
            found[pid] = line[1:]
    return found


def _ps(pid: int, field: str) -> str:
    return " ".join(_lines(["ps", "-o", f"{field}=", "-p", str(pid)])).strip()


def outside_servers(jobs: list[dict], desktop: Path = DESKTOP) -> list[dict]:
    """Servers listening from a folder in `desktop` that weren't started as
    jobs, one per process group (npm, the node it runs and its ngrok)."""
    listening = {pid: v for pid, v in _listening().items() if v[0] not in NOT_SERVERS}
    skip = {os.getpgrp()} | {j["pid"] for j in jobs}  # a job leads its own group
    groups: dict[int, dict] = {}
    for pid, cwd in _cwds(listening).items():
        if not Path(cwd).is_relative_to(desktop) or Path(cwd) == desktop:
            continue
        pgid = os.getpgid(pid) if alive(pid) else None
        if pgid is None or pgid in skip:
            continue
        group = groups.setdefault(pgid, {"cwd": cwd, "pids": [], "ports": set()})
        group["pids"].append(pid)
        group["ports"] |= listening[pid][1]
    servers = []
    for pgid, group in groups.items():
        ports = sorted(group["ports"])
        shown = ", ".join(map(str, ports[:3])) + (", …" if len(ports) > 3 else "")
        leader = _ps(pgid, "command") or _ps(group["pids"][0], "command")
        try:
            started = datetime.strptime(" ".join(_ps(pgid, "lstart").split()), "%a %b %d %H:%M:%S %Y")
            started = started.isoformat(timespec="seconds")
        except ValueError:
            started = ""
        servers.append({"id": f"pg{pgid}", "name": f"{Path(group['cwd']).name} (localhost:{shown})",
                        "cwd": group["cwd"], "command": leader, "pid": pgid, "pids": group["pids"],
                        "started": started})
    return sorted(servers, key=lambda s: s["started"])


def everything(path: Path = JOBS_FILE) -> list[dict]:
    """The jobs, then the servers started some other way."""
    jobs = running(path)
    return jobs + outside_servers(jobs)


def _stop_outside(server_id: str) -> None:
    """Ends the server's process group, unless that group is a shell's (then
    only the listening processes), and never this app's."""
    pgid = int(server_id[2:])
    if pgid == os.getpgrp():
        return
    match = next((s for s in outside_servers(running()) if s["id"] == server_id), None)
    if match is None:
        return
    try:
        if Path(_ps(pgid, "comm")).name in SHELLS:
            for pid in match["pids"]:
                os.kill(pid, signal.SIGTERM)
        else:
            os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def stop(job_id: str, path: Path = JOBS_FILE) -> None:
    """Ends the job's whole process group, and takes it off the list."""
    if job_id.startswith("pg"):
        return _stop_outside(job_id)
    with _locked(path) as box:
        for job in box[0]:
            if job["id"] == job_id:
                try:
                    os.killpg(job["pid"], signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
        box[0] = [j for j in box[0] if j["id"] != job_id]


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[0] != "start" or argv[2] != "--":
        print('usage: bg_jobs.py start "<name>" -- <command...>', file=sys.stderr)
        return 2
    job = start(argv[1], argv[3:], os.getcwd())
    print(f"Started {job['name']!r} (pid {job['pid']}), output in {job['log']}. "
          "It keeps running; Josh can stop it from the Claude tasks window.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
