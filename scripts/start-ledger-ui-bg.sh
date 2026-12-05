#!/bin/bash
# Start or reuse the local review workbench without a terminal window.
# Reuses only a running server with the same build_id; stale servers are stopped.
set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

DATA_HOME="${LEDGER_HOME:-$HOME/.personal-ledger}"
mkdir -p "$DATA_HOME"
PORT_FILE="$DATA_HOME/ui.port"
PID_FILE="$DATA_HOME/ui.pid"
LOG_FILE="$DATA_HOME/ui.log"
OPEN_CMD="${LEDGER_OPEN_CMD:-/usr/bin/open}"

if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  PYTHON="$REPO_ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
else
  echo "没有找到 python3。" >&2
  exit 1
fi

if [ -x "$REPO_ROOT/.venv/bin/ledger" ]; then
  LEDGER="$REPO_ROOT/.venv/bin/ledger"
elif command -v ledger >/dev/null 2>&1; then
  LEDGER="$(command -v ledger)"
else
  echo "没有找到 ledger。先在项目目录执行 python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]'" >&2
  exit 1
fi

CURRENT_BUILD="$("$PYTHON" -c 'from ledger.web.build import build_id; print(build_id())' 2>/dev/null || true)"

open_workbench() {
  local port="$1"
  echo "$port" > "$PORT_FILE"
  "$OPEN_CMD" "http://127.0.0.1:${port}/"
}

for port in 8765 8766 8767; do
  HEALTH="$(curl -fsS --max-time 1 "http://127.0.0.1:${port}/api/health" 2>/dev/null || true)"
  if [ -n "$HEALTH" ]; then
    INFO="$(
      printf '%s' "$HEALTH" |
        "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("build_id",""), d.get("pid",""))' 2>/dev/null || true
    )"
    RUNNING_BUILD="${INFO%% *}"
    RUNNING_PID="${INFO#* }"
    if [ -n "$CURRENT_BUILD" ] && [ "$RUNNING_BUILD" = "$CURRENT_BUILD" ]; then
      if [ -n "$RUNNING_PID" ]; then
        echo "$RUNNING_PID" > "$PID_FILE"
      fi
      open_workbench "$port"
      exit 0
    fi
    if [ -n "$RUNNING_PID" ] && kill -0 "$RUNNING_PID" 2>/dev/null; then
      CMD="$(ps -p "$RUNNING_PID" -o command= 2>/dev/null || true)"
      case "$CMD" in
        *ledger*ui*)
          printf '[%s] stale server build=%s, restarting\n' "$(date '+%Y-%m-%d %H:%M:%S')" "${RUNNING_BUILD:-unknown}" >> "$LOG_FILE"
          kill "$RUNNING_PID" 2>/dev/null || true
          sleep 0.5
          ;;
      esac
    fi
    continue
  fi

  # Legacy servers do not have /api/health yet.
  if curl -fsS --max-time 1 "http://127.0.0.1:${port}/api/review" >/dev/null 2>&1; then
    OLD_PID="$(lsof -tiTCP:${port} -sTCP:LISTEN 2>/dev/null | head -1)"
    if [ -n "$OLD_PID" ]; then
      CMD="$(ps -p "$OLD_PID" -o command= 2>/dev/null || true)"
      case "$CMD" in
        *ledger*ui*)
          printf '[%s] legacy server without health, restarting\n' "$(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
          kill "$OLD_PID" 2>/dev/null || true
          sleep 0.5
          ;;
      esac
    fi
  fi
done

PORT=""
for candidate in 8765 8766 8767; do
  if ! lsof -nP -iTCP:${candidate} -sTCP:LISTEN >/dev/null 2>&1; then
    PORT="$candidate"
    break
  fi
done

if [ -z "$PORT" ]; then
  echo "8765–8767 都被占用了。请释放一个端口，或手动执行 .venv/bin/ledger ui --port 8877" >&2
  exit 1
fi

printf '\n[%s] starting ledger ui on %s (build %s)\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$PORT" "${CURRENT_BUILD:-unknown}" >> "$LOG_FILE"
nohup "$LEDGER" ui --no-open --port "$PORT" >> "$LOG_FILE" 2>&1 </dev/null &
PID=$!
echo "$PID" > "$PID_FILE"
echo "$PORT" > "$PORT_FILE"

for _ in $(seq 1 30); do
  if curl -fsS --max-time 1 "http://127.0.0.1:${PORT}/api/review" >/dev/null 2>&1; then
    open_workbench "$PORT"
    exit 0
  fi
  if ! kill -0 "$PID" 2>/dev/null; then
    break
  fi
  sleep 0.2
done

echo "个人账本启动失败。日志：$LOG_FILE" >&2
tail -n 20 "$LOG_FILE" >&2 2>/dev/null || true
exit 1
