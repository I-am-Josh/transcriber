# ClaudeBot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn Transcriber's "Invite Claude" into ClaudeBot: Kokoro voice, Sonnet, "ClaudeBot" wake word, speak-or-post to the call's Convose group chat, takeaways / proposed brain updates / could-do messages, and tasks that edit and commit in the real checkout behind a busy check.

**Architecture:** Transcriber (Python, `~/Desktop/transcriber`, branch `main`) does the thinking, the voice and the busy check; it serves items to the bot tab over the existing local HTTP server on 127.0.0.1:8791. The convose-web bot tab (`~/Desktop/convose-web`, branch `feat/voice-bot`, `?bot=1&voice=claude`) speaks an item if the room gives it a gap within 8 s, and otherwise posts it as a text message in the call's group chat; chat-only items go straight to chat.

**Tech Stack:** Python 3.12 + uv + pytest + PyObjC; Claude Code CLI (`claude -p`); `mlx-audio` + `misaki[en]` (Kokoro-82M); React (CRA) + Jest (`npm test`).

**Spec:** `docs/superpowers/specs/2026-12-15-claudebot-design.md` (in transcriber). Read it before any task.

## Global Constraints

- Model for looks and tasks: `sonnet`.
- Wake word: "ClaudeBot" and its mishearings; plain "Claude" must NOT wake it.
- Voices: `am_puck` shown as "Puck" (default), `af_heart` shown as "Heart". Kokoro repo id `mlx-community/Kokoro-82M-bf16`, lang code `a`, output 24 kHz → must be resampled to 16 kHz mono 16-bit for the tab.
- Speak-or-post deadline: 8 s from when the tab receives the item.
- Chat-only labels, verbatim at the start of the message: `Takeaways:`, `Proposed brain update:`, `Could do:`.
- Speaker label in notes and saved transcripts: `ClaudeBot`.
- Busy = a session other than ClaudeBot's own wrote to a `*.jsonl` under `~/.claude/projects/<repo folder>/` within the last 120 s. Folder name = the repo's absolute path with every `/` and `.` replaced by `-` (e.g. `-Users-josh-Desktop-convose-web-next`).
- Before ClaudeBot's first change to a repo in a task: if tracked files are modified, commit them alone as `chore: checkpoint uncommitted work before ClaudeBot task` with the file list in the body. Never commit or edit pre-existing untracked files; creating new files is allowed.
- Never push, never on `main`/`master` or a detached HEAD, never `--no-verify`, never switch/create/delete branches.
- Tasks start only when the batch addresses ClaudeBot by name.
- Tasks may run the repo's tests, lint and type checks; never start/stop dev servers or install packages.
- Bot code may import app code; app code (outside `src/bot/`) must never import from `src/bot/` (keeps it out of the main bundle). App → bot goes through `window.__bot` only.
- Don't commit Transcriber's `words.txt` or convose-web's `loadtest/`. Micro-commit each task. Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A task runs while looks continue** — a 5-minute task must not stop ClaudeBot from answering "ClaudeBot, …" in the meantime; a second task request while one runs gets "I'm still on the last one" instead of a second runner.
2. **Claude returns non-JSON or a malformed look** (prose, fenced JSON, missing keys) — treat it as a plain `say` line, never crash the loop or post raw JSON in chat.
3. **No bot tab, or the tab is in a 1:1 call** — items still appear in the notes; nothing piles up in the queue (items older than 30 s are dropped from it), nothing is posted to a 1:1 chat.
4. **Busy session appears mid-task** — the hook checks on every Edit/Write/commit, so a session starting work halfway blocks the next edit and the task reports it.
5. **Kokoro first use** — model loading takes seconds; the first line must not block the look thread or the HTTP handler. Load it when ClaudeBot is invited, off the main thread.

Each is pinned by a test in the owning task below.

---

### Task 1: The name, the model, the label

