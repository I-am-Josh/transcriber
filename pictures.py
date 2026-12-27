"""Pictures people send on Convose, for Claude to look at."""
import base64
import re
import urllib.request

# Where Convose keeps them, and the GIFs people pick. Whoever writes to Claude chooses
# the address, so nothing else is ever fetched.
HOSTS = re.compile(r"https://(?:[\w-]+\.)*(?:convose\.com|giphy\.com|tenor\.com)/")
KINDS = ("image/webp", "image/jpeg", "image/png", "image/gif")  # what Claude can read
MOST = 4_000_000  # bytes


def fetch(url, open_url=urllib.request.urlopen) -> dict | None:
    """The picture as Claude takes it, or None when it can't be had."""
    if not isinstance(url, str) or not HOSTS.match(url):
        return None
    try:
        with open_url(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as answer:
            kind = str(answer.headers.get("Content-Type", "")).split(";")[0].strip().lower()
            data = answer.read(MOST + 1)
    except (OSError, ValueError) as error:
        print(f"[pictures] not fetched: {error} {url[:200]}", flush=True)
        return None
    if kind not in KINDS or not data or len(data) > MOST:
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.b64encode(data).decode()}}


def numbered(blocks: list[dict], text: str) -> list[dict]:
    """A message for Claude: each picture under its number, then the text that names them."""
    return [part for n, block in enumerate(blocks, 1)
            for part in ({"type": "text", "text": f"(image {n}):"}, block)] + [{"type": "text", "text": text}]
