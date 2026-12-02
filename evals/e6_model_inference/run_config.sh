#!/bin/sh
# Usage: run_config.sh WORK NAME MODEL THINK [NUM_CTX]
# Unloads every model, polls VRAM (read-only sysfs, discrete GPU = largest vram_total) during the replay, records
# `ollama ps` while the model is still loaded, then unloads it again.
WORK=$1; NAME=$2; MODEL=$3; THINK=$4; CTX=${5:-8192}
HERE=$(dirname "$0")
for m in $(ollama ps | tail -n +2 | awk '{print $1}'); do ollama stop "$m"; done
while [ -n "$(ollama ps | tail -n +2)" ]; do sleep 1; done; sleep 3
GPU=$(for f in /sys/class/drm/card*/device/mem_info_vram_total; do echo "$(cat $f) $(dirname $f)"; done | sort -n | tail -1 | cut -d' ' -f2)
echo "idle_vram_bytes $(cat $GPU/mem_info_vram_used)" > "$WORK/vram_$NAME.txt"
( while true; do echo "$(cat $GPU/mem_info_vram_used)"; sleep 0.3; done > "$WORK/vram_samples_$NAME.txt" ) &
POLL=$!
python "$HERE/replay.py" "$WORK" "$NAME" "$MODEL" "$THINK" "$CTX"
ollama ps > "$WORK/ps_$NAME.txt"
kill $POLL
echo "peak_vram_bytes $(sort -n "$WORK/vram_samples_$NAME.txt" | tail -1)" >> "$WORK/vram_$NAME.txt"
ollama stop "$MODEL"