**Files:**
- Modify: `meeting_claude.py` (`MODEL`, `NAME`, `talks_to_claude` → `talks_to_claudebot`, prompt wording)
- Modify: `meeting.py` (speaker constant), `meeting_window.py` (button titles, yellow-line speaker check), `dictate.py` (`Line("Claude", …)`)
- Test: `tests/test_meeting_claude.py`, `tests/test_meeting.py`

**Interfaces:**
- Produces: `meeting.BOT = "ClaudeBot"` (use it everywhere the speaker "Claude" was hard-coded); `meeting_claude.talks_to_claudebot(line: Line) -> bool`; `MODEL = "sonnet"`.

- [ ] **Step 1: Write the failing tests** (replace the two name tests)

```python
@pytest.mark.parametrize("text", ["ClaudeBot, check this", "hey claude bot can you", "Clawed bot?", "cloud bot, look", "clod-bot please"])
def test_claudebot_wakes_it(text):
    assert mc.talks_to_claudebot(line(text))

@pytest.mark.parametrize("text", ["Claude, what does the gate do?", "we use Claude Code", "the bot is slow", "it runs in the cloud"])
def test_plain_claude_or_bot_does_not(text):
    assert not mc.talks_to_claudebot(line(text))

def test_its_own_lines_never_wake_it():
    assert not mc.talks_to_claudebot(line("ClaudeBot here", speaker=BOT))

def test_runs_on_sonnet():
    assert "sonnet" in mc.command("claude", None)
```

- [ ] **Step 2: Run** `uv run pytest tests/test_meeting_claude.py -q` — Expected: FAIL (`talks_to_claudebot` missing).
- [ ] **Step 3: Implement.** `NAME` matches (claude|claud|clawed|clod|cloud) + optional space/hyphen + `bot`, case-insensitive, word-bounded. Replace every hard-coded `"Claude"` speaker with `BOT` (grep all four files and the tests); button titles "Invite ClaudeBot" / "Dismiss ClaudeBot"; prompt calls it ClaudeBot and says it's addressed as "ClaudeBot". Saved transcripts and the echo filter key on `BOT`.
- [ ] **Step 4: Run** `uv run pytest -q` — Expected: all PASS.
- [ ] **Step 5: Commit** `feat: ClaudeBot — answers to its name, runs on Sonnet, labelled ClaudeBot in the notes`

### Task 2: Structured looks

**Files:**
- Modify: `meeting_claude.py` (prompt, `reply_text` → `parse_look`, `MeetingClaude.step`)
- Test: `tests/test_meeting_claude.py`

**Interfaces:**
- Produces:
  - `class Look(NamedTuple): say: str | None; takeaways: str | None; brain_update: str | None; could_do: str | None; task: str | None`
  - `parse_look(result: str | None, addressed: bool) -> Look | None` (None = nothing to say)
  - `MeetingClaude(say, post, status, start_task, …)` where `post(label: str, text: str)` gets label one of `"Takeaways:"`, `"Proposed brain update:"`, `"Could do:"`, and `start_task(request: str)` is called only when the batch addressed ClaudeBot.

- [ ] **Step 1: Write the failing tests**

```python
def test_parses_json_look():
    look = mc.parse_look('{"say": "Hi", "takeaways": "Fix interests first", "brain_update": "Josh ships simple first", "could_do": null, "task": null}', addressed=False)
    assert look == mc.Look("Hi", "Fix interests first", "Josh ships simple first", None, None)

def test_pass_is_nothing():
    assert mc.parse_look("PASS", addressed=False) is None

def test_prose_becomes_a_say_line():
    assert mc.parse_look("The gate waits 3 s.", addressed=True) == mc.Look("The gate waits 3 s.", None, None, None, None)

def test_fenced_json_is_parsed():
    assert mc.parse_look('```json\n{"say": "Yes"}\n```', addressed=True).say == "Yes"

def test_task_dropped_unless_addressed():
    look = mc.parse_look('{"task": "rename the button"}', addressed=False)
    assert look.task is None and look.could_do == "rename the button"

def test_step_routes_each_part(fake_run):  # fake_run returns one JSON look with all five keys
    said, posted, tasks = [], [], []
    claude = make_claude(fake_run, say=said.append, post=lambda l, t: posted.append((l, t)), start_task=tasks.append)
    claude.hear([line("ClaudeBot, rename it")]); claude.step()
    assert said == ["On it."]
    assert [l for l, _ in posted] == ["Takeaways:", "Proposed brain update:", "Could do:"]
    assert tasks == ["rename the button"]
```

- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** Prompt asks for exactly one JSON object with those five keys (null when empty) or `PASS`; describes each key per the spec (takeaways = actionable things; brain_update = values/preferences/project understanding it is learning; could_do = suggestions; task = a concrete change Josh or Eapen asked it to make, only when addressed). Keep one-to-three-sentence `say`. `step()` computes `addressed = any(talks_to_claudebot(l) for l in batch)`.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat: ClaudeBot's looks return what to say, takeaways, a proposed brain update, ideas and a task`

### Task 3: Busy check and checkpoint

**Files:**
- Create: `claudebot_guard.py` (pure logic + git helpers), `claudebot_hook.py` (PreToolUse entry point: reads hook JSON on stdin, prints a decision)
- Test: `tests/test_claudebot_guard.py`

**Interfaces:**
- Produces:
  - `project_folder(repo: Path, home: Path) -> Path` → `home/.claude/projects/<slug>`
  - `is_busy(repo: Path, now: float, home: Path, window: float = 120) -> bool`
  - `repo_of(path: Path) -> Path | None` (`git rev-parse --show-toplevel`)
  - `check(path: Path, tool: str, state: dict, now: float, home: Path, git=run_git) -> tuple[bool, str]` → (allowed, reason). Refuses: busy repo; branch `main`/`master`; detached HEAD; an existing untracked target file. On the first allowed call for a repo (tracked in `state["repos"]`), commits any modified tracked files as the checkpoint commit first.
  - Hook output format: Claude Code PreToolUse JSON (`{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": …}}`); state file `~/.claudebot/<session_id>.json`.

- [ ] **Step 1: Write the failing tests** (use `tmp_path` git repos and a fake `home`)

```python
def test_slug_matches_claude_code(tmp_path):
    assert guard.project_folder(Path("/Users/josh/Desktop/convose-web-next"), tmp_path).name == "-Users-josh-Desktop-convose-web-next"

def test_busy_when_a_session_wrote_recently(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW - 30)
    assert guard.is_busy(repo, NOW, home)

def test_idle_session_is_not_busy(repo, home):
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW - 600)
    assert not guard.is_busy(repo, NOW, home)

def test_parent_folder_session_does_not_count(repo, home):  # ClaudeBot's own runs live in ~/Desktop
    touch(guard.project_folder(repo.parent, home) / "s.jsonl", mtime=NOW)
    assert not guard.is_busy(repo, NOW, home)

def test_refuses_on_main(repo_on_main, home): assert guard.check(...)[0] is False
def test_refuses_detached_head(...): ...
def test_refuses_existing_untracked_file(...): ...
def test_new_file_is_allowed(...): ...

def test_checkpoints_tracked_changes_once(repo, home):
    modify(repo / "a.txt"); state = {}
    assert guard.check(repo / "b.txt", "Edit", state, NOW, home)[0]
    assert last_commit_subject(repo) == "chore: checkpoint uncommitted work before ClaudeBot task"
    assert "a.txt" in last_commit_body(repo)
    modify(repo / "b.txt")  # ClaudeBot's own change now
    guard.check(repo / "b.txt", "Edit", state, NOW, home)
    assert commit_count(repo) == 2  # initial + one checkpoint, not another

def test_untracked_files_never_checkpointed(repo, home): ...

def test_busy_mid_task_blocks_next_edit(repo, home):  # Review Focus 4
    state = {}; assert guard.check(repo / "b.txt", "Edit", state, NOW, home)[0]
    touch(guard.project_folder(repo, home) / "s.jsonl", mtime=NOW)
    assert guard.check(repo / "b.txt", "Edit", state, NOW, home)[0] is False
```

