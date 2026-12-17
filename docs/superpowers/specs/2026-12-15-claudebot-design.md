# ClaudeBot: the Claude meeting bot, upgraded

Date: 2026-12-15. Repos: `~/Desktop/transcriber` (most of it) and
`~/Desktop/convose-web` on branch `feat/voice-bot` (the bot tab).

## Why

Josh and Eapen meet on Convose calls. Transcriber already writes the meeting
down and can invite Claude, which reads the transcript and adds lines in
yellow; a convose-web bot tab (`?bot=1&voice=claude`) speaks those lines in
the call. In the 2026-12-15 meeting this proved promising but rough: the
voice grated, it woke whenever anyone said "Claude" (they talk about Claude
all the time), it ran on Opus, it could only read code, and anything it
wanted to say while people kept talking was lost.

ClaudeBot is a **side experiment**, separate from Kovo (the ElevenLabs bot),
with two jobs:

1. **Do tasks for Josh and Eapen during the meeting**, so they can see a change
   on Josh's dev server while still talking about it.
2. **Show what a future "brain" for the project would learn** from meetings,
   as chat messages, so they can judge whether it's worth building. The brain
   itself is not part of this work.

Later it may replace Kovo and talk with normal users (engaging them, running
conversations and games, checking English). Not now.

## Goals

- **Voice:** Kokoro (local neural TTS via `mlx-audio`), voices `am_puck`
  (default) and `af_heart`, switchable from the meeting-notes window. Replaces
  macOS `say` / Samantha. Free, on this Mac.
- **Model:** Sonnet instead of Opus. Prompting frequency stays as it is
  (look at pauses, about every 45 s, and at once when addressed).
- **Name:** it answers to **"ClaudeBot"**, not "Claude". The wake pattern
  must cover how Parakeet mishears it ("Claude bot", "clawed bot", "cloud
  bot", "clod bot", …). Plain "Claude" no longer wakes it. Its lines show as
  "ClaudeBot" in the notes.
- **Speak or post:** every line ClaudeBot wants to say goes to the bot tab.
  The tab speaks it if the room gives it a gap within **8 seconds**;
  otherwise it posts the line as a text message in the call's Convose group
  chat instead. A line is never both spoken and posted.
- **Takeaways in chat:** besides spoken lines, a look may produce messages
  that go straight to the chat (never spoken):
  - **Takeaways:** the actionable things it is taking away.
  - **Proposed brain update:** what it is learning about how Josh and Eapen
    want things done (values, preferences, project understanding), labelled
    exactly so, so they can see how the brain would learn.
  - **Could do:** suggestions for what it could do next.
  These post whenever a look produces them, not only at topic ends.
- **Tasks:** when Josh or Eapen ask ClaudeBot to do something, it may edit
  files and commit, in any repo under `~/Desktop` (convose-web-next,
  convose-mobile-latest, convose-native, convose-web, transcriber itself, …),
  directly in the real checkout on the branch that is checked out, so the
  change appears on Josh's running dev server. One commit per change, never a
  push. It reports what it did (which commit, where to look) via the
  speak-or-post path.
- **Busy check:** before changing a repo, it checks whether a Claude Code
  session is actively working there (see "Settled with Josh"). If one is, it
  doesn't edit; it says so and posts what it would have done. Otherwise it
  first checkpoints any leftover uncommitted changes, then does its work.
  Enforced in code (e.g. a PreToolUse hook on Edit/Write/commit), not only
  by the prompt.

## Non-goals

- Building the brain (storing or applying what it learns). Proposed brain
  updates are only posted (and saved with the meeting notes, since they are
  lines in the transcript).
- Replacing Kovo, talking to normal users, paid-user limits.
- Defences against prompt injection from users. Tasks are on only in this
  meeting-notes setup, where every speaker is Josh ("Me") or Eapen ("Them").
- Changing how often it is prompted, reply length, or the yellow-only replies.
- Anything needing the Convose backend.

## Anti-goals

- Its edits must never mix into work another session or person has in
  progress. When unsure, it holds off.
- It must not push, force anything, rewrite history, or touch branches.
- The bot tab changes must not pull bot code into the normal app bundle
  (existing rule in `src/bot/runtime.js` / `botRoom.js`).
- A task must not stall the meeting loop: looks keep happening while a task
  runs.

## Approaches considered

**Posting in the Convose chat**
- **A. Through the bot tab (picked).** The tab is already logged in as the bot
  account and in the call's group. Transcriber hands it each item; the tab
  decides speak vs post with the gate it already has, and sends chat messages
  with the app's normal message-sending code. No backend, no stored token.
- B. Transcriber posts through the Convose API with the bot's token. Needs a
  stored token and an HTTP send path (messages go over the socket today);
  fragile, may need backend work.

**Voice**
- **A. Kokoro on this Mac (picked).** Josh rated samples: `am_puck` 7.5,
  `af_heart` 7, others 6–7. About 1 s per line once the model is loaded; one
  ~300 MB model download.
- B. Downloadable Enhanced/Premium macOS voices. No code, but clearly more
  robotic; manual download.

**Where task changes go**
- **Real checkout, with a busy check (picked).** Josh wants to see the change
  live on his dev server; he's rarely editing during meetings.
- A separate worktree keeps it out of the way but loses the live dev server.

## How it works today (for the builder)

- `transcriber/meeting_claude.py`: `MeetingClaude` runs `claude -p
  --output-format json --model opus` in `~/Desktop`, one resumed session per
  meeting, read-only tools, `PASS` means silence. `NAME` regex is the wake
  word; `due()` decides when to look.
- `transcriber/meeting_voice.py`: `Voice` runs a local HTTP server on
  127.0.0.1:8791; `GET /speech` long-polls (20 s) and returns 16 kHz mono
  16-bit PCM made by `say -v Samantha`, or 204.
- `transcriber/meeting_window.py`: notes window with the Invite/Dismiss
  Claude button and status label ("· voice on").
- `convose-web/src/bot/claudeVoice.js`: in `?bot=1&voice=claude` the tab
  polls `/speech` and feeds PCM to `runtime.js`, which plays it through the
  speaking gate (`speakingGate.js`, `gateDecision.js`). The gate already
  discards replies that wait too long (`decision.action === "discard"` in
  `runtime.js`); in Claude mode that discard becomes "post as text".

## Decided details

- The tab needs each item's **text** as well as its audio (to post it if
  unspoken), and its **kind** (speak-or-post vs chat-only). The `/speech`
  protocol changes accordingly; both sides change together.
