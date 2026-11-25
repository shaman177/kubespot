#!/usr/bin/env bash
# One file to bring the whole KubeSopt project live.
#
#   ./run.sh              # start whatever is not running yet
#   ./run.sh --terminal   # also follow the live monitoring terminal
#   ./run.sh --setup      # force rebuild/redeploy of the cluster first
#   ./run.sh --stop       # stop everything this script started
set -uo pipefail

cd "$(dirname "$0")"

# MSYS/Git Bash on Windows: kill() cannot signal native Windows PIDs, so stop
# is delegated to run.ps1 (which matches processes by port + command line).
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) ON_WINDOWS=1 ;;
  *) ON_WINDOWS=0 ;;
esac

if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x venv/Scripts/python.exe ]]; then PYTHON="venv/Scripts/python.exe"
  elif [[ -x venv/bin/python ]]; then PYTHON="venv/bin/python"
  else PYTHON="python3"; fi
fi
RUN_DIR=".run"
CLUSTER="${KUBESOPT_CLUSTER:-kubesopt-cluster}"
PROM_SERVICE="prometheus-kube-prometheus-prometheus"
LAB_PORT="${KUBESOPT_LAB_PORT:-8100}"
DASH_PORT=8501
ML_PORT=8000
PROM_PORT=9090
DO_SETUP=0
DO_TERMINAL=0
DO_STOP=0

for arg in "$@"; do
  case "$arg" in
    --setup) DO_SETUP=1 ;;
    --terminal) DO_TERMINAL=1 ;;
    --stop) DO_STOP=1 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "unknown flag: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "$RUN_DIR"

listening() {
  if (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; then
    exec 3>&- 3<&- 2>/dev/null
    return 0
  fi
  return 1
}

start_bg() { # name, then command...
  local name="$1"; shift
  nohup "$@" >"$RUN_DIR/$name.log" 2>"$RUN_DIR/$name.err.log" &
  echo $! >"$RUN_DIR/$name.pid"
}

save_pid() { echo "$1" >"$RUN_DIR/$2.pid"; }

stop_all() {
  if (( ON_WINDOWS )); then
    powershell -NoProfile -ExecutionPolicy Bypass -File ./run.ps1 -Stop
    return
  fi
  local stopped=0
  for pidfile in "$RUN_DIR"/*.pid; do
    [[ -e "$pidfile" ]] || continue
    local pid
    pid="$(cat "$pidfile" 2>/dev/null || true)"
    if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
      if kill "$pid" 2>/dev/null; then stopped=$((stopped + 1)); rm -f "$pidfile"; fi
    else
      rm -f "$pidfile"
    fi
  done
  # Fallback: anything still listening on our ports.
  if command -v lsof >/dev/null 2>&1; then
    for port in $LAB_PORT $DASH_PORT $ML_PORT $PROM_PORT; do
      local pids
      pids="$(lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
      for pid in $pids; do kill "$pid" 2>/dev/null && stopped=$((stopped + 1)); done
    done
  fi
  echo "stopped $stopped process(es); logs kept in $RUN_DIR/"
}

wait_http() { # url, timeout seconds
  local url="$1" deadline=$(( $(date +%s) + ${2:-45} ))
  while (( $(date +%s) < deadline )); do
    if curl -fsS -m 3 -o /dev/null "$url" 2>/dev/null; then return 0; fi
    sleep 1
  done
  return 1
}

if (( DO_STOP )); then stop_all; exit 0; fi

echo "KubeSopt run"

# ------------------------------------------------------- venv + model
if [[ ! -x "venv/Scripts/python.exe" && ! -x venv/bin/python ]]; then
  echo "creating venv and installing requirements..."
  python3 -m venv venv
  "$PYTHON" -m pip install -r requirements.txt
fi
if [[ ! -f kubesopt_model.joblib ]]; then
  echo "training the model..."
  "$PYTHON" train-model.py >/dev/null
fi

# --------------------------------------------------------------- docker
docker_up=0
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  docker_up=1
fi
if (( ! docker_up )) && command -v docker >/dev/null 2>&1; then
  echo "Docker daemon is not running; start Docker Desktop and re-run."
fi

# -------------------------------------------------------------- cluster
cluster_ok=0
if (( docker_up )) && command -v kind >/dev/null 2>&1 && command -v kubectl >/dev/null 2>&1; then
  if kind get clusters 2>/dev/null | grep -qx "$CLUSTER"; then
    kubectl config use-context "kind-$CLUSTER" >/dev/null 2>&1
    cluster_ok=1
  fi
fi
if (( DO_SETUP || ( ! cluster_ok && docker_up ) )); then
  echo "running setup.sh (build, load, deploy)..."
  ./setup.sh
  cluster_ok=1
fi
if (( ! cluster_ok )); then
  echo "cluster services skipped (Docker/kind not ready). Local services still start."
fi

# ------------------------------------------------- port-forwards + local
if (( cluster_ok )); then
  if ! listening "$PROM_PORT"; then
    ns="$(kubectl get svc -A --no-headers -o custom-columns='NS:.metadata.namespace,NAME:.metadata.name' 2>/dev/null \
      | awk -v name="$PROM_SERVICE" '$2 == name { print $1; exit }')"
    if [[ -n "${ns:-}" ]]; then
      kubectl -n "$ns" port-forward "svc/$PROM_SERVICE" "$PROM_PORT:$PROM_PORT" >/dev/null 2>&1 &
      save_pid $! port-forward-prometheus
    fi
  fi
  if ! listening "$ML_PORT"; then
    kubectl -n kubesopt port-forward svc/kubesopt-ml "$ML_PORT:$ML_PORT" >/dev/null 2>&1 &
    save_pid $! port-forward-ml
  fi
fi

if ! listening "$LAB_PORT"; then
  echo "starting Node Lab (:$LAB_PORT)..."
  start_bg node_service "$PYTHON" -m uvicorn node_service:app --host 127.0.0.1 --port "$LAB_PORT"
fi
if ! listening "$DASH_PORT"; then
  echo "starting dashboard (:$DASH_PORT)..."
  start_bg dashboard "$PYTHON" -m streamlit run dashboard.py --server.port "$DASH_PORT" \
    --server.headless true --browser.gatherUsageStats false
fi

# ----------------------------------------------------------- health wait
status() { if wait_http "$1" 45; then echo UP; else echo TIMEOUT; fi; }
printf '%-12s %-40s %s\n' "Service" "Url" "Status"
printf '%-12s %-40s %s\n' "Node Lab" "http://localhost:$LAB_PORT/health" "$(status "http://localhost:$LAB_PORT/health")"
printf '%-12s %-40s %s\n' "Dashboard" "http://localhost:$DASH_PORT/" "$(status "http://localhost:$DASH_PORT/")"
if (( cluster_ok )); then
  printf '%-12s %-40s %s\n' "ML service" "http://localhost:$ML_PORT/health" "$(status "http://localhost:$ML_PORT/health")"
  printf '%-12s %-40s %s\n' "Prometheus" "http://localhost:$PROM_PORT/-/healthy" "$(status "http://localhost:$PROM_PORT/-/healthy")"
fi

echo
echo "dashboard:  http://localhost:$DASH_PORT"
echo "node lab:   http://localhost:$LAB_PORT/state"
echo "terminal:   $PYTHON scripts/terminal.py"
echo "stop all:   ./run.sh --stop"

if (( DO_TERMINAL )); then
  "$PYTHON" scripts/terminal.py
fi
