# ClaudeBot self-check notes

Newest at the bottom. `self_check.py` appends here.

## 2026-12-18, first review (by reading only)

Nothing was run: `uv` and `npm` weren't on the task's path, so neither
self-check test file has ever run. Nothing was removed.

Since the split into a notes ClaudeBot and a call ClaudeBot, these look stale:

- `dictate.claudebot_posts` only writes in the notes, so nothing calls
  `Voice.post`. That leaves the chat-only path unused: `Voice.post` here and the
  "post" kind in convose-web's `claudeVoice.js` and `runtime.js`. (Posting a
  line the room gave no gap for is separate and still used.)
  Experiment: remove `Voice.post` and run both test suites.
- `tests/test_dictate.py::test_posts_show_in_notes_with_label` still expects
  `voice.posted == ["Takeaways: x"]`, so it should fail now.
- `README.md` (ClaudeBot's voice, Talking to) still says each yellow line is
  spoken and that takeaways go to the chat.
- The ClaudeBot design doc says an 8 s deadline; the code uses 15 s.
- `meeting_task.py` asks for an Opus co-author line but runs Sonnet (only Josh
  can change that file).
- F01: `words.txt` already turns "Clawed bot" and "Claud bot" into "Claude
  bot", so those two spellings only matter for the joined forms ("Clawedbot").
  No record shows the joined forms were ever heard: check real transcripts
  before dropping them.
