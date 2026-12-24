"""A picture for the group Claude opens: one of the good icons in the Convose
animations dashboard (its Icons tab), which that project keeps as files."""
import json
import random
from pathlib import Path

FOLDER = Path.home() / "Desktop" / "convose-animations" / "icons" / "english-group-icons"


def pick(last: str | None = None, folder: Path = FOLDER) -> tuple[str, bytes] | None:
    """(its id, the PNG) of one marked "keep", another than `last` if there is
    one; None when there are none."""
    good = {}
    for sheet in Path(folder).glob("*/sheet.json"):
        try:
            icons = json.loads(sheet.read_text())["icons"]
            good |= {f"{sheet.parent.name}/{i['file']}": sheet.parent / i["file"] for i in icons if i.get("keep")}
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"[group] {sheet}: {error}", flush=True)
    names = [name for name, path in good.items() if path.is_file()]
    names = [name for name in names if name != last] or names
    if not names:
        return None
    name = random.choice(names)
    return name, good[name].read_bytes()
