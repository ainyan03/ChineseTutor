#!/bin/bash
# Qwen4-35B-A3B (unsloth UD-Q5_K_M) を llama.cpp b13002 (commit e339c7d31) で起動。127.0.0.1 のみ待受。
# smoke-test: curl -s http://127.0.0.1:8081/v1/models
cd "$(dirname "$0")/.."
BIN=runtime/llama-b13002/llama-b13002/llama-server
MODEL=${MODEL:-models/Qwen4-35B-A3B-GGUF/UD-Q5_K_M/Qwen4-35B-A3B-UD-Q5_K_M-00001-of-00002.gguf}
ALIAS=${ALIAS:-qwen4-35b-a3b-ud-q5_k_m}
exec "$BIN" -m "$MODEL" --alias "$ALIAS" \
  --host 127.0.0.1 --port 8081 \
  -c 32768 -np 1 -ngl 999 -fa on --jinja \
  --temp 0.7 --top-p 0.8 --top-k 20 --min-p 0.0 \
  "$@"
