"""Pictures people send on Convose, for Claude to look at."""
import base64
import re
import urllib.request

# Where Convose keeps them, and the GIFs people pick. Whoever writes to Claude chooses
# the address, so nothing else is ever fetched.
HOSTS = re.compile(r"https://(?:[\w-]+\.)*(?:convose\.com|giphy\.com|tenor\.com)/")
KINDS = ("image/webp", "image/jpeg", "image/png", "image/gif")  # what Claude can read
MOST = 4_000_000  # bytes


def download(url, open_url=urllib.request.urlopen) -> tuple[str, bytes] | None:
    """What kind of file someone sent, and the file, or None when it can't be had."""
    if not isinstance(url, str) or not HOSTS.match(url):
        return None
    try:
        with open_url(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as answer:
            kind = str(answer.headers.get("Content-Type", "")).split(";")[0].strip().lower()
            data = answer.read(MOST + 1)
    except (OSError, ValueError) as error:
        print(f"[file they sent] not fetched: {error} {url[:200]}", flush=True)
        return None
    return (kind, data) if data and len(data) <= MOST else None


def fetch(url, open_url=urllib.request.urlopen) -> dict | None:
    """The picture as Claude takes it, or None when it can't be had."""
    kind, data = download(url, open_url) or (None, b"")
    if kind not in KINDS:
        return None
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.b64encode(data).decode()}}


def numbered(blocks: list[dict], text: str) -> list[dict]:
    """A message for Claude: each picture under its number, then the text that names them."""
    return [part for n, block in enumerate(blocks, 1)
            for part in ({"type": "text", "text": f"(image {n}):"}, block)] + [{"type": "text", "text": text}]
