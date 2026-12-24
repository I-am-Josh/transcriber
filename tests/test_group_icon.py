import json

import group_icon


def sheet(folder, name, *icons):
    (folder / name).mkdir()
    (folder / name / "sheet.json").write_text(json.dumps(
        {"icons": [{"file": file, "keep": keep} for file, keep in icons]}))
    for file, _ in icons:
        (folder / name / file).write_bytes(f"{name}/{file}".encode())


def test_picks_a_good_icon_other_than_the_last(tmp_path):
    sheet(tmp_path, "sheet-01", ("01.png", False), ("02.png", True))
    sheet(tmp_path, "sheet-02", ("01.png", True))
    for _ in range(20):
        assert group_icon.pick("sheet-01/02.png", tmp_path) == ("sheet-02/01.png", b"sheet-02/01.png")
        assert group_icon.pick(None, tmp_path)[0] != "sheet-01/01.png"


def test_the_only_good_icon_is_used_again_and_none_is_fine(tmp_path):
    assert group_icon.pick(None, tmp_path) is None
    sheet(tmp_path, "sheet-01", ("02.png", True))
    assert group_icon.pick("sheet-01/02.png", tmp_path)[0] == "sheet-01/02.png"
    (tmp_path / "sheet-01" / "sheet.json").write_text("half a fi")
    assert group_icon.pick(None, tmp_path) is None
