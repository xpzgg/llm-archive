#!/usr/bin/env bash
# Single Atlas A3, 16 dies. Modes change the actual server configuration.
set -euo pipefail
MODE=${1:-xlite}
case "$MODE" in
  xlite) ADDITIONAL_CONFIG='{"xlite_graph_config":{"enabled":true,"full_mode":true}}' ;;
  native-eager|native-production) ADDITIONAL_CONFIG='{"xlite_graph_config":{"enabled":false}}' ;;
  *) echo "Usage: $0 [xlite|native-eager|native-production]" >&2; exit 2 ;;
esac
[[ $# -le 1 ]] || { echo "Only one mode argument is accepted" >&2; exit 2; }
MODEL=${MODEL:-/mnt/hulk_sfs/models/GLM-5.2-w8a8}
PORT=${PORT:-8077}
TP=${TP:-8}
PCP=${PCP:-2}
MAX_MODEL_LEN=${MAX_MODEL_LEN:-20000}
MAX_NUM_BATCHED_TOKENS=${MAX_NUM_BATCHED_TOKENS:-1024}
MAX_NUM_SEQS=${MAX_NUM_SEQS:-1}
SERVER_RECORD=${SERVER_RECORD:-server.json}
for name in PORT TP PCP MAX_MODEL_LEN MAX_NUM_BATCHED_TOKENS MAX_NUM_SEQS; do
  [[ ${!name} =~ ^[1-9][0-9]*$ ]] || { echo "$name must be a positive integer" >&2; exit 2; }
done
(( TP * PCP == 16 )) || { echo "This single-node script requires TP * PCP = 16 (DP1/DCP1)" >&2; exit 2; }
export VLLM_USE_V1=1 TASK_QUEUE_ENABLE=1
export HCCL_BUFFSIZE=${HCCL_BUFFSIZE:-256}
export HCCL_OP_EXPANSION_MODE=${HCCL_OP_EXPANSION_MODE:-AIV}
export PYTORCH_NPU_ALLOC_CONF=${PYTORCH_NPU_ALLOC_CONF:-expandable_segments:True}
export OMP_PROC_BIND=false
cmd=("${PYTHON:-python}" -m vllm.entrypoints.openai.api_server
  --model "$MODEL" --host 0.0.0.0 --port "$PORT" --served-model-name glm-52
  --tensor-parallel-size "$TP" --prefill-context-parallel-size "$PCP" --decode-context-parallel-size 1
  --enable-expert-parallel --quantization ascend --gpu-memory-utilization 0.93
  --max-model-len "$MAX_MODEL_LEN" --max-num-batched-tokens "$MAX_NUM_BATCHED_TOKENS"
  --max-num-seqs "$MAX_NUM_SEQS" --block-size 128 --trust-remote-code
  --async-scheduling --no-enable-prefix-caching
  --compilation-config '{"cudagraph_capture_sizes":[16],"cudagraph_mode":"FULL_DECODE_ONLY"}'
  --additional-config "$ADDITIONAL_CONFIG")
# Match effective eager execution for the pure-backend comparison.
if [[ $MODE != native-production ]]; then cmd+=(--enforce-eager); fi
if [[ -n ${PROFILE_DIR:-} ]]; then
  profile=$("${PYTHON:-python}" -c 'import json,sys; print(json.dumps(dict(profiler="torch", torch_profiler_dir=sys.argv[1], torch_profiler_with_stack=False)))' "$PROFILE_DIR")
  cmd+=(--profiler-config "$profile")
fi
export MODE MODEL PORT TP PCP MAX_MODEL_LEN MAX_NUM_BATCHED_TOKENS MAX_NUM_SEQS SERVER_RECORD
"${PYTHON:-python}" - "$SERVER_RECORD" "${cmd[@]}" <<'PY'
import datetime, json, os, sys
from pathlib import Path
keys = ('MODE', 'MODEL', 'PORT', 'TP', 'PCP', 'MAX_MODEL_LEN', 'MAX_NUM_BATCHED_TOKENS', 'MAX_NUM_SEQS',
        'VLLM_USE_V1', 'TASK_QUEUE_ENABLE', 'HCCL_BUFFSIZE', 'HCCL_OP_EXPANSION_MODE',
        'PYTORCH_NPU_ALLOC_CONF', 'OMP_PROC_BIND')
record = dict(created=datetime.datetime.now(datetime.timezone.utc).isoformat(),
              requested={k: os.environ[k] for k in keys}, command=sys.argv[2:],
              note='Requested launch configuration; verify running process, effective config and trace separately.')
path = Path(sys.argv[1])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(record, indent=2) + '\n')
PY
printf 'Mode=%s; launch record=%s\n' "$MODE" "$SERVER_RECORD"
printf '%q ' "${cmd[@]}"
printf '\n'
exec "${cmd[@]}"
