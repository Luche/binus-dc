#!/bin/sh
# Installs binus-dc (plus uv and Python if missing), then runs the first-time setup.
#   curl -LsSf https://raw.githubusercontent.com/Luche/binus-dc/main/install.sh | sh
# Without questions: ... | sh -s -- --email you@binus.ac.id --department "Data Science" --period "2026, Even Semester"
set -eu

SOURCE="https://github.com/Luche/binus-dc/archive/refs/heads/main.zip"

if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv (installs Python tools; https://docs.astral.sh/uv)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv || echo "${XDG_BIN_HOME:-$HOME/.local/bin}/uv")"

"$UV" tool install --force --python 3.13 "$SOURCE"
"$UV" tool update-shell >/dev/null 2>&1 || true
APP="$("$UV" tool dir --bin)/binus-dc"
if [ $# -gt 0 ]; then
  "$APP" setup "$@"
else
  "$APP" setup </dev/tty
fi

echo
echo "Installed: $APP"
echo "Open a new terminal window, then run: binus-dc --dry-run"
