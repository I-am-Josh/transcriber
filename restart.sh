#!/bin/sh
# Quit Transcriber and open it again, to pick up Python changes.
# Running meeting notes are dropped without asking (the call log keeps their lines).
touch "$HOME/.transcriber-restarting"  # drop running notes, keep the dev server (dictate.py)
osascript -e 'tell application "Transcriber" to quit' >/dev/null 2>&1
for _ in $(seq 1 120); do
    pgrep -f "Transcriber.app/Contents/MacOS/Transcriber" >/dev/null || break
    sleep 1
done
if pgrep -f "Transcriber.app/Contents/MacOS/Transcriber" >/dev/null; then
    echo "Transcriber is still open (a question waiting?)"; exit 1
fi
rm -f "$HOME/.transcriber-restarting"  # it wasn't running: don't drop notes at the next quit
# Opening can fail just after a quit, so make sure it's really up.
for _ in 1 2 3 4 5; do
    open -a Transcriber
    sleep 2
    if pgrep -f "Transcriber.app/Contents/MacOS/Transcriber" >/dev/null; then
        echo "Transcriber restarted" | tee -a "$HOME/Library/Logs/Transcriber.log"; exit 0
    fi
done
echo "Transcriber didn't open again" | tee -a "$HOME/Library/Logs/Transcriber.log"; exit 1
