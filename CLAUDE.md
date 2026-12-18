# Transcriber

## Priority

The call ClaudeBot's **voice** is the main focus: answering quickly, once, to
the latest thing said, and never talking over people or carrying on with
something stale. Text chat posts and the notes ClaudeBot come second.

## Keep it simple

- Before adding a rule, check whether an older one can go instead. Prefer
  removing code to adding code.
- One cause, one fix: find the root cause in the call log
  (`~/Library/Logs/Transcriber-calls/`) before changing anything.
- When a fix makes another piece unnecessary, delete that piece in the same
  change.
- Keep the progress log in `docs/claudebot/voice-bot.md` short. It is the
  brief for a fresh session.