- Chat-only items carry a visible label at the start: "Takeaways:",
  "Proposed brain update:", "Could do:".
- The chat is the Convose group the bot tab is in a call with.
- The voice menu ("Voice: Puck ▾", Puck / Heart) sits next to Invite
  ClaudeBot in the notes window; the choice applies from the next line and is
  remembered between meetings.
- Speak-or-post deadline: 8 s from when the line reaches the tab.

## Builder's calls (from the review; Josh can override)

- **Tasks start only when ClaudeBot is addressed by name.** An unprompted
  look may suggest work ("Could do:") but never starts a task. The wake
  pattern is therefore a safety boundary: test misheard variants and that
  plain "Claude" does not match.
- **Busy check runs before every edit and commit**, not only at task start.
  ClaudeBot's own sessions never count as busy. Sessions whose folder merely
  contains the repo (like `~/Desktop`, where the looks run) don't count.
- **Branches:** commit on whatever branch is checked out (dated branches
  included); refuse on `main`/`master` and on a detached HEAD. Repo commit
  hooks run; if one fails, stop and report, don't retry or skip hooks.
- **Tasks may run** the repo's tests, lint and type checks. They don't
  start, stop or restart dev servers or install packages.
- **No bot tab connected:** lines still show in yellow in the notes;
  nothing is queued for later. The 8 s deadline starts when the tab receives
  the item.
- **1:1 calls:** the tab only posts in a group chat; in a 1:1 call unspoken
  lines and chat-only items stay in the notes only.
- Bot code may import app code to send messages; never the reverse.

## Left to the builder

- The structured output format of a look (e.g. JSON with `say`,
  `takeaways`, `brain_updates`, `could_do`, `task`) and the prompt wording.
- How a task runs alongside the looks (separate `claude -p` session / thread,
  its permissions and allowed Bash commands, its timeout).
- How ClaudeBot tells its own session transcripts from other sessions'.
- Where Kokoro runs (inside Transcriber's venv via `uv add mlx-audio
  misaki[en]`) and keeping the model loaded for the meeting.
- How the tab sends a chat message using the existing app code.
- Tests, following each repo's existing style.

## Self-check (added 2026-12-18)

Josh: a fix tried one way can be made pointless by a later one, and nobody will
always be there to say so. ClaudeBot checks itself; breaking the experience to
experiment is fine.

- **Log:** `docs/claudebot/fix-log.md`, one row per fix with the feedback
  behind it. A new fix adds a row and, where it can be replayed, a case.
- **Offline experiments** (free): `tests/test_self_check.py` here and
  `src/bot/__tests__/selfCheck.test.js` in convose-web switch a fix off, replay
  the past feedback and print what is lost.
- **Prompt experiments:** `uv run python self_check.py prompts` asks Claude
  several times with and without a prompt paragraph.
- **Whole review:** `uv run python self_check.py review` reads all of
  ClaudeBot, read-only, for stale or redundant things.
- **Notes:** results go to `docs/claudebot/self-check-notes.md`.
- **Removing:** a fix that loses nothing is a candidate. Check the cases cover
  its feedback, remove it in its own commit, mark its row. Safety rows stay.
- **Live experiments** (what only a real call shows) run only in the Convose
  Team Private Group, `/g/convose-team-private-group`.
- Not yet: running by itself on a schedule, and replaying recorded audio clips
  (the cases are text and timings).

## Settled with Josh

- The uncommitted voice-bot work on `feat/voice-bot` was committed as a
  checkpoint (94c9f887b, 69e98d71d); ClaudeBot builds on top of it.
  `loadtest/` stays untracked. Transcriber's `words.txt` change is Josh's and
  is left alone.
- **Busy means a Claude session is actively working in that repo**: a
  session other than ClaudeBot's own has written to its transcript under
  `~/.claude/projects/<that repo's folder>/` in the last 2 minutes. An open
  but idle session doesn't count (Josh nearly always has some open).
- **Leftover uncommitted changes get a checkpoint commit first** when the
  repo isn't busy (Josh micro-commits anyway): a separate commit of the
  *tracked* modified files only ("chore: checkpoint uncommitted work before
  ClaudeBot task", listing them), then ClaudeBot's change in its own commit.
  Untracked files are never committed or edited by ClaudeBot: they may hold
  secrets (e.g. `convose-web/loadtest/accounts.json`).
