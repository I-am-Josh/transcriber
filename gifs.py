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


def find(words: str, open_url=urllib.request.urlopen, key=giphy_key) -> tuple[str, float] | None:
    """(address, width / height) of a GIF for `words`, fit for all ages, or None."""
    asked = urllib.parse.urlencode({"q": words[:50], "api_key": key(), "limit": AMONG, "rating": "g"})
    request = urllib.request.Request(f"{SEARCH}?{asked}", headers={"User-Agent": "Mozilla/5.0"})
    try:
        with open_url(request, timeout=10) as answer:
            gif = random.choice(json.load(answer)["data"])["images"]["fixed_height"]
        return gif["url"], round(int(gif["width"]) / int(gif["height"]), 2)
    except (OSError, ValueError, LookupError, ZeroDivisionError) as error:
        print(f"[gifs] none for {words!r}: {type(error).__name__}", flush=True)  # not `error`: it may hold the key
        return None
