# Claude in the meeting notes — design

**Date:** 2026-12-14 · **Status:** approved in conversation

## Why

Meetings with Eapen (developer) spend a lot of time working out what a problem
really is. Claude, with the Convose repos at hand, should help get there
faster: answer what the code does, and say so when the conversation is going
down a less valuable path than one that's available. Whether its contributions
are good enough is the open question; this step is to find out.

## What

- The meeting notes window gets an **Invite Claude** button (it becomes
  **Dismiss Claude**). Claude joins only when invited, for the rest of that
  meeting, and catches up on everything said so far.
- Claude's lines appear in the transcript in **yellow**, as `Claude:`, and are
  saved with the notes.
- It looks at the new talk at a pause, about every 45 s, and at once when a
  line mentions Claude by name. Most looks end in silence (it answers `PASS`).

## Non-goals (for now)

- Voice in the call. Deliberately later, once the text contributions prove
  worth hearing. Plan for then: free local TTS → Covo's bot tab fake mic in
  convose-web; the transcriber drops Claude's own voice coming back as "Them".
- The "Convose brain" (keeping values/goals said in meetings).
- Showing Claude's lines to Eapen (screen share covers it).

## How

The transcriber runs the Claude Code CLI itself, as convose-web's AI Assist
does (`public/assist-draft.js`): `claude -p --output-format json`, one session
per meeting continued with `--resume`, working in `~/Desktop` where the
Convose repos live. Read-only tools only (Read, Grep, Glob, git log/show/diff,
web search); no edits. `--strict-mcp-config --setting-sources project,local`
skip MCP servers, plugins and hooks: a call then costs ~40% fewer tokens and
starts in about a second.

Approaches considered: (A) an interactive Claude Code session watching a
transcript file: no control over how often it thinks or what it costs, and
its context fills over an hour; (C) Claude as a call participant through
Covo's tab: needs a local bridge and only has a weaker transcript, so it
belongs with the voice step. (B, this) was chosen.

Claude's lines enter the transcript on the worker thread, like every other
line, so the window's paragraph indices stay in step.

## Voice (added the same day)

Built after all, to try it. `meeting_voice.py` makes speech with macOS `say`
(16 kHz PCM) and serves it on 127.0.0.1:8791 by long-poll, to localhost pages
only. convose-web's bot tab with `?bot=1&voice=claude` (`src/bot/claudeVoice.js`)
fetches it in place of the ElevenLabs agent and plays it through the bot mic
behind the existing speaking gate. One way only: Claude still hears the meeting
through the transcript. A Them/Me line whose words match a spoken Claude line
within two minutes is dropped as its voice coming back (`is_claude_voice`).
