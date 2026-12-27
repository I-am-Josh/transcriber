import base64
import io

import pictures

WEBP = "https://azcdn.convose.com/abc"


def opened(kind="image/webp", data=b"pic", asked=None):
    def open_url(request, timeout):
        if asked is not None:
            asked.append(request.full_url)
        answer = io.BytesIO(data)
        answer.headers = {"Content-Type": kind}
        return answer
    return open_url


def test_a_picture_from_convose_is_fetched_for_claude():
    block = pictures.fetch(WEBP, opened())
    assert block == {"type": "image", "source": {
        "type": "base64", "media_type": "image/webp", "data": base64.b64encode(b"pic").decode()}}


def test_nothing_is_fetched_from_anywhere_else():
    asked = []
    for url in ("http://azcdn.convose.com/a", "https://127.0.0.1:8791/direct", "https://convose.com.evil.test/a",
                "https://evil.test/azcdn.convose.com", "file:///etc/passwd", None, 3):
        assert pictures.fetch(url, opened(asked=asked)) is None
    assert asked == []


def test_a_gif_people_pick_counts_too():
    assert pictures.fetch("https://media2.giphy.com/media/x/200.gif", opened("image/gif")) is not None


def test_what_claude_cant_read_is_left_out():
    assert pictures.fetch(WEBP, opened("text/html")) is None
    assert pictures.fetch(WEBP, opened(data=b"x" * (pictures.MOST + 1))) is None

    def fails(request, timeout):
        raise OSError("gone")
    assert pictures.fetch(WEBP, fails) is None
