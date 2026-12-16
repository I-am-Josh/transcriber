# transcriber

Private, offline hold-to-talk dictation for macOS, using NVIDIA Parakeet on Apple MLX.

Hold **fn** and talk. A box at the bottom of the screen shows the words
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

Each task runs hidden in the background in your Desktop folder, with **full
access** (it can run anything, edit any file and push), on your Claude plan.
Several can run at once. It never stops to ask: where something is unclear it
picks, and says what it chose. In a git repo it commits its work on the
checked-out branch and only pushes when asked.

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
what it reverted. **Open** opens that conversation again in Terminal to reply or fix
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

**Invite ClaudeBot** (bottom right of the window) brings ClaudeBot into the
meeting. It reads what's been said so far, then looks at the new talk at each
pause, about every 45 seconds, and straight away when someone says "ClaudeBot"
(plain "Claude" doesn't wake it). When it has something worth saying, its line
appears in yellow as a line from ClaudeBot. It runs Claude Code (`claude`, which
must be installed and signed in) in your Desktop folder, where it can read the
Convose code. Each look uses your Claude plan. **Dismiss ClaudeBot** sends it
away. Its lines are saved with the notes.

**ClaudeBot's voice and chat in the call.** For the others to hear ClaudeBot,
open a second browser tab on convose-web's dev server (`npm start` in
`~/Desktop/convose-web`), logged into a bot account, with `?bot=1&voice=claude`
at the end of the address, and join the call from it. While ClaudeBot is
invited, the label in the notes window says "voice on", and each yellow line is
spoken in the call, once the room is quiet. The speech is made on this Mac with
Kokoro, so it costs nothing; the **Voice: Puck** menu next to the Invite button
switches to Heart, and the choice is remembered. The voice loads in the
background when ClaudeBot is invited. A line the tab can't speak within 15
seconds is posted in the Convose chat instead. Three kinds of line go to the
chat only, never spoken, starting with their label: **Takeaways:**,
**Proposed brain update:** and **Could do:**. They also show in the notes.
ClaudeBot's voice coming back from the call is not written down a second time.
**Talking to: Team / Users** (next to the Voice menu) says who ClaudeBot is
talking with, and is remembered. **Team** is the usual: Josh and Eapen, the
code, the product. **Users** is for a call with ordinary Convose users:
ClaudeBot talks like a friendly guest, in short everyday sentences, about
their interests and how Convose works for them, and never about the code, the
repos, how it's built or internal plans. Its Takeaways, brain updates and
Could dos still show in the notes but are not posted to the call's chat.
Switching mid-meeting applies from its next look. With users it keeps to the thread of the
conversation like a guest would: it follows on from what was just said, never
changes the subject or jumps to someone's interests, welcomes a newcomer into
the current topic, and stays quiet if its point no longer fits.

**Who's in the call.** While the voice tab is in the call, it tells ClaudeBot
who is in it, who joins and leaves, who is speaking, and their profile
interests (the same notes the ElevenLabs voice bot had). ClaudeBot uses them
to tell who "Them" is and to talk to people by name. They aren't shown in the
notes window. Interests are background: it only brings one up when it fits
what's being talked about.
Without the tab, ClaudeBot stays text only.
That tab runs on convose-web's dev server on port 3001 (`npm start` in
`~/Desktop/convose-web`; its output goes to
`~/Library/Logs/Transcriber-devserver.log`). The **Start dev server** button in
the notes window, left of the Voice menu, turns it on and off by itself
(**Stop dev server** once it's up). Inviting ClaudeBot also starts it if nothing
is listening there yet; dismissing ClaudeBot leaves it running. Ending the
meeting or quitting stops it, but only a server Transcriber started itself: if
something else already listens on 3001, the button says **Dev server on (not
ours)** and leaves it alone.

**Tasks.** When you ask ClaudeBot by name to do something ("ClaudeBot, fix
the badge colour"), it does it in its own Claude Code session while it keeps
listening, then says what it did. It edits and commits in the real checkout
(the branch that's checked out, so it shows on the dev server), one commit per
change, and never pushes. If another Claude session wrote to that repo in the
last two minutes, it holds off and says so. Before its first change it commits
any leftover changes to tracked files on their own as a checkpoint. Only one
task runs at a time. Each one is also listed in the **Claude tasks** window, marked
*ClaudeBot · Working* while it runs, then with what it did; Open and Undo work
on it like on your own tasks, and Cancel stops it (it then says nothing). If you dismiss ClaudeBot while a task runs, the task
finishes and its report is written in the notes, but not spoken.
Tasks only start when Josh asks by name on his own mic ("Me"), or answers
ClaudeBot within 30 seconds of it speaking ("Okay, do that") without saying its
name again; that answer also gets ClaudeBot to look at once. If someone else
on the call asks, ClaudeBot answers but says Josh has to ask, and notes it as a
"Could do".

Each task is listed in the Claude tasks window, marked **ClaudeBot**, as soon as
it starts, and shows its report there when it finishes or fails. Cancel stops it.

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

The app logs to `~/Library/Logs/Transcriber.log`.
