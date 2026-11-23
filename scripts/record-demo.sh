#!/usr/bin/env bash
# Record docs/demo/careerpilot-demo.mp4 from a real terminal session.
#
# Needs: xterm, xvfb-run, ffmpeg, a monospace font. Runs fully offline in an
# X virtual framebuffer, so it never captures the real desktop.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/docs/demo/careerpilot-demo.mp4}"
mkdir -p "$(dirname "$OUT")"

command -v xterm >/dev/null || { echo "xterm is required" >&2; exit 1; }
command -v ffmpeg >/dev/null || { echo "ffmpeg is required" >&2; exit 1; }
command -v xvfb-run >/dev/null || { echo "xvfb-run is required" >&2; exit 1; }

FONT="${DEMO_FONT:-DejaVu Sans Mono}"
SIZE="${DEMO_SIZE:-13}"
GEOMETRY="${DEMO_GEOMETRY:-120x34}"
VIDEO="${DEMO_VIDEO:-1280x720}"
FRAMERATE="${DEMO_FPS:-12}"

inner="$(mktemp)"
trap 'rm -f "$inner"' EXIT
cat > "$inner" <<'INNER'
set -euo pipefail
root="$1"; out="$2"; font="$3"; size="$4"; geometry="$5"; video="$6"; fps="$7"; display="$DISPLAY"
tmp="$(mktemp -d)"

xterm -fa "$font" -fs "$size" -bg "#0d1117" -fg "#e6edf3" \
      -geometry "${geometry}+0+0" -title "CareerPilot AI demo" \
      -e bash "$root/scripts/demo.sh" &
term=$!
sleep 2
w="${video%x*}"; h="${video#*x}"
command -v xdotool >/dev/null && xdotool mousemove $((w - 8)) $((h - 8)) 2>/dev/null || true

ffmpeg -nostdin -loglevel error -y \
  -f x11grab -video_size "$video" -framerate "$fps" -i "$display" \
  -c:v libx264 -preset medium -crf 28 -pix_fmt yuv420p \
  -movflags +faststart "$tmp/raw.mp4" &
rec=$!

wait "$term" || true
sleep 1
kill -INT "$rec" 2>/dev/null || true
wait "$rec" 2>/dev/null || true

# Drop the trailing black frames left after xterm closes.
duration=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$tmp/raw.mp4")
keep=$(python3 -c "print(max(0.5, float('$duration') - 1.2))")
ffmpeg -nostdin -loglevel error -y -i "$tmp/raw.mp4" -t "$keep" \
  -c:v libx264 -preset medium -crf 28 -pix_fmt yuv420p -movflags +faststart "$out"
echo "wrote $out (${keep}s)"
INNER

xvfb-run -n 99 -s "-screen 0 ${VIDEO}x24" bash "$inner" "$ROOT" "$OUT" "$FONT" "$SIZE" "$GEOMETRY" "$VIDEO" "$FRAMERATE"
