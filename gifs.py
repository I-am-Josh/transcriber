"""GIFs for the voice bot to send, from GIPHY, where the app's own GIF picker looks too."""
import json
import random
import re
import urllib.parse
import urllib.request

from dev_server import FOLDER

SEARCH = "https://api.giphy.com/v1/gifs/search"
AMONG = 8  # one of the best matches, so the same words don't always bring the same GIF


def giphy_key() -> str | None:
    """The web app's, from the voice bot's copy of it."""
    try:
        found = re.search(r"^NEXT_PUBLIC_GIPHY_API_KEY=(.+)$", (FOLDER / ".env.local").read_text(), re.M)
    except OSError:
        return None
    return found[1].strip().strip("\"'") if found else None


def search(words: str, most: int, open_url=urllib.request.urlopen, key=giphy_key) -> list[dict]:
    """GIPHY's best matches for `words`, fit for all ages; none when it can't be asked."""
    asked = urllib.parse.urlencode({"q": words[:50], "api_key": key(), "limit": most, "rating": "g"})
    request = urllib.request.Request(f"{SEARCH}?{asked}", headers={"User-Agent": "Mozilla/5.0"})
    try:
        with open_url(request, timeout=10) as answer:
            return list(json.load(answer)["data"])
    except (OSError, ValueError, LookupError) as error:
        print(f"[gifs] none for {words!r}: {type(error).__name__}", flush=True)  # not `error`: it may hold the key
        return []


def sent_as(gif: dict) -> tuple[str, float]:
    """(address, width / height), as the chat takes one."""
    size = gif["images"]["fixed_height"]
    return size["url"], round(int(size["width"]) / int(size["height"]), 2)


def find(words: str, **how) -> tuple[str, float] | None:
    """A GIF for `words`, as the chat takes it, or None."""
    found = search(words, AMONG, **how)
    return sent_as(random.choice(found)) if found else None
