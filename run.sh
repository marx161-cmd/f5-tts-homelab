#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"

source /home/comrade/rocm-7/rocm-7.2.env

export HIP_VISIBLE_DEVICES=0
export ROCR_VISIBLE_DEVICES=0
export TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL=1
export PYTORCH_HIP_ALLOC_CONF="expandable_segments:True,garbage_collection_threshold:0.9,max_split_size_mb:512"

exec "$DIR/venv/bin/python" "$DIR/server.py" "$@"
