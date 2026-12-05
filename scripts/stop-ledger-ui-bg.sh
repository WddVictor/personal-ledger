#!/bin/bash
# Stop the background review workbench started by start-ledger-ui-bg.sh.
set -u

DATA_HOME="${LEDGER_HOME:-$HOME/.personal-ledger}"
PORT_FILE="$DATA_HOME/ui.port"
PID_FILE="$DATA_HOME/ui.pid"
STOPPED=0

if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    CMD="$(ps -p "$PID" -o command= 2>/dev/null || true)"
    case "$CMD" in
      *ledger*ui*)
        kill "$PID" 2>/dev/null && STOPPED=1
        ;;
      *)
        echo "PID $PID 不是 ledger ui，跳过" >&2
        ;;
    esac
  fi
  rm -f "$PID_FILE" "$PORT_FILE"
fi

if [ "$STOPPED" -eq 0 ]; then
  for port in 8765 8766 8767; do
    for PID in $(lsof -tiTCP:${port} -sTCP:LISTEN 2>/dev/null || true); do
      CMD="$(ps -p "$PID" -o command= 2>/dev/null || true)"
      case "$CMD" in
        *ledger*ui*|*ledger.cli*ui*)
          kill "$PID" 2>/dev/null && STOPPED=1
          ;;
      esac
    done
  done
fi

if [ "$STOPPED" -eq 1 ]; then
  echo "个人账本服务已停止"
else
  echo "没有发现运行中的个人账本服务"
fi
