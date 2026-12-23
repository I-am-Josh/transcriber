import signal
import subprocess

import dev_server as ds


class Proc:
    pid = 4242

    def __init__(self, exits=True, running=True):
        self.exits = exits
        self.running = running

    def poll(self):
        return None if self.running else 1

    def wait(self, timeout):
        if not self.exits:
            raise subprocess.TimeoutExpired("npm", timeout)


class Clock:
    def __init__(self, step=0.0):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def make(tmp_path, listening=lambda: False, proc=None, npm="/n/bin/npm", **kw):
    popens, kills, statuses = [], [], []

    def popen(args, **kwargs):
        popens.append((args, kwargs))
        return proc or Proc()

    server = ds.DevServer(folder=tmp_path / "web", popen=popen, is_listening=listening,
                          find=lambda: npm, killpg=lambda pid, sig: kills.append((pid, sig)),
                          log=tmp_path / "logs" / "dev.log", interval=0, **kw)
    return server, popens, kills, statuses


def test_already_listening_starts_nothing_and_stop_kills_nothing(tmp_path):
    server, popens, kills, statuses = make(tmp_path, listening=lambda: True)
    server.ensure(statuses.append)
    server.stop()
    assert popens == [] and kills == [] and statuses == []


def test_not_listening_starts_npm_in_its_own_group_and_stop_signals_it(tmp_path):
    ready = iter([False, True])
    server, popens, kills, statuses = make(tmp_path, listening=lambda: next(ready, True))
    server.ensure(statuses.append)
    server.thread.join(2)
    (args, kwargs), = popens
    assert args == ["/n/bin/npm", "run", "dev"]
    assert kwargs["cwd"] == tmp_path / "web" and kwargs["start_new_session"] is True
    assert kwargs["env"]["PORT"] == "3012" and kwargs["env"]["BROWSER"] == "none"
    assert kwargs["env"]["PATH"].startswith("/n/bin:")
    assert statuses == ["starting dev server…", None]
    server.stop(wait=True)
    assert kills == [(4242, signal.SIGTERM)]


def test_stop_kills_after_five_seconds_if_it_is_still_alive(tmp_path):
    server, popens, kills, statuses = make(tmp_path, proc=Proc(exits=False))
    server.ensure(statuses.append)
    server.stop(wait=True)
    assert kills == [(4242, signal.SIGTERM), (4242, signal.SIGKILL)]
    server.stop(wait=True)
    assert len(kills) == 2


def test_ensure_twice_starts_one(tmp_path):
    server, popens, kills, statuses = make(tmp_path)
    server.ensure(statuses.append)
    server.ensure(statuses.append)
    server.stop()
    assert len(popens) == 1


def test_without_npm_it_says_so(tmp_path):
    server, popens, kills, statuses = make(tmp_path, npm=None)
    server.ensure(statuses.append)
    assert popens == [] and statuses == ["npm not found, so the dev server can't start"]


def test_never_listening_times_out_with_an_error(tmp_path):
    server, popens, kills, statuses = make(tmp_path, clock=Clock(step=100))
    server.ensure(statuses.append)
    server.thread.join(2)
    assert statuses[-1] == "dev server didn't start (see Transcriber-devserver.log)"


def test_npm_exiting_early_is_an_error(tmp_path):
    server, popens, kills, statuses = make(tmp_path, proc=Proc(running=False))
    server.ensure(statuses.append)
    server.thread.join(2)
    assert statuses[-1].startswith("dev server didn't start")


def test_find_npm_prefers_the_newest_nvm_node(tmp_path, monkeypatch):
    monkeypatch.setattr(ds.shutil, "which", lambda name: None)
    for v in ("v18.9.0", "v20.10.0", "v9.0.0"):
        (tmp_path / ".nvm/versions/node" / v / "bin").mkdir(parents=True)
        (tmp_path / ".nvm/versions/node" / v / "bin/npm").write_text("")
    assert ds.find_npm(tmp_path) == str(tmp_path / ".nvm/versions/node/v20.10.0/bin/npm")


def test_ours_only_while_a_server_started_here_runs(tmp_path):
    server, popens, kills, statuses = make(tmp_path, listening=lambda: False, proc=Proc(), clock=Clock(step=1000))
    assert not server.ours()
    server.ensure(statuses.append)
    assert server.ours()
    server.stop()
    assert not server.ours()


def test_a_stopped_servers_thread_says_nothing_more(tmp_path):
    server, popens, kills, statuses = make(tmp_path, listening=lambda: False)
    server.proc = None  # as if stopped and replaced before its thread looked
    server.wait(Proc(), statuses.append)
    assert statuses == []


def test_a_tab_is_open_while_something_is_connected_to_the_port():
    import socket
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert not ds.tab_is_open(port)  # listening is not a tab
        with socket.create_connection(("127.0.0.1", port)):
            assert ds.tab_is_open(port)
