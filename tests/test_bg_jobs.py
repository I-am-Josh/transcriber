import json
import subprocess
import sys
import time

import bg_jobs as bj


def wait_gone(pid, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        try:
            done, _ = __import__("os").waitpid(pid, __import__("os").WNOHANG)
        except ChildProcessError:
            return True
        if done:
            return True
        time.sleep(0.05)
    return not bj.alive(pid)


def test_start_lists_and_stop_ends_the_whole_group(tmp_path):
    path, logs = tmp_path / "jobs.json", tmp_path / "logs"
    # A parent that starts a child, like npm starting node.
    script = "import subprocess,time; subprocess.Popen(['sleep','60']); print('up', flush=True); time.sleep(60)"
    job = bj.start("dev server", [sys.executable, "-c", script], str(tmp_path), path, logs)
    listed = bj.running(path)
    assert [j["name"] for j in listed] == ["dev server"] and listed[0]["cwd"] == str(tmp_path)
    time.sleep(0.5)
    children = subprocess.run(["pgrep", "-g", str(job["pid"])], capture_output=True, text=True).stdout.split()
    assert len(children) == 2  # the parent and its child, one group
    bj.stop(job["id"], path)
    assert wait_gone(job["pid"])
    time.sleep(0.3)
    assert subprocess.run(["pgrep", "-g", str(job["pid"])], capture_output=True).returncode == 1
    assert bj.running(path) == []
    assert "up" in (logs / f"{job['id']}.log").read_text()


def test_finished_jobs_drop_off(tmp_path):
    path = tmp_path / "jobs.json"
    job = bj.start("quick", ["true"], str(tmp_path), path, tmp_path / "logs")
    wait_gone(job["pid"])
    assert bj.running(path) == []


def test_corrupt_file_is_an_empty_list(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text("{nope")
    assert bj.running(path) == []
    path.write_text(json.dumps([{"id": "x"}, 3]))
    assert bj.running(path) == []


def test_cli_needs_a_name_and_command(capsys):
    assert bj.main(["start", "x"]) == 2
    assert bj.main(["start", "x", "sleep", "1"]) == 2
