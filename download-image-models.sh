#!/usr/bin/env bash
set -u
DEST="${DEST:-$HOME/model local ai/ComfyUI/models/checkpoints}"
BASE="https://huggingface.co"
declare -A MODELS=(
  ["RealVisXL_V5.0_fp16.safetensors"]="SG161222/RealVisXL_V5.0/resolve/main/RealVisXL_V5.0_fp16.safetensors"
  ["lustifySDXLNSFWSFW_v10.safetensors"]="modelzpalace/lustifySDXLNSFWSFW_v10/resolve/main/lustifySDXLNSFWSFW_v10.safetensors"
  ["waiIllustriousSDXL_v170.safetensors"]="LyliaEngine/waiIllustriousSDXL_v170/resolve/main/waiIllustriousSDXL_v170.safetensors"
)
for f in "${!MODELS[@]}"; do
  out="$DEST/$f"
  echo "=== $(date -Is) start $f"
  if [ -s "$out" ]; then
    echo "exists: $(stat -c%s "$out") bytes"
  else
    curl -L --fail --retry 5 --retry-delay 5 -C - -o "$out" "$BASE/${MODELS[$f]}" \
      && echo "=== $(date -Is) done $f $(stat -c%s "$out")" \
      || echo "=== $(date -Is) FAILED $f"
  fi
done
echo "=== ALL DONE $(date -Is)"
