#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
runtime_dir="${EVAN_RUNTIME_DIR:-$project_dir/../evan-local-runtime}"
binary_dir="$runtime_dir/llama/llama-b13880"
cuda_dir="$runtime_dir/llama/cudart-llama-b13880-bin-ubuntu-cuda-13.5-x64"
export LD_LIBRARY_PATH="$cuda_dir:$binary_dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
grammar_args=()
if [[ "${EVAN_TEXT_GRAMMAR:-1}" == "1" ]]; then
  grammar_args=(--grammar-file "$project_dir/configs/grammars/evan.gbnf")
fi
exec "$binary_dir/llama-server" \
  --model "$runtime_dir/models/Qwen3-4B-Q4_K_M.gguf" \
  --alias qwen3-4b --host 127.0.0.1 --port 8091 \
  --ctx-size 4096 --parallel 1 --threads 4 --threads-batch 4 \
  --n-gpu-layers 99 --batch-size 512 --ubatch-size 128 \
  --chat-template-kwargs '{"enable_thinking":false}' --reasoning off "${grammar_args[@]}" "$@"
