"""Claude's voice in the call: what it writes in the meeting notes, spoken.

The words are turned into speech on this Mac (the built-in `say`, free), and
handed to a browser tab that sits in the Convose call as a participant: the
bot tab in convose-web, opened with ?bot=1&voice=claude. That tab asks this
little local server for the next thing to say and plays it into the call
through its made-up microphone. Nothing is spoken unless such a tab is asking.
"""
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8791  # the bot tab looks here; keep in step with convose-web's src/bot/claudeVoice.js
VOICE = "Samantha"  # any name from `say -v '?'`
RATE = 16000  # what the bot tab's microphone takes: 16 kHz mono 16-bit
WAIT = 20  # seconds a tab's request waits for something to say
LISTENER_GONE = WAIT + 10  # no request for this long: no tab is listening
LOCAL = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$")
# "src/bot/elevenLabs.js:108" is better said as "elevenLabs.js".
PATH = re.compile(r"(?:[\w.-]+/)+([\w-]+\.\w+)(?::\d+)?")


def speakable(text: str) -> str:
    return PATH.sub(r"\1", text)


def synthesize(text: str, run=subprocess.run) -> bytes:
    """`text` as 16 kHz mono 16-bit PCM."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "speech.wav"
        run(
            ["say", "-v", VOICE, "-o", str(path), "--file-format=WAVE", f"--data-format=LEI16@{RATE}", speakable(text)],
            check=True,
            timeout=60,
        )
        with wave.open(str(path)) as audio:
            return audio.readframes(audio.getnframes())


class Voice:
    def __init__(self, synthesize=synthesize, clock=time.time):
        self.synthesize = synthesize
        self.clock = clock
        self.speech = queue.Queue()  # PCM waiting for the tab
        self.last_asked = 0.0  # when a tab last asked for something to say
        self.server = None

    def start(self) -> bool:
        """Start answering the bot tab. False if the port is taken."""
        if self.server is not None:
            return True
        voice = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                origin = self.headers.get("Origin", "")
                if self.path != "/speech" or (origin and not LOCAL.match(origin)):
                    self.send_error(404)
                    return
                pcm = voice.next_speech(WAIT)
                self.send_response(200 if pcm else 204)
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(pcm or b"")))
                self.end_headers()
                try:
                    self.wfile.write(pcm or b"")
                except OSError:
                    pass  # the tab went away

            def log_message(self, *args):
                pass

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        except OSError as error:
            print(f"[voice] can't listen on port {PORT}: {error}", flush=True)
            return False
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return True

    def connected(self) -> bool:
        """A bot tab is asking for things to say."""
        return self.clock() - self.last_asked < LISTENER_GONE

    def next_speech(self, wait: float) -> bytes | None:
        self.last_asked = self.clock()
        try:
            pcm = self.speech.get(timeout=wait)
        except queue.Empty:
            pcm = None
        self.last_asked = self.clock()
        return pcm

    def say(self, text: str) -> bool:
        """Speak `text` in the call. False if no tab is there to speak it."""
        if self.server is None or not self.connected():
            return False
        try:
            self.speech.put(self.synthesize(text))
        except (OSError, subprocess.SubprocessError, wave.Error, EOFError) as error:
            print(f"[voice] couldn't make speech: {error}", flush=True)
            return False
        return True

    def forget(self):
        """Drop anything not yet spoken (Claude was dismissed)."""
        while True:
            try:
                self.speech.get_nowait()
            except queue.Empty:
                return
