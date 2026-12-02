# Meeting notes — design

## Intent

Transcriber today is hold-fn-to-dictate: mic only, offline, Parakeet on MLX.
The user wants it to also take **meeting notes**: during a call (Google Meet,
Discord, whatever) it writes down both sides — their own voice from the mic and the
other person's voice from the Mac's audio output — labelled **Me** and
**Them**, saved inside the app so past meetings can be reopened from the menu
bar. During calls the Mac is otherwise idle, so memory use is not a concern.

## Goals

- Start and stop meeting notes from the menu bar icon.
- Capture the other side of the call from system audio with **no extra
  installs** and stay fully offline.
- A plain-text transcript, written line by line as the meeting goes, with
  timestamps and Me/Them labels. Stopping or quitting finishes every pending
  line; a crash loses at most the lines not yet written (up to one utterance,
  ~30 s, per side — accepted, *builder's call after review*; no audio spooling).
- A **Meetings** submenu listing recent meetings; clicking one opens it.
- Dictation (hold fn) keeps working during a meeting.

## Non-goals

- Summaries, action items, any LLM step.
- Telling apart several remote people (everyone on the far side is "Them").
- Capturing only the call app (all system audio is captured; the Mac is idle
  during calls, so stray sounds are accepted).
- Detecting whether the user is muted in the call app; auto-starting on calls;
  editing transcripts inside the app.

## Anti-goals (failure even if it "works")

- The other person's words appearing twice (as Them and again as Me) when the
  call is on speakers.
- Dictation becoming noticeably slower or less reliable because a meeting is
  running.
- A meeting silently recording nothing from the other side (e.g. permission
  missing, helper died) without the user being told.
- Needing BlackHole, Screen Recording permission or any cloud service.

## Constraints

- macOS 26 on Apple Silicon; Swift 6.3 (`swiftc`) is available via the
  command line tools. Core Audio process taps need macOS 14.2+.
- PyObjC has no CoreAudio bindings, so system audio capture needs native code.
- The app is `launcher.c` embedding Python and running `dictate.py` from the
  project folder; `build_app.sh` builds it. Rebuilding resets permissions, so
  the helper and any Info.plist changes should land in one rebuild.
- All MLX work happens on the single worker thread (`Dictation.work`).
- Keep the existing code style: plain functions/classes in `dictate.py`,
  comments that explain *why*, user-facing text in plain words.

## Approaches considered

1. **Swift helper using a Core Audio process tap — chosen.** No install, one
   "System Audio Recording" permission prompt, Apple's intended API for this.
   Costs a small Swift file built by `build_app.sh`.
2. Swift helper using ScreenCaptureKit audio — rejected: needs Screen
   Recording permission, which macOS re-asks for monthly and shows a
   screen-sharing indicator; no simpler than (1).
3. BlackHole virtual device read via `sounddevice` — rejected: driver install
   and Audio MIDI Setup multi-output device, breaks volume keys, and silently
   loses the other side if the setup changes.

The user picked (1).

## Decisions (made with the user)

- **Storage & opening:** transcripts are kept "in the app": a **Meetings**
  submenu in the menu bar lists recent meetings (last 10, newest first) plus
  **Show all in Finder**; clicking one opens it in TextEdit.
  Files live in `~/Library/Application Support/Transcriber/Meetings/` —
  literally inside the app, and unlike Documents or Desktop it triggers no
  Files & Folders permission prompt (which every rebuild would reset).
  *Builder's call after review, replacing `~/Documents`.*
- **Format:** plain `.txt` (Markdown would show stray `**` in TextEdit). Lines
  look like `[14:32] Them: …` / `[14:32] Me: …`. Word list fixes
  (`words.txt`) apply.
- **Dictating during a meeting:** works as normal (typed at the cursor). The
  mic audio **always** goes into the meeting notes as Me too, including while
  fn is held — mute state in the call app can't be detected, so keep it.
  Dictation gets priority on the model; meeting lines catch up afterwards.
- **Speakers vs headphones:** support both. On speakers, drop a Me line that
  duplicates a Them line spoken at the same moment. Apple's voice-processing
  echo cancellation is *not* used (it ducks other audio).
- **Memory:** keep the model loaded for the whole meeting.

## Design

### Menu bar

```
🎙 (icon changes while a meeting is recording)
  Transcriber is on…
  ─────────────
  Start meeting notes        ← "Stop meeting notes (12:34)" while running
  Meetings                 ▸ Today 14:30 (42 min)
                             Yesterday 09:00 (15 min)
                             …last 10
                             ─────────────
                             Show all in Finder
  Edit word list…
  Model                    ▸
  ─────────────
  Quit Transcriber
```

- Starting/stopping shows a brief notice in the existing overlay
  ("Meeting notes on" / "Meeting saved").
- The submenu is refreshed whenever it opens (or after a meeting stops).
- If Transcriber isn't ready yet (Accessibility not granted, model loading),
  Start can still be clicked; the meeting records audio and transcribes once
  the model is ready.

### System audio helper (`systemaudio.swift`)

- Creates a global Core Audio process tap (mono mixdown of everything the Mac
  plays, `CATapDescription`), a private aggregate device containing it, and
  an IOProc; converts to **16 kHz mono float32** and writes raw samples to
  stdout. Exits when stdout/stdin closes or on SIGTERM.
- Info.plist gains `NSAudioCaptureUsageDescription` so macOS shows the
  "System Audio Recording" prompt, attributed to Transcriber (the helper is a
  child of the app process).
- If the tap can't be created, it exits non-zero with a one-line reason on
  stderr; the app surfaces that (see Errors). A tap **without permission may
  be created fine and just deliver silence**, so denial can't be relied on to
  show up as an error — see the silence check under Errors.
- `build_app.sh` compiles it with `swiftc` into the app bundle
  (`Contents/MacOS/`). For `uv run dictate.py` from a terminal, the builder
  decides how the helper is found/built (e.g. also compiled into the project
  folder, gitignored).

### Python side (`dictate.py`)

- `SystemAudio`: starts the helper, reads its stdout on a thread, feeds
  chunks to the meeting; restarts it if it dies (sleep/wake, output device
  change), mirroring `Microphone`.
- Mic audio: while a meeting runs, every mic chunk also goes to the meeting's
  Me stream, regardless of fn.
- **Segmenting into lines:** each stream (Me, Them) is cut into utterances
  using the existing loudness-over-background idea (`speech_level`), with a
  separate background estimate per stream (system audio's floor is near
  digital silence). An utterance ends after a pause (~0.7 s) or at a maximum
  length (~30 s, cut at the quietest point) so lines stay readable and the
  model's input stays bounded. Timestamp = wall-clock time the utterance
  started.
- **Transcribing:** finished utterances go on a queue processed by the worker
  thread whenever it isn't doing a dictation. Dictation always runs first; the
  worker must not block on `events.get()` while meeting utterances are
  waiting, and must not let the model unload while a meeting runs.
- **Echo de-duplication:** a Me utterance that overlaps in time with a Them
  utterance and whose text largely matches it (e.g. most of its words appear
  in the Them text) is dropped. Me lines may need to wait for overlapping Them
  utterances to be transcribed before being written.
- **File:** created at start, named `YYYY-MM-DD HH.MM.txt` (no colons in Finder
  names). First line e.g. `Meeting — Wednesday 2 December 2026, 14:30`. Lines
  appended in start-time order and flushed as they're ready. On stop, pending
  utterances are finished, then `Ended 15:12 (42 min)` is appended. A meeting
  in which nothing was transcribed is deleted rather than listed.
- Quitting during a meeting stops it the same way (best effort, without
  hanging the quit for long).

### Errors the user must see

- System audio permission missing/denied (helper error, **or** the Them
  stream has been exact digital zeros for the first ~60 s of a meeting) →
  overlay + menu status, once per meeting: "Not hearing the other side of the
  call. If they're talking, turn on Transcriber in System Settings → Privacy &
  Security → Screen & System Audio Recording." Meeting keeps recording Me.
  Real call audio is almost never exact zeros for a minute, so false alarms
  should be rare; the wording allows for them. *Builder's call after review.*
- Helper keeps dying → same kind of message once, keep retrying.
- Mic issues are already handled by `Microphone`.

## Left to the builder

- Exact thresholds (pause length, max utterance length, de-dup similarity),
  tuned on a real call.
- Menu bar icon symbol for "meeting recording" and the duration display.
- How meeting titles/durations are derived for the submenu (parse the file or
  keep a small index).
- Whether to split `dictate.py` into modules; tests for pure logic
  (segmenting, de-dup, file naming) are encouraged.
- README updates (new permission, Meetings menu, rebuild needed).
