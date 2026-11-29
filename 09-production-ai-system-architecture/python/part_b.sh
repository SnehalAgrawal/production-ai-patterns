#!/usr/bin/env bash
# Part B (optional): the 8 evaluation questions on a local model, run in isolation (PROTOCOL-ADDENDUM.md).
#
#   ./part_b.sh            needs Ollama running and llama3.2:3b pulled; writes results/part-b-ollama.json
#                          and results/part-b-isolation.txt
#
# Isolation: refuses to start if the shared lock exists; waits for 60 s with no client on port 11434; takes the
# lock atomically (mkdir) and releases it on exit; counts the server-log lines written during the run.
# OLLAMA_LOCK and OLLAMA_LOG can override the lock directory and the server log (macOS default below).
set -euo pipefail
cd "$(dirname "$0")"
LOCK="${OLLAMA_LOCK:-${TMPDIR:-/tmp}/snehalagrawal-ollama.lock}"
LOG="${OLLAMA_LOG:-$HOME/.ollama/logs/server.log}"
OUT="../results/part-b-isolation.txt"
mkdir -p ../results

if [ -e "$LOCK" ]; then echo "lock $LOCK exists: another run is using Ollama; not starting" >&2; exit 1; fi
clients() { lsof -nP -iTCP:11434 -sTCP:ESTABLISHED 2>/dev/null | awk 'NR > 1 && $1 != "ollama"' | wc -l | tr -d ' '; }
quiet=0
while [ "$quiet" -lt 60 ]; do
  if [ "$(clients)" = "0" ]; then quiet=$((quiet + 5)); else quiet=0; fi
  sleep 5
done
mkdir "$LOCK"   # atomic: fails if another run took the lock meanwhile
trap 'rm -rf "$LOCK"' EXIT
printf '{"owner": "09-production-ai-system-architecture part_b.sh", "started": "%s"}\n' "$(date -u +%FT%TZ)" > "$LOCK/owner.json"

before=$(wc -l < "$LOG" | tr -d ' ')
start=$(date -u +%FT%TZ)
python3 freeze.py --check
python3 evaluate.py --provider ollama
end=$(date -u +%FT%TZ)
after=$(wc -l < "$LOG" | tr -d ' ')
window=$(tail -n "$((after - before))" "$LOG")
{
  echo "run window (UTC): $start to $end"
  echo "server log: $LOG, lines $before to $after"
  for ep in /api/chat /api/generate /api/tags /api/version; do
    echo "$ep: $(printf '%s\n' "$window" | grep -c "\"$ep\"" || true)"
  done
  echo "other clients in the 60 s before the run: 0 (the script waited for that)"
} > "$OUT"
cat "$OUT"
