# Meeting notes — design

## Intent

Transcriber today is hold-fn-to-dictate: mic only, offline, Parakeet on MLX.
The user wants it to also take **meeting notes**: during a call (Google Meet,
Discord, whatever) it writes down both sides — their own voice from the mic and the
other person's voice from the Mac's audio output — labelled **Me** and
**Them**, shown live in a big meeting window so they can copy from it during
the call, and save or discard it when they close the window. During calls the
Mac is otherwise idle, so memory use is not a concern.

## Goals

- Start meeting notes from the menu bar icon; it opens a live meeting window.
- Capture the other side of the call from system audio with **no extra
  installs** and stay fully offline.
- The transcript appears line by line in the window as the meeting goes, with
  timestamps and Me/Them labels, and can be selected and copied at any time.
- Closing the window ends the meeting and offers Save… / Delete / Cancel.
- Dictation (hold fn) keeps working during a meeting.

## Non-goals

- Summaries, action items, any LLM step.
- Telling apart several remote people (everyone on the far side is "Them").
- Capturing only the call app (all system audio is captured; the Mac is idle
  during calls, so stray sounds are accepted).
- Detecting whether the user is muted in the call app; auto-starting on calls;
  editing transcripts inside the app.
- Keeping past meetings in the app, a Meetings menu, or auto-saving. Nothing
  is written to disk unless the user picks Save….
- Crash recovery / hidden backup (the user chose to skip it: too much of a
  corner case). A crash loses the meeting's transcript.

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

- **Live window, not saved files** (the user's revision of an earlier
  saved-files + Meetings-menu design): the transcript lives in a meeting
  window styled like the existing dictation box (dark, rounded, same type)
  but much bigger, and an **ordinary window** — not floating, can go behind
  other windows, resizable.
- **Copying:** transcript text is selectable; Cmd+A / Cmd+C work.
- **Closing the window** ends the meeting and asks **Save… / Delete /
  Cancel**. Save… opens the standard save panel (starting on the Desktop) and
  writes a plain `.txt`; the panel grants access, so no Files & Folders
  permission prompt. Delete discards. Cancel keeps the meeting going.
- **No backup / crash recovery.**
- **Line format:** `[14:32] Them: …` / `[14:32] Me: …`. Word list fixes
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
  Start meeting notes        ← while running: "Show meeting notes" (brings
                               the window to the front)
  Edit word list…
  Model                    ▸
  ─────────────
  Quit Transcriber
```

### Meeting window

```
┌──────────────────────────────────────────────────────────┐
│ ● ● ●            Meeting notes — 14:30 · 12:34           │
├──────────────────────────────────────────────────────────┤
│ [14:30] Them: Hey, thanks for jumping on. So about the   │
│         release next week…                               │
│ [14:31] Me:   Yeah, I've got the artwork ready, just     │
│         waiting on the master.                           │
│ [14:31] Them: Great.                                     │
└──────────────────────────────────────────────────────────┘
```

- Normal window level, resizable, remembers its size/position between
  meetings, appears in the Dock's window list. Dark background and text
  styling matching `Overlay`; a read-only, selectable text view inside a
  scroll view.
- Title shows the start time and elapsed time.
- New lines appear a second or two after each speaker pauses (whole lines,
  not word-by-word, so meetings don't compete with fn dictation for the
  model). The view follows new lines only while scrolled to the bottom; if
  the user has scrolled up (e.g. to copy), it stays put.
- Status messages (warming up, can't hear the other side) show inside the
  window, e.g. as a dim line at the top or bottom, not only in the overlay.
- Closing (red button or Cmd+W) → Save… / Delete / Cancel as above. Before
  asking, pending utterances are finished so the saved text is complete.
  If nothing was transcribed, close without asking.
- Quitting the app (Cmd+Q or Dock) while a meeting runs asks the same
  question first.
- If Transcriber isn't ready yet (Accessibility not granted, model loading),
  Start can still be clicked; the meeting records audio and lines appear once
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
  utterances to be transcribed before being shown.
- **Order:** lines are shown in start-time order.
- **Saved file:** default name `Meeting YYYY-MM-DD HH.MM.txt` (no colons in
  Finder names). First line e.g. `Meeting — Wednesday 2 December 2026, 14:30`,
  then the lines, then `Ended 15:12 (42 min)`.

### Errors the user must see

- System audio permission missing/denied (helper error, **or** the Them
  stream has been exact digital zeros for the first ~60 s of a meeting) →
  in the meeting window (and menu status), once per meeting: "Not hearing the other side of the
  call. If they're talking, turn on Transcriber in System Settings → Privacy &
  Security → Screen & System Audio Recording." Meeting keeps recording Me.
  Real call audio is almost never exact zeros for a minute, so false alarms
  should be rare; the wording allows for them. *Builder's call after review.*
- Helper keeps dying → same kind of message once, keep retrying.
- Mic issues are already handled by `Microphone`.

## Left to the builder

- Exact thresholds (pause length, max utterance length, de-dup similarity),
  tuned on a real call.
- Menu bar icon symbol for "meeting recording"; exact window size, font size
  and colours (as long as it reads as the same family as the dictation box).
- Whether to split `dictate.py` into modules; tests for pure logic
  (segmenting, de-dup, transcript text) are encouraged.
- README updates (new permission, meeting notes, rebuild needed).
