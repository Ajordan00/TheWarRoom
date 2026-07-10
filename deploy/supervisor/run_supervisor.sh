#!/bin/bash
# run_supervisor.sh — War Room daily supervisor (launchd, weekdays ~09:50 ET).
#
# Deterministically gathers the day's evidence (scheduler log, SQLite audit
# tables, screener CSV, validation gate), then asks Claude (headless `claude -p`)
# for a judgment. Writes a dated report to outputs/supervisor/ and posts a macOS
# notification with the one-line verdict. Degrades gracefully: if the claude CLI
# is unavailable, the raw evidence is still saved and a notification still fires.

set -u
# launchd provides a minimal PATH; add the places claude/node actually live.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
BOT_DIR="/Users/anthonyjordan/Desktop/TradeBot"
LOG_FILE="$HOME/Library/Logs/warroom-driver.log"
TODAY="$(date +%F)"
REPORT_DIR="$BOT_DIR/outputs/supervisor"
REPORT="$REPORT_DIR/report_$TODAY.md"
mkdir -p "$REPORT_DIR"
cd "$BOT_DIR" || exit 1

# Weekends: nothing scheduled, nothing to supervise.
dow="$(date +%u)"
if [ "$dow" -ge 6 ]; then exit 0; fi

notify() {  # $1 = message
    # tr instead of ${var//\"/'}: that expansion mis-parses under macOS bash 3.2.
    local msg
    msg="$(printf '%s' "$1" | tr '"' "'" | cut -c1-200)"
    osascript -e "display notification \"$msg\" with title \"War Room Supervisor\"" 2>/dev/null
}

# ── Locate a claude binary: PATH → ~/.local/bin → desktop-app bundle ─────────
CLAUDE_BIN="$(command -v claude 2>/dev/null || true)"
if [ -z "$CLAUDE_BIN" ] && [ -x "$HOME/.local/bin/claude" ]; then
    CLAUDE_BIN="$HOME/.local/bin/claude"
fi
if [ -z "$CLAUDE_BIN" ]; then
    CLAUDE_BIN="$(ls -t "$HOME/Library/Application Support/Claude/claude-code-vm/"*/claude 2>/dev/null | head -1 || true)"
fi

# ── Gather evidence ───────────────────────────────────────────────────────────
SCHED_STATUS="$(launchctl list 2>/dev/null | grep com.warroom. || echo 'NO WARROOM SERVICES LOADED')"
SCHED_LOG="$(tail -n 300 "$LOG_FILE" 2>/dev/null || echo '(no scheduler log)')"
CSV_STATUS="$(ls -la "outputs/screener_${TODAY}.csv" 2>/dev/null || echo "MISSING: outputs/screener_${TODAY}.csv")"
VALIDATION="$(cat outputs/validation_log.json 2>/dev/null || echo '(no validation log)')"

DB="war_room.db"
VERDICTS="$(sqlite3 -header -column "$DB" \
    "SELECT ticker, verdict, conviction, is_fallback FROM boss_verdicts WHERE run_date='$TODAY' ORDER BY conviction DESC;" 2>/dev/null)"
EXECUTIONS="$(sqlite3 -header -column "$DB" \
    "SELECT ticker, action_taken, CAST(notional_usd AS INT) AS usd, COALESCE(block_reason,'') AS blocked FROM execution_log WHERE run_date='$TODAY';" 2>/dev/null)"
FALLBACKS="$(sqlite3 "$DB" "SELECT COUNT(*) FROM boss_verdicts WHERE run_date='$TODAY' AND is_fallback=1;" 2>/dev/null || echo '?')"

EVIDENCE="# War Room evidence — $TODAY $(date +%H:%M)

## launchd scheduler service
$SCHED_STATUS

## Today's screener CSV
$CSV_STATUS

## Model validation gate (walk-forward)
$VALIDATION

## Boss verdicts today (SQLite)
${VERDICTS:-'(none — pipeline has not logged verdicts today)'}

## Fallback verdicts today: $FALLBACKS

## Executions today (SQLite)
${EXECUTIONS:-'(none logged today)'}

## Scheduler log (last 300 lines)
\`\`\`
$SCHED_LOG
\`\`\`
"

INSTRUCTIONS="You are the daily supervisor for the War Room trading system. It should have run this morning: equity screener ~06:30 ET (writes today's CSV + Supabase upload), agent pipeline ~08:00 ET (debates -> verdicts -> paper trades on Alpaca). The evidence is attached as input.

Reply in EXACTLY this format:
STATUS: OK | DEGRADED | DOWN — <one sentence>
Then a short markdown report (max ~15 lines): what ran, what didn't, notable trades/blocks, fallback verdicts (LLM outages), confidence-gate state (rolling_ic_last3 below 0.02 means the model is in a low-signal regime — mention it), Supabase upload failures, and the single most important action for the operator. Known context: the Supabase project may still be paused (uploads fail with DNS errors — report it as a known issue, not an emergency). Do not invent data not present in the evidence."

# ── Judgment ──────────────────────────────────────────────────────────────────
ANALYSIS=""
if [ -n "$CLAUDE_BIN" ]; then
    if ! ANALYSIS="$(printf '%s' "$EVIDENCE" | "$CLAUDE_BIN" -p "$INSTRUCTIONS" --model haiku 2>>"$REPORT_DIR/supervisor_errors.log")"; then
        ANALYSIS=""
    fi
fi

if [ -n "${ANALYSIS:-}" ]; then
    printf '%s\n\n---\n\n%s\n' "$ANALYSIS" "$EVIDENCE" > "$REPORT"
    STATUS_LINE="$(printf '%s' "$ANALYSIS" | grep -m1 '^STATUS:' || echo 'STATUS: see report')"
    notify "$STATUS_LINE"
    echo "[supervisor] $TODAY $STATUS_LINE (report: $REPORT)"
else
    printf 'STATUS: UNKNOWN — claude CLI unavailable or errored; raw evidence below.\n\n%s\n' "$EVIDENCE" > "$REPORT"
    notify "Supervisor could not run Claude — raw evidence saved. Check $REPORT"
    echo "[supervisor] $TODAY claude unavailable; raw evidence saved to $REPORT"
fi