Plus one test of `claudebot_hook.main(stdin_json, …)` producing the deny JSON for a busy repo and nothing (exit 0) for an allowed edit.

- [ ] **Step 2: Run** `uv run pytest tests/test_claudebot_guard.py -q` — FAIL.
- [ ] **Step 3: Implement.** The hook handles `Edit`, `Write`, `NotebookEdit` (path = `tool_input.file_path`) and `Bash` whose command starts with `git commit` (repo = `tool_input` cwd / the hook's `cwd`). For a busy repo, the reason says which repo and "someone's Claude session is working there".
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: ClaudeBot's busy check and checkpoint commit, as a PreToolUse hook`

### Task 4: Running a task beside the looks

**Files:**
- Create: `meeting_task.py`
- Test: `tests/test_meeting_task.py`

**Interfaces:**
- Consumes: `claudebot_hook.py` path (Task 3); `find_claude()` and `FOLDER` from `meeting_claude.py`.
- Produces: `class TaskRunner(say, run=subprocess.run, claude=None)` with `start(request: str, transcript: str) -> bool` (False and `say("I'm still on the last task.")` if one is running), `busy() -> bool`, `stop()`. Runs in its own thread; when done calls `say(summary)` (commit hash(es) and where to look, or why it held off).
- `task_command(claude: str, settings_path: Path) -> list[str]`: `claude -p --output-format json --model sonnet --permission-mode acceptEdits --settings <settings_path> --strict-mcp-config --setting-sources project,local --allowedTools "Read Grep Glob Edit Write Bash(git status:*) Bash(git diff:*) Bash(git log:*) Bash(git add:*) Bash(git commit:*) Bash(npm test:*) Bash(npm run lint:*) Bash(npx tsc:*) Bash(uv run pytest:*)" --disallowedTools "Bash(git push:*) Bash(git checkout:*) Bash(git switch:*) Bash(git branch:*) Bash(git reset:*) Bash(npm install:*)"`, cwd `~/Desktop`, timeout 900 s. The settings file registers the PreToolUse hook for `Edit|Write|NotebookEdit|Bash`.

- [ ] **Step 1: Write the failing tests**

```python
def test_second_task_while_running_is_refused(slow_run):  # Review Focus 1
    said = []; r = TaskRunner(said.append, run=slow_run)
    assert r.start("a", "") and not r.start("b", "")
    assert said == ["I'm still on the last task."]

def test_reports_result(fake_run):  # fake_run returns {"result": "Committed 1a2b3c in convose-web-next; see /chat"}
    said = []; r = TaskRunner(said.append, run=fake_run); r.start("x", ""); r.join()
    assert said == ["Committed 1a2b3c in convose-web-next; see /chat"]

def test_command_never_allows_push():
    cmd = task_command("claude", Path("/s.json"))
    assert "sonnet" in cmd and "Bash(git push:*)" in cmd[cmd.index("--disallowedTools") + 1]

def test_timeout_is_reported(timeout_run): ...
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Task prompt: the request, the last ~40 transcript lines for context, the rules from Global Constraints (one commit per change, tell where to see it, keep the summary to one or two spoken sentences).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: ClaudeBot runs a task in its own session while it keeps listening`

### Task 5: Kokoro voice and the new /speech protocol

**Files:**
- Modify: `meeting_voice.py`, `pyproject.toml` / `uv.lock` (`uv add mlx-audio "misaki[en]"`)
- Test: `tests/test_meeting_voice.py`

**Interfaces:**
- Produces:
  - `VOICES = {"Puck": "am_puck", "Heart": "af_heart"}`; `Voice.set_voice(name: str)`; `Voice.voice_name -> str`; `Voice.load()` (loads Kokoro in a background thread; idempotent).
  - `resample_24k_to_16k(pcm: np.ndarray[int16]) -> np.ndarray[int16]`
  - `Voice.say(text) -> bool` (kind `"say"`, with audio) and `Voice.post(text) -> bool` (kind `"post"`, no audio). Both False if no tab connected.
  - `GET /speech` → 200 `application/json` `{"id": int, "kind": "say"|"post", "text": str, "pcm": base64 | null}` or 204. Items older than 30 s are dropped from the queue.
  - Choice persisted at `~/Library/Application Support/Transcriber/claudebot.json` (`{"voice": "Puck"}`).

- [ ] **Step 1: Write the failing tests** (fake synthesizer; no model in tests)

```python
def test_say_item_carries_text_and_audio(voice_with_tab):
    voice_with_tab.say("hi"); item = json.loads(get_speech(voice_with_tab))
    assert item["kind"] == "say" and item["text"] == "hi" and base64.b64decode(item["pcm"])

def test_post_item_has_no_audio(voice_with_tab):
    voice_with_tab.post("Takeaways: x"); item = json.loads(get_speech(voice_with_tab))
    assert item == {"id": ANY, "kind": "post", "text": "Takeaways: x", "pcm": None}

def test_stale_items_are_dropped(voice_with_tab, clock):  # Review Focus 3
    voice_with_tab.say("old"); clock.advance(31); assert get_speech(voice_with_tab, wait=0) is None

def test_resample_length():
    assert len(resample_24k_to_16k(np.zeros(2400, np.int16))) == 1600

def test_voice_choice_persists(tmp_path):
    Voice(settings=tmp_path / "c.json").set_voice("Heart")
    assert Voice(settings=tmp_path / "c.json").voice_name == "Heart"

def test_say_before_model_loaded_does_not_block(...):  # Review Focus 5: say() returns at once; audio is made on the voice's own thread
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** Synthesis on a worker thread fed by `say()`; `speakable()` stays. Remove the `say -v` path. Resampling may use `np.interp`.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS. Then make one real line once: `uv run python -c "from meeting_voice import Voice; …"` and listen.
- [ ] **Step 5: Commit** `feat: ClaudeBot speaks with Kokoro (Puck or Heart) and hands the tab text with each line`

### Task 6: Wiring and the window

**Files:**
- Modify: `dictate.py` (`toggle_claude`, `claude_says`, new `claudebot_posts`, `TaskRunner` lifetime), `meeting_window.py` (voice popup "Voice: Puck ▾" next to the Invite button), `README.md` (Meeting notes section)
- Test: `tests/test_dictate.py` (only what's testable without AppKit)

**Interfaces:**
- Consumes: `MeetingClaude(say, post, status, start_task)` (Task 2), `TaskRunner` (Task 4), `Voice.say/post/set_voice/load` (Task 5).
- Produces: chat-only items appear in the notes as `ClaudeBot` lines starting with their label, and go to `voice.post`. Inviting calls `voice.load()`. Dismissing stops the TaskRunner's waiting (a running task finishes but its report is only written in the notes).

- [ ] **Step 1: Write the failing test** — `test_posts_show_in_notes_with_label`: calling the meeting's `claudebot_posts("Takeaways:", "x")` appends `Line(BOT, …, "Takeaways: x")` and calls `voice.post("Takeaways: x")`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement**, then build the app with `./build_app.sh`.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS. Run `uv run meeting_window.py` (demo) and check the popup switches and survives a restart.
- [ ] **Step 5: Commit** `feat: the notes window has ClaudeBot's voice menu, and its takeaways show in the notes`

### Task 7 (convose-web): The tab speaks or posts

**Files:**
- Modify: `src/bot/claudeVoice.js` (parse JSON items), `src/bot/runtime.js` (Claude-mode item queue, 8 s deadline, `setPostToChat`)
- Create: `src/bot/claudeItems.js` (pure)
- Test: `src/bot/__tests__/claudeVoice.test.js`, `src/bot/__tests__/claudeItems.test.js`

**Interfaces:**
- Produces:
  - `connectClaudeVoice({ onItem, onOpen, onClose, fetchImpl, url })` — `onItem({ id, kind, text, pcm16 })` (`pcm16` an `Int16Array` or null). Keep the handle shape `connectAgent` has.
  - `claudeItems.js`: `expireUnspoken(items, now, deadlineMs = 8000) -> { waiting, expired }` where `items` are `{ id, text, pcm16, receivedAt }` not yet flushed to the mic.
  - `window.__bot.setPostToChat(fn | null)`; the runtime calls it with the text for `kind: "post"` items, for expired items, and for items the gate discards as stale. If none is set, it logs `[bot] no group chat to post to` and drops the text.
- In Claude mode, `pendingPcm` holds items, not bare chunks; an item flushed to the mic counts as spoken and is never posted.

- [ ] **Step 1: Write the failing tests**

```js
test("an item not spoken within 8 s expires", () => {
  const { waiting, expired } = expireUnspoken([{ id: 1, receivedAt: 0 }, { id: 2, receivedAt: 5000 }], 8001)
  expect(expired.map((i) => i.id)).toEqual([1])
  expect(waiting.map((i) => i.id)).toEqual([2])
})
test("parses a post item without audio", async () => { /* fetchImpl returns {kind:"post", text:"Takeaways: x", pcm:null} → onItem gets pcm16 null */ })
test("parses a say item's base64 audio into Int16Array", async () => { /* … */ })
test("204 calls nothing", async () => { /* … */ })
```

- [ ] **Step 2: Run** `CI=true npm test -- src/bot` — FAIL.
- [ ] **Step 3: Implement.** ElevenLabs mode is unchanged (its tests must still pass).
- [ ] **Step 4: Run** `CI=true npm test -- src/bot` — PASS.
- [ ] **Step 5: Commit** `feat(bot): in Claude mode a line the room gives no gap for within 8 s is posted to the chat instead`

### Task 8 (convose-web): Posting into the group chat

**Files:**
- Modify: `src/components/QuickScreenGroupCall/QuickScreenGroupCall.js` (one effect, beside the existing bot effects)
- Create: `src/components/QuickScreenGroupCall/botChat.js` (pure: builds the send payload)
- Test: `src/components/QuickScreenGroupCall/__tests__/botChat.test.js`

**Interfaces:**
- Consumes: `window.__bot.setPostToChat` (Task 7); `sendMessage` from `src/redux/actions/chats.js`.
- Produces: `botChatMessage({ chatId, text }) -> payload | null` (null for a 1:1 chat id, i.e. one containing `-`); the effect registers `(text) => dispatch(sendMessage(botChatMessage(...)))` while in a group call and `setPostToChat(null)` on cleanup.

- [ ] **Step 1: Write the failing tests**

```js
test("no payload for a 1:1 chat", () => expect(botChatMessage({ chatId: "a-b", text: "x" })).toBeNull())
test("a text message for a group", () => expect(botChatMessage({ chatId: "grp", text: "x" })).toMatchObject({ chatId: "grp" }))
```

The message's shape must match what the chat input sends for a plain text message — find that call site (search for `sendMessage(` in the chat input component) and mirror it; assert those fields in the test.

- [ ] **Step 2: Run** `CI=true npm test -- QuickScreenGroupCall` — FAIL.
- [ ] **Step 3: Implement.** `botChat.js` must not import from `src/bot/`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(bot): ClaudeBot's chat items are sent as the bot account into the call's group chat`

### Task 9: End-to-end check

- [ ] Start convose-web (`npm start` in `~/Desktop/convose-web`); in local Playwright, open two tabs: the test account (`10@2.in` / `asdfasdf`) in the owned test group `/g/claude-test-group`, and a bot tab with `?bot=1&voice=claude` logged into a second account, both in the group call.
- [ ] Start meeting notes in Transcriber, Invite ClaudeBot. Feed it lines (play speech near the mic or use a test hook) and check: a spoken line plays in the call; with constant talking it shows up as a chat message after about 8 s; a `Takeaways:` message appears in the group chat; switching Puck/Heart changes the next line.
- [ ] "ClaudeBot, change the text X to Y in convose-web-next" with no other session active → a checkpoint commit if needed, then ClaudeBot's commit, visible on localhost:3000. With this session actively working in that repo → it holds off and says so.
- [ ] Update the spec's "Settled" section with anything learned; commit.
