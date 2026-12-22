from datetime import datetime

import call_log


def test_lines_go_into_the_days_file(tmp_path):
    at = datetime(2026, 12, 18, 18, 44, 5).timestamp()
    call_log.write("call", "Call", "ClaudeBot, are you there?", at, folder=tmp_path)
    call_log.write("call", "Call bot", "Yes, I'm here.", at, folder=tmp_path)
    assert (tmp_path / "2026-12-18.txt").read_text() == (
        "[18:44:05] call  Call: ClaudeBot, are you there?\n"
        "[18:44:05] call  Call bot: Yes, I'm here.\n"
    )


def test_old_days_are_deleted(tmp_path):
    (tmp_path / "2026-11-01.txt").write_text("old")
    (tmp_path / "2026-12-17.txt").write_text("new")
    (tmp_path / "2026-11-01_101500-call.jsonl").write_text("old call")
    call_log.prune(tmp_path, now=datetime(2026, 12, 18).timestamp())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2026-12-17.txt"]


def test_a_folder_it_cannot_write_is_ignored(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("")
    call_log.write("notes", "Me", "hi", folder=blocked / "sub")  # no exception
