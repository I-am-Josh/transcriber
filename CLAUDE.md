# Transcriber

## Priority

The call ClaudeBot's **voice** is the main focus: answering quickly, once, to
the latest thing said, and never talking over people or carrying on with
something stale. Text chat posts and the notes ClaudeBot come second.

## Keep it simple

- Before adding a rule, check whether an older one can go instead. Prefer
  removing code to adding code.
- Start with the last call's report: `.venv/bin/python call_events.py` (what people
  heard, in that order, how long each reply took, and the problems found).
- One cause, one fix: find the root cause in the call log
  (`~/Library/Logs/Transcriber-calls/`) before changing anything.
- When a fix makes another piece unnecessary, delete that piece in the same
  change.
- After committing a change, run `./restart.sh` yourself so Josh has it (he asked
  for this, 2026-12-22). Not while a call or meeting notes are running: it ends
  them, so say it is waiting and restart once they are over.
- Keep the progress log in `docs/claudebot/voice-bot.md` short. It is the
  brief for a fresh session.

## What belongs here

Dictation, meeting notes and ClaudeBot. Claude chats, terminals and running dev
servers are in Convose Terminal (`~/Desktop/convose-terminal`): Fn+Control only
opens a chat there (`convose_app.py`). The window (`main_window.py`) is the
meeting notes, and nothing is recorded until Josh presses Start.
