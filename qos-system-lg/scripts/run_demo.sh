#!/usr/bin/env bash
set -euo pipefail

# QoS Demo one-click startup script (new implementation in this directory)
# QoS Demo 一键启动脚本（本目录新实现）
#
# Features:
# 功能：
# 1) Start the A2A executor (8010)
# 1) 启动 A2A 执行器（8010）
# 2) Start the LangGraph orchestrator (8009)
# 2) 启动 LangGraph 编排器（8009）
# 3) Trigger a demo workflow and output logs step by step
# 3) 触发一次 demo workflow 并“走一步打印一步”输出
#
# Notes: To write seed data, run `scripts/seed_multipath_demo.py` separately
#        (so you can re-run verification after fixes).
# 说明：写入 seed 数据请单独运行 `scripts/seed_multipath_demo.py`
#      （便于你修复后重复触发验证）。

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$ROOT_DIR/logs"
mkdir -p "$LOG_DIR"

export PYTHONPATH="$ROOT_DIR"
export PYTHONUNBUFFERED="${PYTHONUNBUFFERED:-1}"
export PYTHONWARNINGS="${PYTHONWARNINGS:-ignore}"
# Demo logs are meant for human inspection; print full JSON payloads by default.
# Set QOS_RUNLOG_TRUNCATE=1 to restore compact "..." previews.
export QOS_RUNLOG_TRUNCATE="${QOS_RUNLOG_TRUNCATE:-0}"

DEFAULT_PYTHON_BIN="/Users/macbookpro/Desktop/咸鱼项目/2026/0120/LLM_Nokia_0109_en/qos-system-lg/venv/bin/python"
PYTHON_BIN="${PYTHON_BIN:-}"
if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x "$DEFAULT_PYTHON_BIN" ]]; then
    PYTHON_BIN="$DEFAULT_PYTHON_BIN"
  else
    PYTHON_BIN="python3"
  fi
fi

echo "[demo] note: seed is not run here by default."
echo "[demo]       seed with: $PYTHON_BIN $ROOT_DIR/scripts/seed_multipath_demo.py"
echo "[demo]       or run this script with: DEMO_SEED=1 ./scripts/run_demo.sh"

DEMO_SEED="${DEMO_SEED:-0}"
if [[ "$DEMO_SEED" == "1" ]]; then
  echo "[demo] seeding (DEMO_SEED=1)..."
  "$PYTHON_BIN" "$ROOT_DIR/scripts/seed_multipath_demo.py" >"$LOG_DIR/seed.log" 2>&1 || {
    echo "[demo] seed failed, tail:"
    tail -n 120 "$LOG_DIR/seed.log" || true
    exit 1
  }
  echo "[demo] seed done"
fi

export EXECUTOR_HOST="127.0.0.1"
export EXECUTOR_PORT="8010"
export EXECUTOR_AGENT_CARD_URL="http://127.0.0.1:8010/.well-known/agent-card.json"

UVICORN_LOG_LEVEL="${UVICORN_LOG_LEVEL:-warning}"
UVICORN_ACCESS_LOG="${UVICORN_ACCESS_LOG:-0}"
UVICORN_ARGS=(--log-level "$UVICORN_LOG_LEVEL")
if [[ "$UVICORN_ACCESS_LOG" == "0" ]]; then
  UVICORN_ARGS+=(--no-access-log)
fi

echo "[demo] starting executor (8010)..."
"$PYTHON_BIN" -m uvicorn qos_system_lg.executor_api:app --host 127.0.0.1 --port 8010 "${UVICORN_ARGS[@]}" \
  >"$LOG_DIR/executor.log" 2>&1 &
EXECUTOR_PID=$!

echo "[demo] starting orchestrator (8009)..."
"$PYTHON_BIN" -m uvicorn qos_system_lg.orchestrator_api:app --host 127.0.0.1 --port 8009 "${UVICORN_ARGS[@]}" \
  >"$LOG_DIR/orchestrator.log" 2>&1 &
ORCH_PID=$!

echo "$EXECUTOR_PID $ORCH_PID" >"$ROOT_DIR/.demo_pids"

wait_http() {
  local url="$1"
  local name="$2"
  local attempts="${3:-40}"
  local sleep_s="${4:-0.25}"
  local i
  for ((i = 1; i <= attempts; i++)); do
    if curl -fsS "$url" >/dev/null 2>&1; then
      echo "[demo] $name ready"
      return 0
    fi
    sleep "$sleep_s"
  done
  echo "[demo] $name not ready: $url"
  return 1
}

echo "[demo] waiting services..."
wait_http "http://127.0.0.1:8010/.well-known/agent-card.json" "executor" || {
  echo "[demo] tail executor log:"
  tail -n 120 "$LOG_DIR/executor.log" || true
  exit 1
}
wait_http "http://127.0.0.1:8009/health" "orchestrator" || {
  echo "[demo] tail orchestrator log:"
  tail -n 120 "$LOG_DIR/orchestrator.log" || true
  echo "[demo] tail executor log:"
  tail -n 120 "$LOG_DIR/executor.log" || true
  exit 1
}

echo "[demo] triggering workflow..."
DEMO_SCENARIO="${DEMO_SCENARIO:-QOS_DEMO}"
DEMO_MODE="${DEMO_MODE:-all_violations}" # all_violations|single
DEMO_FLOW_ID="${DEMO_FLOW_ID:-FLOW-001}"
DEMO_LIMIT="${DEMO_LIMIT:-10}"
DEMO_OUTPUT="${DEMO_OUTPUT:-steps}" # steps|json

echo "[demo] mode=$DEMO_MODE scenario=$DEMO_SCENARIO output=$DEMO_OUTPUT"
if [[ "$DEMO_MODE" == "single" ]]; then
  echo "[demo] flow_id=$DEMO_FLOW_ID"
else
  echo "[demo] limit=$DEMO_LIMIT (flows with status=VIOLATED)"
fi

STEP_LOG="$LOG_DIR/demo_steps.log"
: >"$STEP_LOG"

if [[ "$DEMO_MODE" == "single" ]]; then
  if [[ "$DEMO_OUTPUT" == "json" ]]; then
    curl -sS "http://127.0.0.1:8009/run_demo?scenario=${DEMO_SCENARIO}&flow_id=${DEMO_FLOW_ID}" | "$PYTHON_BIN" -m json.tool
  else
    # -N: disable buffering so you can see output step by step
    # -N：关闭缓冲，这样可以“走一步看到一步”
    curl -sS -N "http://127.0.0.1:8009/run_demo_stream?scenario=${DEMO_SCENARIO}&flow_id=${DEMO_FLOW_ID}" | tee "$STEP_LOG"
  fi
else
  if [[ "$DEMO_OUTPUT" == "json" ]]; then
    curl -sS "http://127.0.0.1:8009/run_demo_all_violations?scenario=${DEMO_SCENARIO}&limit=${DEMO_LIMIT}" | "$PYTHON_BIN" -m json.tool
  else
    # -N: disable buffering so you can see output step by step
    # -N：关闭缓冲，这样可以“走一步看到一步”
    curl -sS -N "http://127.0.0.1:8009/run_demo_all_violations_stream?scenario=${DEMO_SCENARIO}&limit=${DEMO_LIMIT}" | tee "$STEP_LOG"
  fi
fi

echo "[demo] done"
echo "[demo] logs:"
echo "  - $LOG_DIR/demo_steps.log"
echo "  - $LOG_DIR/executor.log"
echo "  - $LOG_DIR/orchestrator.log"
echo "[demo] stop with: $ROOT_DIR/scripts/stop_demo.sh"
