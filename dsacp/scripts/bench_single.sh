#!/usr/bin/env bash
# Run against an already started server. Default: short C1 smoke, not performance.
set -euo pipefail
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
MODE=${1:-smoke}
case "$MODE" in
  smoke) defaults='1024'; output=1; samples=3; rounds=1; warmups=0 ;;
  prefill) defaults='1023 1024 1025 2048 3072 3073 4096 8192 16384'; output=1; samples=5; rounds=1; warmups=0 ;;
  decode) defaults='128 2048 8192'; output=${OUTPUT_LEN:-512}; samples=5; rounds=1; warmups=0 ;;
  perf-prefill) defaults='1024 2048 4096 8192 16384'; output=1; samples=30; rounds=3; warmups=5 ;;
  perf-decode) defaults='128 8192'; output=${OUTPUT_LEN:-512}; samples=12; rounds=3; warmups=5 ;;
  boundary) defaults='1 3 4 5 127 128 129 2047 2049'; output=1; samples=1; rounds=1; warmups=0 ;;
  *) echo "Usage: $0 [smoke|prefill|boundary|decode|perf-prefill|perf-decode]" >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || { echo "Only one mode argument is accepted" >&2; exit 2; }
PYTHON=${PYTHON:-python}
SERVER_RECORD=${SERVER_RECORD:-server.json}
CONCURRENCY=${CONCURRENCY:-1}
ROUNDS=${ROUNDS:-$rounds}
WARMUPS=${WARMUPS:-$warmups}
LONG_NUM_PROMPTS=${LONG_NUM_PROMPTS:-12}
NUM_PROMPTS=${NUM_PROMPTS:-}
REQUEST_TIMEOUT=${REQUEST_TIMEOUT:-300}
CELL_TIMEOUT=${CELL_TIMEOUT:-1800}
SEED=${SEED:-42}
read -r -a lengths <<< "${LENGTHS:-$defaults}"
export MODE SERVER_RECORD CONCURRENCY ROUNDS WARMUPS LONG_NUM_PROMPTS NUM_PROMPTS REQUEST_TIMEOUT CELL_TIMEOUT SEED
export OUTPUT_LEN=$output LENGTHS="${lengths[*]}" DEFAULT_SAMPLES=$samples
# Validates all parameters before creating results or issuing requests.
config=$("$PYTHON" "$SCRIPT_DIR/pcp_test_utils.py" config)
mapfile -t values <<< "$config"
server_mode=${values[0]}; MODEL=${values[1]}; PORT=${values[2]}
RESULT_DIR=${RESULT_DIR:-"bench_results/${server_mode}_${MODE}_$(date +%Y%m%d_%H%M%S)_$$"}
# Refuse to mix previous results with a new run.
mkdir "$RESULT_DIR" 2>/dev/null || {
  [[ ! -e $RESULT_DIR ]] || { echo "RESULT_DIR already exists: $RESULT_DIR" >&2; exit 2; }
  mkdir -p "$(dirname -- "$RESULT_DIR")"
  mkdir "$RESULT_DIR"
}
export RESULT_DIR
mkdir "$RESULT_DIR/warmup" "$RESULT_DIR/measured"
cp "$SERVER_RECORD" "$RESULT_DIR/server.json"
"$PYTHON" "$SCRIPT_DIR/pcp_test_utils.py" manifest > "$RESULT_DIR/manifest.json"
export NO_PROXY="127.0.0.1,localhost${NO_PROXY:+,$NO_PROXY}"
export no_proxy="$NO_PROXY"
# Always summarize measured attempts, including failed/missing JSON. Warmups stay separate.
finish() {
  local rc=$?
  trap - EXIT
  "$PYTHON" "$SCRIPT_DIR/pcp_test_utils.py" summary "$RESULT_DIR" || rc=1
  printf 'exit_status=%s\n' "$rc" > "$RESULT_DIR/run-status.txt"
  echo "Results: $RESULT_DIR/summary.csv"
  exit "$rc"
}
trap finish EXIT
curl --noproxy '*' --max-time 10 -fsS "http://127.0.0.1:$PORT/health" > "$RESULT_DIR/health.txt"
if [[ $MODE == boundary ]]; then
  "$PYTHON" "$SCRIPT_DIR/pcp_test_utils.py" boundary "$RESULT_DIR"
  exit 0
fi
VLLM_BIN=${VLLM_BIN:-vllm}
"$VLLM_BIN" bench serve --help=all > "$RESULT_DIR/bench-help.txt"
# Independent warmup invocations avoid reliance on --num-warmups behavior.
required=(--backend --base-url --endpoint --model --tokenizer --served-model-name --dataset-name
  --random-input-len --random-output-len --random-range-ratio --num-prompts --max-concurrency
  --request-rate --ignore-eos --seed --percentile-metrics --metric-percentiles
  --save-result --save-detailed --result-dir --result-filename)
for option in "${required[@]}"; do
  grep -qF -- "$option" "$RESULT_DIR/bench-help.txt" || {
    echo "Server environment CLI lacks $option; see bench-help.txt (do not silently omit validation flags)" >&2
    exit 2
  }
done
run_cell() {
  local phase=$1 round=$2 length=$3 count=$4
  local stem="r${round}_in${length}_out${output}_c${CONCURRENCY}"
  local dir="$RESULT_DIR/$phase"
  "$PYTHON" "$SCRIPT_DIR/pcp_test_utils.py" expect "$dir/$stem.expected.json" "$phase" "$round" "$length" "$output" "$count" "$CONCURRENCY"
  local cmd=("$VLLM_BIN" bench serve --backend vllm --base-url "http://127.0.0.1:$PORT"
    --endpoint /v1/completions --model glm-52 --served-model-name glm-52 --tokenizer "$MODEL"
    --dataset-name random --random-input-len "$length" --random-output-len "$output"
    --random-range-ratio 0 --num-prompts "$count" --max-concurrency "$CONCURRENCY"
    --request-rate inf --ignore-eos --seed "$SEED" --percentile-metrics ttft,tpot,itl,e2el
    --metric-percentiles 50,90,99 --save-result --save-detailed --result-dir "$dir"
    --result-filename "$stem.json")
  printf '%q ' "${cmd[@]}" > "$dir/$stem.command.txt"
  printf '\n' >> "$dir/$stem.command.txt"
  local rc=0
  timeout "${CELL_TIMEOUT}s" "${cmd[@]}" 2>&1 | tee "$dir/$stem.log" || rc=$?
  printf '%s\n' "$rc" > "$dir/$stem.exit-code"
  "$PYTHON" "$SCRIPT_DIR/pcp_test_utils.py" validate "$dir/$stem.expected.json" || return 1
}
for ((round=1; round<=ROUNDS; round++)); do
  for length in "${lengths[@]}"; do
    count=${NUM_PROMPTS:-$samples}
    if [[ $MODE == perf-prefill && -z $NUM_PROMPTS ]] && (( length >= 8192 )); then
      count=$LONG_NUM_PROMPTS
    fi
    if (( WARMUPS > 0 )); then run_cell warmup "$round" "$length" "$WARMUPS"; fi
    run_cell measured "$round" "$length" "$count"
  done
done
