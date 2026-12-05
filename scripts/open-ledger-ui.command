#!/bin/bash
# Double-click this file in Finder to open the local review workbench.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP="$HOME/Applications/个人账本.app"

if [ -d "$APP" ]; then
  open "$APP"
  exit 0
fi

exec "$SCRIPT_DIR/start-ledger-ui-bg.sh"
