#!/usr/bin/env bash
set -euo pipefail
runtime_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
binary_dir="$runtime_dir/llama/llama-b13880"
cuda_dir="$runtime_dir/llama/cudart-llama-b13880-bin-ubuntu-cuda-13.5-x64"
export LD_LIBRARY_PATH="$cuda_dir:$binary_dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$binary_dir/llama-server" \
  --model "$runtime_dir/models/Qwen3-1.7B-Q8_0.gguf" \
  --alias qwen3-1.7b --host 127.0.0.1 --port 8090 \
  --ctx-size 4096 --parallel 1 --threads 4 --threads-batch 4 \
  --n-gpu-layers 99 --batch-size 512 --ubatch-size 128 \
  --chat-template-kwargs '{"enable_thinking":false}' --reasoning off "$@"
