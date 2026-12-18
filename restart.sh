#!/bin/sh
# Quit Transcriber and open it again, to pick up Python changes.
# Running meeting notes ask whether to save first; this waits for that.
osascript -e 'tell application "Transcriber" to quit' >/dev/null 2>&1
for _ in $(seq 1 120); do
    pgrep -f "Transcriber.app/Contents/MacOS/Transcriber" >/dev/null || break
    sleep 1
done
if pgrep -f "Transcriber.app/Contents/MacOS/Transcriber" >/dev/null; then
    echo "Transcriber is still open (a question waiting?)"; exit 1
fi
open -a Transcriber && echo "Transcriber restarted"
