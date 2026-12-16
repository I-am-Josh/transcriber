"""Things Claude tasks leave running (dev servers, watchers), listed in the
Claude tasks window with a Stop link.

A task starts one from the folder it should run in with:
    ~/Desktop/transcriber/.venv/bin/python ~/Desktop/transcriber/bg_jobs.py start "<name>" -- <command...>
It returns at once. The command runs in its own process group (so Stop ends
npm and the node it starts together), its output goes to a log file, and it
keeps running after the task ends. The list is a JSON file; a job whose
process is gone drops off it.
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


def stop(job_id: str, path: Path = JOBS_FILE) -> None:
    """Ends the job's whole process group, and takes it off the list."""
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
