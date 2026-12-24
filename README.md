# transcriber

Private, offline hold-to-talk dictation for macOS, using NVIDIA Parakeet on Apple MLX.

Hold **fn** and talk ("uh" and "um" are left out). A box at the bottom of the screen shows the words
as you say them; let go and the text is typed wherever your cursor is.

Set **System Settings → Keyboard → Press 🌐 key to** to **Do Nothing**, or macOS
will also open emoji, Apple Dictation or switch input source when you press fn.

## Open it

- **As an app:** open **Transcriber** from Applications, Launchpad or Spotlight.
  It sits in the Dock (right-click → Quit, or Cmd+Q) and adds a microphone icon
  to the menu bar with its status and *Edit word list…*. A message at the bottom
  of the screen says when it's on. Build or rebuild it with `./build_app.sh`
  (needs Xcode's command line tools for `clang`).
- **From a terminal:** `uv run dictate.py` (Ctrl+C to quit).

Run only one of them at a time, or everything is typed twice.

## Claude tasks

Hold **fn**, say a job ("in the transcriber, make the box a bit bigger"), and
press **Control** at any moment while fn is down (before, during, or as you let
go; letting go of Control first is fine): instead of being typed, it goes to
Claude and the box says *Sent to Claude*. Claude Code (`claude`) must be
installed and signed in.

Each task runs in the background, in the project you name (your Desktop folder
if you name none, or several), with **full
access** (it can run anything, edit any file and push), on your Claude plan.
Several can run at once. It never stops to ask: where something is unclear it
picks, and says what it chose. In a git repo it commits its work on the
checked-out branch and only pushes when asked.

Each task also opens somewhere you can watch it work: a Claude agent chat in the
Convose desktop app, in the task's folder, if the app is open; otherwise a thin
Terminal window as tall as the screen. (An older Convose app can't be asked, so
that means Terminal too.) Closing it doesn't stop the task; **Cancel** in the
Claude tasks window does. When the task is over its conversation carries on
there: at once in Convose, when you press Return in Terminal. Asking only to
start or stop a dev server opens nothing.

Anything a task leaves running, like a dev server, is listed at the top of the
window under **Running**, with **Stop**, which ends it and everything it started.
Tasks start these through `bg_jobs.py`, which keeps them going after the task
ends and writes their output to `~/Library/Logs/Transcriber-jobs/`. A server
started some other way (from a terminal, say) is listed there too, with its
Stop, when it listens on a port from a folder in ~/Desktop; Stop ends its
process group (only the listening processes if that group is a shell's).

The **Claude tasks** window opens with the app, when you click its Dock icon,
and from the menu bar icon. Newest first, one row per task, all the same height:
where it worked (folder, and branch for a repo), the first line of what it did,
the time, and solid **Open** and **Done** buttons on the right. The arrow on the
left opens the rest under that row: all of what it did, what it chose (yellow)
and what you said. **Done** moves a row down to *Checked*. A task that leaves nothing to check
(it only started a dev server, or changed nothing) isn't listed once it finishes;
what it started shows under *Running*. While a task is still working, its red **Cancel** button stops it
and takes it off the list. **Undo**
continues the task's own conversation, asking Claude to undo everything it did:
it reverts its commits with new revert commits (history isn't rewritten), puts
back other changes and stops what it started; the row then shows ↩ Undone and
what it reverted. **Open** opens that conversation again, in Convose or Terminal, to reply or fix
something. The rows (not the
conversations) are kept in
`~/Library/Application Support/Transcriber/claude-tasks.json`. A task still
running when you quit shows as stopped next time; it doesn't go on.

## Meeting notes

Click the menu bar icon → **Start meeting notes** to write down both sides of a
call: **Me** from the microphone, **Them** from whatever the Mac plays (Zoom,
Meet, Teams, a browser tab…). A window shows each line a second or two after the
speaker pauses, like `[14:32] Them: …`, with the newest at the bottom. Select
text and copy it with Cmd+C at any time; scroll up and the window stays put
while new lines arrive. The icon turns into a waveform while a meeting runs;
**Show meeting notes** brings the window back.

Works with headphones or speakers: on speakers, the microphone hears the other
side too, and those repeats are left out. Holding fn still types as usual during
a meeting, and what you say also goes into the notes. The word list applies here
too. The speech model stays loaded for the whole meeting.

**The Transcriber dashboard** (Claude's tasks) opens full screen when Transcriber starts.
Click a row to open its details; tasks you've marked Done are folded away under
**Checked** (click it to show them). A bar floats at the bottom:

- **ClaudeBot → call · Users** / **ClaudeBot → call · Team** put ClaudeBot in the
  Convose call, with or without meeting notes. With **Users** it talks like a
  friendly guest, in short everyday sentences, about people's interests and how
  Convose works for them, never about the code, the repos or internal plans;
  with **Team** it's the usual: Josh and Eapen, the code, the product.
  **Take ClaudeBot out of the call** stops it.
- **Claude voice log** shows, beside the tasks, exactly what the call ClaudeBot
  hears and is sent, as it happens, and what it answers.
- **Voice: Puck / Heart** picks its voice (remembered).
- **Start meeting notes**: the notes open beside the tasks, splitting the
  window; **End meeting notes** asks whether to save them and closes them.

The ClaudeBot call buttons start convose-web-next's dev server themselves if it isn't
running, and open ClaudeBot's tab in your browser if no tab is on it. Who joined the call and their profile interests reach ClaudeBot even if
it's put in the call after they joined.

**ClaudeBot in the call.** For people to hear it, open a second browser tab on
convose-web-next's dev server (port 3012), logged into a bot account, with
`?bot=1&voice=claude` at the end of the address, and join the call from it. The
tab sends what it hears in the call to Transcriber, which writes it down for
the call ClaudeBot, and plays its replies, made on this Mac with Kokoro (free).
It hears only the call, never your Mac's mic or your notes. It answers when
someone says "ClaudeBot" or replies to it within 30 seconds, and gives way when
someone really talks over it (not for a cough, a click or hum). The tab also
tells it who is in the call, who joins and leaves, who is speaking and their
profile interests. Adding ClaudeBot starts the dev server if nothing is
listening on 3012 yet (its output goes to
`~/Library/Logs/Transcriber-devserver.log`); taking it out leaves the server
running. Quitting stops it, but only a server Transcriber started itself: if
something else already listens on 3012, that is left alone. While meeting notes run, what the call ClaudeBot
says also shows in them.

**The notes ClaudeBot** comes with meeting notes. It reads what's been said,
then looks at the new talk at each pause, about every 45 seconds, and straight
away when someone says "ClaudeBot" (plain "Claude" doesn't wake it). Its lines
appear in yellow and are only for you: never spoken or posted. With them come
**Takeaways:**, **Proposed brain update:** and **Could do:** lines. It runs
Claude Code (`claude`, which must be installed and signed in) in your Desktop
folder, where it can read the Convose code. Each look uses your Claude plan.
Its lines are saved with the notes.

**Tasks.** When you ask ClaudeBot by name to do something ("ClaudeBot, fix
the badge colour"), it does it in its own Claude Code session while it keeps
listening, then writes what it did in the notes; task updates are never spoken
in the call. It edits and commits in the real checkout
(the branch that's checked out, so it shows on the dev server), one commit per
change, and never pushes. If another Claude session wrote to that repo in the
last two minutes, it holds off and says so. Before its first change it commits
any leftover changes to tracked files on their own as a checkpoint. Only one
task runs at a time. Each one is also listed in the **Claude tasks** window, marked
*ClaudeBot · Working* while it runs, then with what it did; Open and Undo work
on it like on your own tasks, and Cancel stops it (it then says nothing). If you dismiss ClaudeBot while a task runs, the task
finishes and its report is still written in the notes.
Tasks only start when Josh asks by name on his own mic ("Me"), or answers
ClaudeBot within 30 seconds of it speaking ("Okay, do that") without saying its
name again; that answer also gets ClaudeBot to look at once. If someone else
on the call asks, ClaudeBot answers but says Josh has to ask, and notes it as a
"Could do".

Close the window (or quit) to end the meeting. It finishes the last lines, then
asks: **Save…** writes a plain text file (`Meeting 2026-12-02 14.30.txt`,
starting on the Desktop), **Delete** throws the notes away, **Cancel** keeps
recording. Nothing is written to disk unless you choose Save…. If nothing was
said, the window just closes.

The other side is recorded by a small helper, `build/system-audio-tap`, which
`./build_app.sh` builds (needs Xcode's command line tools for `swiftc`). If it
can't hear anything for the first minute, the window says so: usually the
permission below is off.

## Word list

`words.txt` fixes words it gets wrong, one `what it writes -> what you want` per
line (for example `Epen -> Eapen`). Changes apply to the next thing you say.

## Permissions (first run)

macOS asks for **Accessibility** (to see the key and paste) and **Microphone**,
and, the first time you start meeting notes, **System Audio Recording** (to hear
the other side of a call; it's under System Settings → Privacy & Security →
Screen & System Audio Recording). The app waits until Accessibility is on, so
there's no need to reopen it. Rebuilding the app makes macOS ask again.

**After updating to the version with meeting notes, run `./build_app.sh` once.**
It builds the meeting notes helper. macOS will then ask again for
Accessibility, Microphone and System Audio Recording.

**Cmd+R** in its window restarts Transcriber (the same as `./restart.sh`); running
meeting notes close without asking.

The app logs to `~/Library/Logs/Transcriber.log`. Everything said in calls (meeting
notes and the call ClaudeBot) is also kept, saved or not, one file a day in
`~/Library/Logs/Transcriber-calls/`, for 14 days, so Claude can read back a recent call.
