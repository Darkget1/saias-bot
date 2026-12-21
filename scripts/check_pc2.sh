#!/usr/bin/env bash
# Run from the deployed repository on PC2. No bot imports or service changes.
set -euo pipefail
cd /home/pc2/bot/saias-bot2
test "$(hostname -s)" = pc2
test "$(systemctl show -p WorkingDirectory --value iris2.service)" = "$PWD"
git log -1 --oneline
systemctl show iris2.service -p ActiveState -p SubState -p MainPID -p NRestarts
systemctl is-active --quiet iris2.service
test "$(adb -s 127.0.0.1:5556 get-state)" = device
echo "ADB 127.0.0.1:5556 OK"
venv/bin/python -B - "$@" <<'PY'
import sqlite3
import sys
from contextlib import closing
from bots import rune_sync

with closing(sqlite3.connect("file:iris.db?mode=ro", uri=True)) as db:
    db.row_factory = sqlite3.Row
    current = rune_sync.current(db.cursor())
print("운영 DB", rune_sync.label(current))
if "--sheet" in sys.argv:
    latest, state = rune_sync.read_sheet(preview=True)
    print("시트", state, rune_sync.label(latest))
    print(rune_sync.changes(current, latest) or "룬 변경 없음")
PY
