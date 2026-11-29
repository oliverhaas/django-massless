#!/usr/bin/env bash
# Single-core benchmark of massless against uvicorn, granian and django-bolt.
# Each server runs pinned to SRV_CPU and bombardier to CLI_CPU. A cell is the median of
# REPS runs; "err" means a run got a non-2xx response, "n/a" means the server has no such
# endpoint. The Django servers serve benchmarks/bench/, django-bolt its own example app.
# The script swaps the Django in .venv between stock and the django-asyncio fork, and
# restores the locked stock Django with `uv sync` at the end.
#
#   benchmarks/run_all.sh                  # no middleware, then the 7-middleware stack
#   MODES=lean benchmarks/run_all.sh       # one mode only
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
MSL_REPO="$(cd "$HERE/.." && pwd)"
MSLPY="$MSL_REPO/.venv/bin/python"
FORK_SRC="${FORK_SRC:-$(cd "$MSL_REPO/../django-asyncio" && pwd)}"
BOLT_REPO="${BOLT_REPO:-$(cd "$MSL_REPO/../django-bolt" && pwd)}"
BOLTPY="$BOLT_REPO/.venv/bin/python"
BOMB="${BOMBARDIER:-$HOME/.local/bin/bombardier}"
C="${C:-50}"; DUR="${DUR:-5s}"; REPS="${REPS:-3}"; MODES="${MODES:-lean full}"
SRV_CPU="${SRV_CPU:-0}"; CLI_CPU="${CLI_CPU:-4-12}"; PORT="${PORT:-8500}"
LOG_DIR="${LOG_DIR:-$(mktemp -d)}"; mkdir -p "$LOG_DIR"

ENDPOINTS=(
  "root|/"
  "sync-root|/sync"
  "1k-json|/1k-json"
  "10k-json|/10k-json"
  "100k-json|/100k-json"
  "items?q|/items/12345?q=hello"
  "plaintext|/plaintext"
  "fast-root|/fast-root"
  "fast-1k-json|/fast-1k-json"
  "fast-10k-json|/fast-10k-json"
  "fast-plaintext|/fast-plaintext"
)
declare -A RESULTS
ORDER=()

# One bombardier run: the mean req/s, or "err" if any response was not 2xx.
rps() {
  taskset -c "$CLI_CPU" "$BOMB" -c "$C" -d "$1" -o json -p r "$2" 2>/dev/null | python3 -c '
import json, sys
r = json.load(sys.stdin)["result"]
bad = sum(r.get(k, 0) for k in ("req1xx", "req3xx", "req4xx", "req5xx", "others"))
print("err" if bad or not r.get("req2xx") else round(r["rps"]["mean"]))'
}

median() {
  case " $* " in *" err "*) echo err; return ;; esac
  printf '%s\n' "$@" | sort -n | awk '{v[NR] = $1} END {print v[int((NR + 1) / 2)]}'
}

wait_up() {
  for _ in $(seq 1 100); do
    [ "$(curl -s -o /dev/null -w '%{http_code}' "$1")" = "200" ] && return 0
    sleep 0.2
  done
  return 1
}

bench_server() {  # $1 mode, $2 column name, $3 working dir, rest = server command
  local mode="$1" name="$2" cwd="$3"; shift 3
  local log="$LOG_DIR/$mode-${name//[^a-z0-9]/_}.log" pid
  ( cd "$cwd" && exec "$@" ) >"$log" 2>&1 &
  pid=$!
  ORDER+=("$mode|$name")
  if ! wait_up "http://127.0.0.1:$PORT/"; then
    echo "  [$mode $name] did not start, see $log" >&2
    kill "$pid" 2>/dev/null; fuser -k "$PORT/tcp" 2>/dev/null; sleep 1
    return 1
  fi
  rps 2s "http://127.0.0.1:$PORT/" >/dev/null  # warm-up
  for ep in "${ENDPOINTS[@]}"; do
    local label="${ep%%|*}" url="http://127.0.0.1:$PORT${ep#*|}" runs=()
    if [[ $label == fast-* && $name != massless* ]]; then
      RESULTS["$mode|$name|$label"]="-"; continue
    fi
    if [ "$(curl -s -o /dev/null -w '%{http_code}' "$url")" != "200" ]; then
      RESULTS["$mode|$name|$label"]="n/a"; continue
    fi
    for _ in $(seq 1 "$REPS"); do runs+=("$(rps "$DUR" "$url")"); done
    RESULTS["$mode|$name|$label"]="$(median "${runs[@]}")"
  done
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; fuser -k "$PORT/tcp" 2>/dev/null; sleep 1
  echo "  [$mode $name] done" >&2
}

django_env() {  # $1 mode, rest = extra VAR=value
  local mode="$1"; shift
  echo "PYTHONPATH=$HERE" "DJANGO_SETTINGS_MODULE=bench.settings" \
    "BENCH_FULL_MIDDLEWARE=$([ "$mode" = full ] && echo 1 || echo 0)" "$@"
}

