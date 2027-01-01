# transcriber

Private, offline hold-to-talk dictation for macOS, using NVIDIA Parakeet on Apple MLX.

Hold **fn** and talk ("uh" and "um" are left out). A box at the bottom of the screen shows the words
as you say them; let go and the text is typed wherever your cursor is.

It listens to whichever mic the Mac is using, and moves over when you plug a headset in or out.

For now, until dictation is accurate, a box shows each take with **✓ Right** and **✗ Wrong**
under it, until you click one or talk again. The sound and text of every take are kept on this
Mac only, for 14 days, in `~/Library/Application Support/Transcriber/takes` (`takes.py`), to
try other models and settings on.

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

## Ask Claude

Hold **fn**, say a job ("in the transcriber, make the box a bit bigger"), and
press **Control** at any moment while fn is down (before, during, or as you let
go; letting go of Control first is fine): instead of being typed, it starts
Claude in a new chat in Convose Terminal (`~/Desktop/convose-terminal`),
opening the app if needed, and the box says *Sent to Claude*. Claude gets your
words as you said them, with your usual Claude settings, in the project you name
(your Desktop folder if you name none, or several). From there it's a chat like
any other: Transcriber has no part in it.

If no chat can be opened (Convose Terminal isn't installed, or its page is
full), your words are copied to the clipboard and the box says so.

## Meeting notes

Transcriber's window opens with the app, over the whole screen, and comes back
from the Dock icon or the menu bar icon → **Open Transcriber**. It's the page for
your meeting notes; nothing is recorded until you press **Start meeting notes**
(at the bottom, or in the menu bar icon). They write down both sides of a
call: **Me** from the microphone, **Them** from whatever the Mac plays (Zoom,
Meet, Teams, a browser tab…). Each line shows a second or two after the
speaker pauses, like `[14:32] Them: …`, with the newest at the bottom. Select
text and copy it with Cmd+C at any time; scroll up and the page stays put
while new lines arrive, until you press **↓ Jump to bottom**, which shows while
you're scrolled up (the voice bot log has one too). **Cmd+F** finds words in the
notes, or in the voice bot log if you clicked in it or no notes are running;
Cmd+G goes to the next match. The icon turns into a waveform while a meeting runs;
**Show meeting notes** brings the window back.

Works with headphones or speakers: on speakers, the microphone hears the other
side too, and those repeats are left out. Holding fn still types as usual during
a meeting, and what you say also goes into the notes. The word list applies here
too. The speech model stays loaded for the whole meeting.

A bar floats at the bottom of the window:

- **Start voice bot · Users** / **Start voice bot · Team** turn on the voice bot
  chosen in the menu above them, with or without meeting notes.
  With **Users** it opens a new English group and starts its call (see below), unless its
  browser tab is in a call already, and talks like a friendly guest, never about
  the code, the repos or internal plans; with **Team** you join the call from its
  browser tab, and it's the usual: Josh and Eapen, the code, the product.
  **Stop voice bot** turns it off; if its tab is in a call, it stays there. After a restart or a
  crash it goes on by itself; after quitting Transcriber it stays off.
- **Voice bot log** shows, beside the notes, exactly what Claude hears in the
  call and is sent, as it happens, and what the voice bot says and writes. It
  starts with who does what.
- **Auto create and join groups** (on unless you turn it off, remembered): with
  Users, the voice bot creates a new English group and joins its call, and moves
  on to another when people there have talked with each other for 5 minutes
  without needing it. Off, it creates one only when someone calls it, and stays in the call it's in.
  In Team calls it never creates groups.
- **Show expressions on camera** (off unless you turn it on, remembered): its camera
  is on in calls and shows its face, live. It can be changed during a call.
- The menu above the buttons says who decides what to say and who does the chat
  (remembered; it can be changed during a call):
  - **ElevenLabs voice · ElevenLabs decides what to say, Claude does the chat**:
    ElevenLabs hears the call and answers aloud by itself. Claude hears it too and
    does all the rest: what people ask to have written, topics, corrections,
    levels (in the chat and on their profile), what difficult words mean, warnings and removals, answers to what is typed, and moving on to a
    new group.
  - **Puck voice** / **Heart voice · Claude decides what to say and does the chat
    (spoken by Kokoro on this Mac)**: Claude does both.
