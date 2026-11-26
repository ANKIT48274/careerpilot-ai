#!/usr/bin/env bash
# Build the narrated explainer video (slides + real terminal clips) for social.
#
#   ./scripts/make-explainer.sh [output.mp4]
#
# Needs: python3 + Pillow, ffmpeg, DejaVu fonts. Input clips come from
# docs/demo/linkedin-demo.mp4, so record that first if it is missing.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/docs/demo/careerpilot-explainer.mp4}"
DEMO="$ROOT/docs/demo/linkedin-demo.mp4"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

command -v ffmpeg >/dev/null || { echo "ffmpeg is required" >&2; exit 1; }
[ -f "$DEMO" ] || { echo "missing $DEMO (run scripts/record-demo.sh first)" >&2; exit 1; }

python3 "$ROOT/scripts/explainer_slides.py" "$WORK/slides" >/dev/null

FPS=30
W=1920
H=1080
FADE=0.3

# name, source, start, duration
SEGMENTS=(
  "s1.png      image 0    5.0"
  "s2.png      image 0    7.0"
  "doctor     clip  7.0  8.2"
  "s3.png      image 0    7.0"
  "policy     clip  21.2 3.2"
  "s4.png      image 0    6.0"
  "digest     clip  27.5 3.0"
  "s5.png      image 0    7.0"
  "s6.png      image 0    5.0"
)

inputs=()
filter_string=""
idx=0
for seg in "${SEGMENTS[@]}"; do
  read -r name kind start dur <<<"$seg"
  if [ "$kind" = "image" ]; then
    inputs+=(-loop 1 -t "$dur" -i "$WORK/slides/$name")
  else
    inputs+=(-ss "$start" -t "$dur" -i "$DEMO")
  fi
  out_start=$(python3 -c "print(max(0.0, $dur - $FADE))")
  filter_string+="[${idx}:v]scale=${W}:${H}:force_original_aspect_ratio=decrease,pad=${W}:${H}:(ow-iw)/2:(oh-ih)/2:color=#0B0F14,fps=${FPS},setsar=1,fade=t=in:st=0:d=${FADE},fade=t=out:st=${out_start}:d=${FADE}[v${idx}];"
  idx=$((idx + 1))
done

concat=""
for ((i = 0; i < idx; i++)); do concat+="[v${i}]"; done
filter_string+="${concat}concat=n=${idx}:v=1:a=0[out]"

mkdir -p "$(dirname "$OUT")"
ffmpeg -nostdin -loglevel error -y "${inputs[@]}" \
  -filter_complex "$filter_string" \
  -map "[out]" -c:v libx264 -preset medium -crf 23 -pix_fmt yuv420p \
  -movflags +faststart "$OUT"
echo "wrote $OUT"
