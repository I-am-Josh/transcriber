# Meeting Notes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "Start meeting notes" menu item that opens a live, copyable transcript window of both sides of a call (Me = mic, Them = system audio), offering Save… / Delete / Cancel when closed.

**Architecture:** A small Swift helper (`SystemAudioTap.swift`) records all system audio through a Core Audio process tap and streams 16 kHz mono float32 to stdout. Python splits each stream (mic, system) into utterances at pauses (`speech.py`), the existing worker thread transcribes them between dictations, `meeting.py` removes speaker echo and keeps lines in time order, and `meeting_window.py` shows them in an ordinary dark window.

**Tech Stack:** Python 3.12, PyObjC (AppKit), numpy, parakeet-mlx, sounddevice; Swift 6.3 (`swiftc`), Core Audio process taps (macOS 14.2+); pytest (new dev dependency).

**Spec:** `docs/superpowers/specs/2026-12-02-meeting-notes-design.md`

## Global Constraints

- Fully offline. No new runtime dependencies besides the Swift helper; pytest is dev-only.
- macOS 14.2+ (machine is macOS 26.5, arm64). No Screen Recording permission, no BlackHole.
- All MLX/model calls stay on the single worker thread (`Dictation.work`). UI work only on the main thread (`AppHelper.callAfter`).
- Dictation (hold fn) keeps priority: a meeting may delay the start of a dictation by at most one utterance's transcription.
- Model stays loaded for the whole meeting.
- Mic audio **always** goes into the meeting as Me, including while fn is held.
- Line format: `[14:32] Them: …` / `[14:32] Me:   …` (label padded so text aligns). `words.txt` fixes apply.
- Nothing is written to disk unless the user picks Save…. No backup, no crash recovery.
- Saved file: default name `Meeting 2026-12-02 14.30.txt`; first line `Meeting — Wednesday 2 December 2026, 14:30`; last line `Ended 15:12 (42 min)`; save panel starts on the Desktop.
- Silent-other-side message, once per meeting, in the window and the menu status: `Not hearing the other side of the call. If they're talking, turn on Transcriber in System Settings → Privacy & Security → Screen & System Audio Recording.`
- Code style: plain functions/classes, comments explain *why*, user-facing text in plain words. Micro-commit after every task (commit messages in the repo's style: `feat:`/`fix:`/`chore:` + a plain-words sentence, ending with the `Co-Authored-By` line).

## Review Focus

1. **Other side never heard** (permission not granted, helper not built, helper crashing): the warning appears within ~60 s and Me keeps recording. → Task 3 manual check + Task 6 `test_silence_watch_*`.
2. **Holding fn while meeting lines are queued**: dictation starts at once and types correctly; backlog catches up afterwards. → Task 6 manual check 4.
3. **AirPods connect / Mac sleeps mid-meeting**: helper exits, is restarted, Them keeps appearing. → Task 4 `test_restarts_after_exit` + Task 6 manual check 5.
4. **Closing the window while utterances are still queued or the model is still loading**: it waits ("Finishing…"), then asks; it never asks with lines missing and never hangs. → Task 6 manual check 6.
5. **Scrolled up to copy while new lines arrive**: the view and the selection stay put; following resumes once scrolled back to the bottom. → Task 5 manual check 3.

---

## File structure

| File | Responsibility |
|---|---|
| `speech.py` (new) | Pure audio logic: `speech_level`, `speech_start` (moved from `dictate.py`), `Segmenter`. numpy only. |
| `meeting.py` (new) | Pure text logic: `Line`, `is_echo`, `format_line`, `Transcript`, saved-file text and default name. stdlib only. |
| `SystemAudioTap.swift` (new) | Helper binary: process tap → 16 kHz mono float32 on stdout. |
| `system_audio.py` (new) | `SystemAudio`: runs the helper, reads it, restarts it, reports errors. No AppKit. |
| `meeting_window.py` (new) | `MeetingWindow`: the AppKit window, close flow, save panel. |
| `dictate.py` | Imports the above; `Meeting` controller; worker, mic, menu, quit wiring. |
| `build_app.sh` | Compiles the helper to `build/system-audio-tap`; adds `NSAudioCaptureUsageDescription`. |
| `tests/test_speech.py`, `tests/test_meeting.py`, `tests/test_system_audio.py` (new) | pytest. |
| `pyproject.toml`, `.gitignore`, `README.md` | pytest dev dep + `pythonpath`; ignore `build/`; docs. |

---

### Task 1: Speech segmenter (`speech.py`)

**Model:** Sonnet.

**Files:**
- Create: `speech.py`, `tests/test_speech.py`
- Modify: `dictate.py:41-87` (move constants, `speech_level`, `speech_start` out; import them), `pyproject.toml`

**Interfaces:**
- Produces (in `speech.py`): `SAMPLE_RATE = 16_000`, `FRAME = SAMPLE_RATE // 20`, `SPEECH_ABOVE_NOISE`, `SPEECH_LEVEL_MIN`, `SPEECH_LEVEL_MAX`, `SPEECH_FRAMES`, `PRE_ROLL`, `MIN_SECONDS = 0.3` (all values unchanged from `dictate.py`), plus `PAUSE_SECONDS = 0.7`, `MAX_UTTERANCE_SECONDS = 30`, `CUT_SEARCH_SECONDS = 5`.
- `speech_level(noise: float | None) -> float`, `speech_start(audio, level) -> int | None` — moved verbatim.
- `Utterance(NamedTuple)`: `speaker: str`, `start: float` (Unix time), `end: float`, `audio: np.ndarray` (float32).
- `class Segmenter(speaker: str)`: `feed(chunk: np.ndarray, now: float) -> list[Utterance]` (`now` = Unix time at the chunk's last sample); `flush(now: float) -> list[Utterance]` (ends the open utterance, if ≥ `MIN_SECONDS`); property `open_since -> float | None` (start time of the utterance in progress).

- [ ] **Step 1: Set up pytest.** `uv add --dev pytest`; add to `pyproject.toml`:
  ```toml
  [tool.pytest.ini_options]
  pythonpath = ["."]
  testpaths = ["tests"]
  ```

- [ ] **Step 2: Write the failing tests** in `tests/test_speech.py`, building audio from helpers `quiet(seconds)` (noise, amplitude 1e-4, seeded) and `talk(seconds)` (440 Hz sine, amplitude 0.1), fed in 10 ms chunks with `now` advancing from `T0 = 1_700_000_000.0`:
  - `test_one_utterance_after_pause`: quiet 2 s + talk 1 s + quiet 1 s → exactly one `Utterance`, `speaker == "Me"`, `abs(u.start - (T0 + 2)) < 0.2`, `0.9 < len(u.audio)/SAMPLE_RATE < 1.6`.
  - `test_short_gap_keeps_one_line`: quiet 2 + talk 1 + quiet 0.4 + talk 1 + quiet 1 → one utterance.
  - `test_long_gap_splits`: quiet 2 + talk 1 + quiet 1 + talk 1 + quiet 1 → two utterances.
  - `test_max_length_cut`: quiet 2 + talk 35 (with a 0.3 s quiet dip at 27 s) + quiet 1 → two utterances; first `len(audio)/SAMPLE_RATE <= 30`, and its end is within 0.5 s of the dip (cut at the quietest point).
  - `test_too_short_dropped`: quiet 2 + talk 0.1 + quiet 1 → none.
  - `test_open_since_and_flush`: quiet 2 + talk 1 (no trailing quiet) → `feed` returned nothing, `open_since` ≈ `T0 + 2` (±0.2); `flush(now)` returns one utterance and `open_since` becomes `None`.
  - `test_digital_silence_floor`: exact zeros 2 s + talk 1 + zeros 1 → one utterance (system audio's floor is 0; `speech_level` clamps to `SPEECH_LEVEL_MIN`).

- [ ] **Step 3: Run them and see them fail:** `uv run pytest tests/test_speech.py -v` → `ModuleNotFoundError: No module named 'speech'`.

- [ ] **Step 4: Implement `speech.py`.** Move the constants, `speech_level` and `speech_start` from `dictate.py` (keep their comments) and import them back into `dictate.py` (`from speech import ...`), so dictation is unchanged. `Segmenter` works frame by frame (`FRAME` = 50 ms):
  - Idle: keep the last `PRE_ROLL + SPEECH_FRAMES*FRAME` samples and the last 3 s of frame RMS values (the background). `level = speech_level(p20 of background)` once there are ≥ 10 frames, else `speech_level(None)`. `SPEECH_FRAMES` loud frames in a row start an utterance that includes the pre-roll.
  - Talking: a frame counts as quiet when its RMS ≤ the level fixed at the utterance's start. `PAUSE_SECONDS` of quiet ends it; trailing quiet beyond 0.2 s is trimmed. At `MAX_UTTERANCE_SECONDS`, cut at the quietest frame in the last `CUT_SEARCH_SECONDS`, emit up to there, and the rest carries on as a new utterance.
  - Times: a sample's Unix time = `now - (samples fed after it) / SAMPLE_RATE`.
  - Emit only utterances ≥ `MIN_SECONDS`.

- [ ] **Step 5: Run the tests and see them pass:** `uv run pytest -v` → all pass. Then `uv run python -c "import dictate"` → no error.

- [ ] **Step 6: Commit** `speech.py tests/test_speech.py dictate.py pyproject.toml uv.lock`: `feat: split speech into lines at pauses, ready for meeting notes`.

---

### Task 2: Transcript logic (`meeting.py`)

**Model:** Sonnet.

**Files:**
- Create: `meeting.py`, `tests/test_meeting.py`

**Interfaces:**
- Produces: `Line(NamedTuple)`: `speaker: str` (`"Me"`/`"Them"`), `start: float`, `end: float`, `text: str`.
- `ECHO_MATCH = 0.6`, `ECHO_SLACK = 1.5` (seconds).
- `is_echo(me: Line, them: Line) -> bool`: times overlap (with `ECHO_SLACK` either side) **and** at least `ECHO_MATCH` of Me's words (lowercased, punctuation stripped) appear in Them's words. Empty Me text → `False`.
- `format_line(line: Line) -> str`: `f"[{HH:MM}] {line.speaker + ':':<5} {line.text}"` in local time → `"[14:31] Me:   Yeah"`, `"[14:31] Them: Great."`.
- `class Transcript`:
  - `lines: list[Line]` — shown lines, in start-time order.
  - `add(line: Line) -> None` — Them: shown at once; any held Me line that `is_echo` of it is dropped. Me: dropped if it `is_echo` of a shown Them line, otherwise held.
  - `release(them_open_since: float | None) -> None` — shows held Me lines that can no longer be matched: `them_open_since is None` or `me.end + ECHO_SLACK < them_open_since`.
  - `release_all() -> None` — shows every held Me line (used when the meeting ends).
  - `take_new() -> list[tuple[int, Line]]` — lines shown since the last call, each with the index it was inserted at in `lines` at that moment, in insertion order (applying them in order to a list reproduces `lines`).
  - `save_text(started: datetime, ended: datetime) -> str` — header line, blank line, `format_line` per line, blank line, footer, trailing newline.
- `default_file_name(started: datetime) -> str` → `"Meeting 2026-12-02 14.30.txt"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_meeting.py` (times built from a fixed local `datetime(2026, 12, 2, 14, 30)`):
  - `test_echo_detected`: Them `"So about the release next week"` 0–3 s, Me `"about the release next week"` 0.2–3.1 s → `True`.
  - `test_echo_needs_overlap`: same texts, Me at 10–13 s → `False`.
  - `test_echo_needs_matching_words`: Me `"Yeah I've got the artwork ready"` overlapping → `False`.
  - `test_format_line`: `"[14:31] Me:   Yeah"` and `"[14:31] Them: Great."`.
  - `test_them_then_echo_me_dropped`: add Them, add echo Me, `release(None)` → `lines` has only Them.
  - `test_me_then_echo_them_dropped`: add echo Me (held), add Them → only Them, even after `release(None)`.
  - `test_me_held_while_them_open`: add Me (end 5) → `release(them_open_since=4.0)` → `lines == []`; `release(None)` → Me shown.
  - `test_lines_in_start_order_and_indices`: add Them(start 10), add Me(start 8, not echo), `release(None)` → `lines` = [Me, Them]; `take_new()` == `[(0, Them), (0, Me)]`; second `take_new()` == `[]`.
  - `test_save_text`: two lines, started 14:30, ended 15:12 → exactly
    ```
    Meeting — Wednesday 2 December 2026, 14:30

    [14:30] Them: Hi.
    [14:31] Me:   Hello.

    Ended 15:12 (42 min)
    ```
    (plus trailing newline).
  - `test_default_file_name`: `"Meeting 2026-12-02 14.30.txt"`.

- [ ] **Step 2: Run and see them fail:** `uv run pytest tests/test_meeting.py -v` → `ModuleNotFoundError`.
- [ ] **Step 3: Implement `meeting.py`** to the interfaces above (`bisect` on `start` for insertion).
- [ ] **Step 4: Run and see them pass:** `uv run pytest -v` → all pass.
- [ ] **Step 5: Commit** `meeting.py tests/test_meeting.py`: `feat: meeting transcript keeps lines in order and drops speaker echo`.

---

### Task 3: System audio helper (`SystemAudioTap.swift`) and build

**Model:** Opus (Core Audio API with little room for guessing).

**Files:**
- Create: `SystemAudioTap.swift`
- Modify: `build_app.sh`, `.gitignore` (add `build/`)

**Interfaces:**
- Produces: executable `build/system-audio-tap` (project folder, outside the app bundle, so changing it needs no app rebuild; TCC attributes it to the parent app). Protocol: raw little-endian **float32, mono, 16 000 Hz** on stdout, continuously, until killed (SIGTERM), stdout closes (EPIPE → exit 0), or the default output device changes (exit 3, so the caller restarts it on the new device). Setup failures: one line on stderr, exit 2. No other stdout output.

- [ ] **Step 1: Write the helper.** Single file, no package. Sequence:
  1. `CATapDescription(monoGlobalTapButExcludeProcesses: [])`, `isPrivate = true`, `muteBehavior = .unmuted`; `AudioHardwareCreateProcessTap(desc, &tapID)`.
  2. Read the tap's format via `kAudioTapPropertyFormat` (`AudioStreamBasicDescription`).
  3. Default output device (`kAudioHardwarePropertyDefaultOutputDevice`) and its UID (`kAudioDevicePropertyDeviceUID`).
  4. `AudioHardwareCreateAggregateDevice` with: name `"Transcriber System Audio"`, new UUID UID, `kAudioAggregateDeviceIsPrivateKey: true`, `kAudioAggregateDeviceIsStackedKey: false`, `kAudioAggregateDeviceTapAutoStartKey: true`, `kAudioAggregateDeviceMainSubDeviceKey: outputUID`, `kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]]`, `kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: desc.uuid.uuidString, kAudioSubTapDriftCompensationKey: true]]`.
  5. `AudioDeviceCreateIOProcIDWithBlock` on a serial queue; in the block wrap the input buffer list in an `AVAudioPCMBuffer` (tap format) and convert with an `AVAudioConverter` to `AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000, channels: 1, interleaved: false)`; write the samples with `FileHandle.standardOutput.write`. `AudioDeviceStart`.
  6. Listen for `kAudioHardwarePropertyDefaultOutputDevice` changes → clean up, exit 3. `signal(SIGPIPE, SIG_IGN)`; a failed write → clean up, exit 0. SIGTERM (via `DispatchSource.makeSignalSource`) → clean up (stop, destroy IOProc, `AudioHardwareDestroyAggregateDevice`, `AudioHardwareDestroyProcessTap`), exit 0.
  7. Any failing `OSStatus` during setup → `"system-audio-tap: <step> failed (<status>)"` on stderr, exit 2.
  8. `dispatchMain()`.

- [ ] **Step 2: Build it into `build/`.** In `build_app.sh`, before the app is built: `mkdir -p "$HERE/build"` and `swiftc -O -o "$HERE/build/system-audio-tap" "$HERE/SystemAudioTap.swift"`. Add to the Info.plist heredoc:
  ```xml
  <key>NSAudioCaptureUsageDescription</key>
  <string>Transcriber writes down the other side of your calls for meeting notes, on this Mac.</string>
  ```
  Add `build/` to `.gitignore`. Run only the `swiftc` line now (don't rebuild the app yet; Task 6 does that once).
  Expected: `build/system-audio-tap` exists, no warnings-as-errors.

- [ ] **Step 3: Check it hears system audio.** Run:
  ```bash
  (sleep 1; afplay /System/Library/Sounds/Glass.aiff) & ./build/system-audio-tap > "$TMPDIR/tap.raw" & P=$!; sleep 4; kill $P
  uv run python -c "import numpy as np; a=np.fromfile('$TMPDIR/tap.raw',dtype='<f4'); print(len(a)/16000, float(np.abs(a).max()))"
  ```
  Expected: about `4.0` seconds and a max well above `0.01`. The first run makes macOS ask to allow the terminal to record system audio: **ask the user to click Allow** (and re-run). If the max is exactly `0.0`, permission is missing; that's the case the app's warning covers.

- [ ] **Step 4: Check it exits cleanly.** `./build/system-audio-tap | head -c 64000 > /dev/null; sleep 1; pgrep -f system-audio-tap` → nothing (it exited when the pipe closed). `./build/system-audio-tap > /dev/null & sleep 1; kill $!; wait $!; echo $?` → `0`, and `pgrep -f system-audio-tap` → nothing.

- [ ] **Step 5: Commit** `SystemAudioTap.swift build_app.sh .gitignore`: `feat: helper that records what the Mac plays, for the other side of meeting calls`.

---

### Task 4: Helper runner (`system_audio.py`)

**Model:** Sonnet.

**Files:**
- Create: `system_audio.py`, `tests/test_system_audio.py`

**Interfaces:**
- Consumes: the protocol from Task 3.
- Produces: `HELPER = pathlib.Path(__file__).with_name("build") / "system-audio-tap"`; `RESTART_AFTER = 2.0` (seconds).
  `class SystemAudio(on_audio: Callable[[np.ndarray, float], None], on_problem: Callable[[str], None], command: list[str] | None = None)`:
  - `start()`: starts a reader thread that runs `command or [str(HELPER)]`, reads stdout in 1600-sample (100 ms) blocks, calls `on_audio(samples_float32, time.time())`. When the process ends it waits `RESTART_AFTER` and starts it again, until `stop()`.
  - `on_problem(text)` is called (from the reader thread) with the helper's last stderr line when it exits with status 2, or `"The meeting notes helper is missing. Run ./build_app.sh."` when `HELPER` doesn't exist. Exit 0 / 3 are normal restarts and report nothing. Each distinct text is reported only once per `SystemAudio`.
  - `stop()`: stops restarting, terminates the process (`terminate()`, then `kill()` after 1 s), joins the thread.

- [ ] **Step 1: Write the failing tests** in `tests/test_system_audio.py`, using fake helpers as `[sys.executable, "-c", ...]`:
  - `test_reads_samples`: fake writes `np.ones(3200, '<f4').tobytes()` then sleeps → within 2 s `on_audio` has received 3200 samples, all `1.0`.
  - `test_restarts_after_exit`: fake writes 1600 samples and exits 3 → after ~2.5 s `on_audio` has been called at least twice; `on_problem` never called.
  - `test_reports_setup_failure_once`: fake prints `system-audio-tap: tap failed (-1)` to stderr and exits 2 → after two restarts `on_problem` called exactly once with that text.
  - `test_missing_helper`: `command=["/nonexistent/system-audio-tap"]` → `on_problem` called once with the "missing" text.
  - `test_stop_ends_process`: fake sleeps forever → `stop()` returns within 2 s and the process has exited.
  (Patch `RESTART_AFTER` to `0.2` in tests to keep them fast.)
- [ ] **Step 2: Run and see them fail:** `uv run pytest tests/test_system_audio.py -v`.
- [ ] **Step 3: Implement `system_audio.py`.** Read with `proc.stdout.read(6400)`, carrying a partial sample over to the next read; read stderr on its own thread (or after exit) so a chatty helper can't block.
- [ ] **Step 4: Run and see them pass:** `uv run pytest -v`.
- [ ] **Step 5: Commit** `system_audio.py tests/test_system_audio.py`: `feat: keep the system audio helper running and say when it can't`.

---

### Task 5: Meeting window (`meeting_window.py`)

**Model:** Opus (AppKit details: sheets, scrolling, selection).

**Files:**
- Create: `meeting_window.py`

**Interfaces:**
- Consumes: `Line`, `format_line` (Task 2).
- Produces: `class MeetingWindow(on_close_requested: Callable[[], None])` — main thread only:
  - `open(started: datetime)` — shows and brings to front; title `Meeting notes — 14:30 · 0:00`, elapsed updated every second.
  - `insert(index: int, line: Line)` — inserts `format_line(line)` as paragraph `index`.
  - `set_status(text: str | None)` — dim line under the transcript; `None` hides it.
  - `ask_save(text: str, file_name: str, on_done: Callable[[str], None])` — sheet alert **Save…** / **Delete** / **Cancel**. Save… opens an `NSSavePanel` sheet (`directoryURL` = `~/Desktop`, `nameFieldStringValue = file_name`, allowed type plain text), writes `text` UTF-8. `on_done("saved" | "deleted" | "cancelled")`; cancelling the save panel → `"cancelled"`. On write failure, show an alert with the error and → `"cancelled"`.
  - `close()` — really closes it (stops the timer).
  - `front()` — brings it to the front.
  - The red close button and Cmd+W call `on_close_requested()` and do **not** close (`windowShouldClose_` returns `False`); the controller decides.

- [ ] **Step 1: Build the window.** `NSWindow` titled | closable | miniaturizable | resizable, normal level, `NSAppearanceNameDarkAqua`, background `CGColorCreateGenericGray(0.08, 0.97)` like `Overlay`, initial content size 720×520, min 360×200, `setFrameAutosaveName_("MeetingNotes")`, `setReleasedWhenClosed_(False)`. Inside: `NSScrollView` + `NSTextView` (not editable, selectable, no background, `textContainerInset` 18×18), text `systemFontOfSize_(15)` in white, paragraph style with `headIndent` equal to the width of `"[00:00] Them: "` so wrapped lines align, 6 pt paragraph spacing. Status label: `systemFontOfSize_(13)`, white at 45 %, below the scroll view.
- [ ] **Step 2: Follow the bottom only when at the bottom.** In `insert`, before editing, note whether the visible rect's max Y is within 20 pt of the document height; insert via `textStorage().insertAttributedString_atIndex_` at the character offset of paragraph `index` (keep a list of paragraph lengths); after, `scrollRangeToVisible_` the end only if it was at the bottom. NSTextView shifts the selection itself on inserts before it.
- [ ] **Step 3: Manual check with a demo.** Add `if __name__ == "__main__":` demo: opens the window, inserts a fake line every 0.5 s (alternating Me/Them, sometimes at index 0), `set_status("Loading the model…")` for 3 s, `on_close_requested` → `ask_save(...)`, print the result and quit. Run `uv run meeting_window.py` and check:
  1. Window looks like the dictation box family, goes behind other windows, resizes, wrapped lines indent under the text.
  2. Lines inserted at index 0 appear at the top without disturbing the rest.
  3. Scroll up and select text while lines arrive: view and selection stay; Cmd+C copies it; scrolling back to the bottom resumes following.
  4. Close → Save… writes a file on the Desktop with the text; Delete closes; Cancel keeps it open; cancelling the save panel keeps it open.
  5. Reopen the demo: window comes back at the size/position you left it.
  Use the `run` skill or screenshots to verify; ask the user to look if needed.
- [ ] **Step 4: Commit** `meeting_window.py`: `feat: meeting notes window you can read and copy from while the call goes on`.

---

### Task 6: Wire it together in `dictate.py`, rebuild, document

**Model:** Opus (threading between audio, worker and UI).

**Files:**
- Modify: `dictate.py` (`Dictation.__init__`, `on_audio`, `work`, `MenuBar`, `MenuActions`, `AppDelegate`, `main`), `README.md`
- Modify: `meeting.py`, `tests/test_meeting.py` (`SilenceWatch`)

**Interfaces:**
- Consumes: `Segmenter`, `Utterance` (Task 1); `Line`, `Transcript`, `default_file_name` (Task 2); `SystemAudio` (Task 4); `MeetingWindow` (Task 5).
- Produces in `meeting.py` (pure, tested without AppKit):
  - `SILENCE_WARN_SECONDS = 60`.
  - `class SilenceWatch(started: float)`: `feed(chunk: np.ndarray, now: float) -> bool` and `stale(now: float) -> bool` — `True` once (then never again) when, `SILENCE_WARN_SECONDS` after `started`, every sample seen was exactly `0.0` or no audio arrived at all.
- Produces in `dictate.py`:
  - `class Meeting`: owns `started: datetime`, two `Segmenter`s (`"Me"`, `"Them"`), a raw-audio `queue.Queue` and a segmenting thread, `utterances: queue.Queue[Utterance]`, `Transcript`, `SystemAudio`, `SilenceWatch`, `finishing: bool`.
    - `feed(speaker, chunk, now)` — from the mic callback / `SystemAudio`; just enqueues.
    - Segmenting thread: feeds segmenters, puts utterances in `utterances` and `dictation.events.put("meeting")`; checks `SilenceWatch` (on Them audio and once a second) → shows the silent-other-side message once.
    - `finish()` — main thread: `finishing = True`, flushes both segmenters (via the segmenting thread) and posts `"meeting"`; when the worker has emptied `utterances` while `finishing`, it calls `transcript.release_all()`, pushes the last lines, and calls back on the main thread to `ask_save`.
    - `SystemAudio`'s `on_problem(text)` → window status and menu status show `text` (once per text; `SystemAudio` already dedupes).
    - `end()` — stops `SystemAudio` and the segmenting thread.
- Worker (`Dictation.work`): while a meeting exists, the model never unloads (`timeout` for the idle get is `None` unless utterances are waiting, then `0`). On `queue.Empty` or `"meeting"`, transcribe **one** queued utterance — Them before Me — with `fix_words(transcribe(...), load_words())`, `transcript.add(...)`, `transcript.release(them_segmenter.open_since)`, then push `transcript.take_new()` to the window via `ui(...)`; `mx.clear_cache()` after each. Then go back to `events.get`, so a `"start"` from fn is handled next. A meeting started before the model is ready just queues; `"meeting_start"` makes the worker load the model if needed and sets the window status `"Loading the model…"` / `None`.
- Mic: `on_audio` also calls `meeting.feed("Me", chunk.copy(), time.time())` whenever a meeting exists, regardless of `self.recording`.
- Menu: item `Start meeting notes` (action `meetingNotes:`) above `Edit word list…`, titled `Show meeting notes` while a meeting runs (action brings the window to front). Icon: `waveform` while a meeting runs and fn isn't held; `mic.fill` while fn is held; `mic` otherwise.
- Close flow: window close → if `transcript.lines` empty and nothing queued → `end()`, `close()`, no question. Else `set_status("Finishing…")`, `finish()`, then `ask_save(transcript.save_text(started, now), default_file_name(started), ...)`: `"saved"`/`"deleted"` → `end()`, `close()`, meeting = `None`, overlay notice `Meeting notes saved` / nothing; `"cancelled"` → `finishing = False`, status `None`, keep going.
- Quit: `AppDelegate.applicationShouldTerminate_` → no meeting: `NSTerminateNow`. Meeting: run the close flow and return `NSTerminateLater`; reply `True` after saved/deleted, `False` after cancelled.

- [ ] **Step 1: Write the failing tests** in `tests/test_meeting.py` for `SilenceWatch`, with fake `now` (`started = T0`):
  - `test_silence_watch_warns_on_zeros`: zeros for 61 s → `feed` returns `True` exactly once.
  - `test_silence_watch_quiet_on_sound`: one non-zero sample at 10 s, zeros after → never `True`.
  - `test_silence_watch_warns_when_nothing_arrives`: no feeds, `stale(t0 + 61)` → `True`, then `False`.
- [ ] **Step 2: Run and see them fail;** implement `SilenceWatch` in `meeting.py`; run `uv run pytest -v` → all pass.
- [ ] **Step 3: Implement the wiring** in `dictate.py` as described above.
- [ ] **Step 4: Rebuild the app** (`./build_app.sh`) — tell the user first that macOS will ask again for Accessibility and Microphone, and now System Audio Recording. Launch Transcriber.
- [ ] **Step 5: Manual end-to-end checks** with the user (needs real audio; ask them to do the parts only a person can):
  1. Start meeting notes → window opens, "Loading the model…" then clears. Play a YouTube talk → Them lines appear within ~2 s of each pause, timestamps right.
  2. Talk into the mic with headphones → Me lines; order by time; `words.txt` fixes applied.
  3. Speakers on, play speech → Them lines only, no duplicate Me lines.
  4. During a meeting with lines queued, hold fn and dictate into TextEdit → typed at once and correctly; those words also appear as Me in the window.
  5. Mid-meeting, switch output (connect AirPods or pick another output) → Them lines continue after a few seconds.
  6. Close right after talking → "Finishing…", then Save…/Delete/Cancel; Save… writes `Meeting 2026-12-02 HH.MM.txt` on the Desktop with header, lines and `Ended … (N min)`; Cancel keeps recording; Delete closes.
  7. Cmd+Q during a meeting → same question; Cancel keeps the app running.
  8. Turn off System Audio Recording for Transcriber in System Settings, start a meeting → the silent-other-side message appears in the window within ~60 s; Me still recorded.
  9. Fn dictation with no meeting behaves exactly as before; the model still unloads when idle.
  Check `~/Library/Logs/Transcriber.log` for tracebacks.
- [ ] **Step 6: README.** Add a "Meeting notes" section (menu item, window, Save/Delete on close, System Audio Recording permission, `./build_app.sh` builds the helper) and the new permission to "Permissions (first run)".
- [ ] **Step 7: Commit** in micro-commits: `meeting.py tests/test_meeting.py` right after Step 2 (`feat: notice when the other side of a call is never heard`); `dictate.py` → `feat: meeting notes — both sides of a call in a window, saved only if you choose`; `README.md` → `docs: how meeting notes work and the new permission`.
