#!/bin/bash
# install.sh — render the launchd templates for this checkout and load them.
#
# The .plist files in deploy/launchd/ are templates: launchd requires absolute
# paths, so __PROJECT_DIR__ and __HOME__ are substituted with this checkout's
# location at install time. Safe to re-run after pulling changes.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
AGENTS_DIR="$HOME/Library/LaunchAgents"
UID_NUM="$(id -u)"

if [ ! -x "$PROJECT_DIR/.venv/bin/python" ]; then
    echo "error: $PROJECT_DIR/.venv not found — create it first:" >&2
    echo "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
    exit 1
fi

mkdir -p "$AGENTS_DIR"

for template in "$PROJECT_DIR"/deploy/launchd/*.plist; do
    name="$(basename "$template")"
    target="$AGENTS_DIR/$name"
    sed -e "s|__PROJECT_DIR__|$PROJECT_DIR|g" -e "s|__HOME__|$HOME|g" \
        "$template" > "$target"
    plutil -lint "$target" >/dev/null

    label="${name%.plist}"
    launchctl bootout "gui/$UID_NUM/$label" 2>/dev/null || true
    launchctl bootstrap "gui/$UID_NUM" "$target"
    echo "installed + loaded $label"
done

launchctl list | grep warroom || true