serve_massless() {  # $1 mode, $2 column name, rest = extra VAR=value
  local mode="$1" name="$2"; shift 2
  # shellcheck disable=SC2046
  bench_server "$mode" "$name" "$HERE" taskset -c "$SRV_CPU" env $(django_env "$mode" "$@") \
    "$MSLPY" -m massless --settings bench.settings --port "$PORT" --processes 1
}

set_django() {  # stock | fork
  if [ "$1" = fork ]; then
    uv pip install --python "$MSLPY" "$FORK_SRC" granian >/dev/null 2>&1 || { echo "fork install failed"; exit 1; }
  else
    # The fork has the same dist name, so a plain sync can keep its files; reinstall Django.
    (cd "$MSL_REPO" && uv sync --extra django --frozen -q --reinstall-package django) || { echo "uv sync failed"; exit 1; }
  fi
}

pyver() { "$MSLPY" -c "import $1; print($1.${2:-__version__})" 2>/dev/null; }

echo "## Setup"
echo
echo "- date: $(date -I), CPU: $(lscpu | sed -n 's/^Model name: *//p'), governor: $(cat /sys/devices/system/cpu/cpu"$SRV_CPU"/cpufreq/scaling_governor 2>/dev/null)"
echo "- server cpu$SRV_CPU, bombardier cpu$CLI_CPU, C=$C, $DUR per run, median of $REPS, load avg at start: $(cut -d' ' -f1-3 /proc/loadavg)"
echo "- massless $(git -C "$MSL_REPO" rev-parse --short HEAD), Python $("$MSLPY" -c 'import platform; print(platform.python_version())')"
echo "- django-asyncio fork $(git -C "$FORK_SRC" rev-parse --short HEAD), django-bolt $(git -C "$BOLT_REPO" rev-parse --short HEAD) (Python $("$BOLTPY" -c 'import platform; print(platform.python_version())'))"
echo "- logs: $LOG_DIR"

echo "== stock Django" >&2
set_django stock
STOCK_DJANGO="$(pyver django get_version\(\))"; UVICORN="$(pyver uvicorn)"
for mode in $MODES; do
  serve_massless "$mode" "massless[django]"
  serve_massless "$mode" "massless[django]+pool" MASSLESS_POOL_LIFECYCLE=1
  [ "$mode" = full ] && serve_massless "$mode" "massless[django] fast-mw off" MASSLESS_FAST_MIDDLEWARE=0
  # shellcheck disable=SC2046
  bench_server "$mode" "uvicorn+django" "$HERE" taskset -c "$SRV_CPU" env $(django_env "$mode") \
    "$MSLPY" -m uvicorn bench.asgi:application --port "$PORT" --workers 1 --loop uvloop --no-access-log
done

echo "== django-asyncio fork" >&2
set_django fork
FORK_DJANGO="$(pyver django get_version\(\))"; GRANIAN="$(pyver granian)"
for mode in $MODES; do
  serve_massless "$mode" "massless[fork]"
  serve_massless "$mode" "massless[fork]+pool" MASSLESS_POOL_LIFECYCLE=1
  # shellcheck disable=SC2046
  bench_server "$mode" "granian-rsgi+fork" "$HERE" taskset -c "$SRV_CPU" env $(django_env "$mode") \
    "$MSLPY" -m granian --interface rsgi bench.rsgi:application --host 127.0.0.1 --port "$PORT" \
    --workers 1 --loop uvloop
done
set_django stock

echo "== django-bolt (runs no Django middleware, so lean only)" >&2
bench_server lean "django-bolt" "$BOLT_REPO/python/example" taskset -c "$SRV_CPU" env DJANGO_BOLT_WORKERS=1 \
  "$BOLTPY" manage.py runbolt --host 127.0.0.1 --port "$PORT" --processes 1

echo "- stock Django $STOCK_DJANGO, fork Django $FORK_DJANGO, uvicorn $UVICORN, granian $GRANIAN"
echo "- load avg at end: $(cut -d' ' -f1-3 /proc/loadavg)"
for mode in $MODES; do
  cols=()
  for o in "${ORDER[@]}"; do [ "${o%%|*}" = "$mode" ] && cols+=("${o#*|}"); done
  echo; echo "## $mode ($([ "$mode" = full ] && echo "7 middleware" || echo "no middleware"), req/s)"; echo
  printf "| endpoint"; printf " | %s" "${cols[@]}"; printf " |\n|---"; printf -- "|--:%.0s" "${cols[@]}"; printf "|\n"
  for ep in "${ENDPOINTS[@]}"; do
    label="${ep%%|*}"; printf "| %s" "$label"
    for c in "${cols[@]}"; do printf " | %s" "${RESULTS[$mode|$c|$label]:-n/a}"; done
    printf " |\n"
  done
done