- Asked in the call, aloud or typed, it also puts these in the group's chat: a **GIF** ("send a funny cat
  GIF", from GIPHY), a **drawing** ("draw a dog on a bike", about 10 seconds), and the **GIF game** ("let's play
  a game"): it sends a GIF, whoever types or says first what it shows wins the round, three rounds unless they ask for
  another number. It can be about anything ("with famous actors": ready in about 4 seconds; nobody looks at the GIFs, GIPHY's titles are trusted), and "typing only" or "speaking only" works.
  Any other game works too, also one they make up or a mix ("draw something and we guess", "20 questions", "word chain with a GIF
  every few words"): Claude leads it in the chat and the score is kept for it.
- Unasked, it sends a laughing GIF when someone in the call is really funny and applause when they do something well, at most one in 90 seconds
  and none during a game. In a private chat it may answer with just a GIF.
- **Flashcards.** Someone who writes "test me on my English" to it privately gets tested on their own mistakes: those it corrected in that chat
  and, from 2027-01-01, in calls. It asks for their native language once. What they know comes back after 1, 3, 7, 16 and 35 days. Kept on
  this Mac in `~/Library/Application Support/Transcriber/flashcards.json`.
  "Stop the game" ends it, and so do two rounds in a row that nobody gets.
- While it's switched on and its tab is open, it also answers private messages on
  Convose, corrects the English in them (❌ ✅) and gives their level, as in the group.
  It answers as people text: a few very short messages in a row. Claude writes them at once, a line each, and the tab sends them one by one.
  In the chats of the groups it's in, also those whose call it isn't in, it answers whoever
  speaks to it (by name, in a reply to it, or right after it wrote). There it draws, sends GIFs and
  leads games too, and "Covo, join our call" has it come to that group's call, as an invite does. It sees the pictures people
  send in all of these; videos it doesn't. It listens to voice messages that come without their
  words (written down on this Mac), except in the chat of the call it's in: there it only reads those with a transcript.
  In the users' call, someone can also invite it to their own group's call by sending it the
  group's link there: it joins once that call is on and it's alone in its own.
  Whoever calls it there is invited to the call it's in, if that's public, with its link. In no call, it
  creates a group and starts a call there first (in Users mode), also with **Auto create and join groups** off.
- **Start meeting notes** / **End meeting notes**, which asks whether to save them.

The voice bot buttons start convose-web-next's dev server themselves if it isn't
running, and open the bot's tab in your browser if no tab is on it. Who joined the call and their profile interests reach it even if
it's put in the call after they joined.

**The voice bot in the call.** People see it, and call it, "Claude", whichever voice
is chosen. For people to hear it, open a second browser tab on
convose-web-next's dev server (port 3012), logged into a bot account, with
`?bot=1` at the end of the address, and join the call from it. The
tab sends what it hears in the call to Transcriber, which writes it down for
Claude, and plays the voice: ElevenLabs' (on its credits), or Claude's
replies made on this Mac with Kokoro (free).
It hears only the call, never your Mac's mic or your notes. It answers when
someone says "Claude" or replies to it within 30 seconds, and gives way when
someone really talks over it (not for a cough, a click or hum). The tab also
tells it who is in the call, who joins and leaves, who is speaking and their
profile interests. Adding it starts the dev server if nothing is
listening on 3012 yet (its output goes to
`~/Library/Logs/Transcriber-devserver.log`); taking it out leaves the server
running. Quitting stops it, but only a server Transcriber started itself: if
something else already listens on 3012, that is left alone. While meeting notes run, what it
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
task runs at a time. If you dismiss ClaudeBot while a task runs, the task
finishes and its report is still written in the notes.
Tasks only start when Josh asks by name on his own mic ("Me"), or answers
ClaudeBot within 30 seconds of it speaking ("Okay, do that") without saying its
name again; that answer also gets ClaudeBot to look at once. If someone else
on the call asks, ClaudeBot answers but says Josh has to ask, and notes it as a
"Could do".

**End meeting notes**, closing the window (the red button or Cmd+W) and quitting
all end the meeting. It finishes the last lines, then asks: **Save…** writes a
plain text file (`Meeting 2026-12-02 14.30.txt`, starting on the Desktop),
**Delete** throws the notes away, **Cancel** keeps recording. Nothing is written
to disk unless you choose Save…. If nothing was said, it doesn't ask. The page is
then empty again; closing the window now only hides it.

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
