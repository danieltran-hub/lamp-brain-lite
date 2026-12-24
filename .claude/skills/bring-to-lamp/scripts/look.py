#!/usr/bin/env python3
"""A video as pictures to read, and its sound for beats.py.

  look.py VIDEO OUTDIR [--from 0] [--to END] [--fps 8]

Writes OUTDIR/sheet-01.png, ... (16 frames each, left to right, top to bottom; the times are printed) and OUTDIR/track.wav (one channel, 24000 a second)."""
import argparse
import subprocess
import sys
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("video"), p.add_argument("out")
p.add_argument("--from", dest="start", type=float, default=0), p.add_argument("--to", type=float), p.add_argument("--fps", type=float, default=8)
a = p.parse_args()
out = Path(a.out)
out.mkdir(parents=True, exist_ok=True)
if list(out.glob("sheet-*.png")):
    sys.exit(f"{out} has sheets already: take a new folder")
probe = lambda what: subprocess.run(["ffprobe", "-v", "error", *what, "-of", "csv=p=0", a.video], capture_output=True, text=True, check=True).stdout.split()  # noqa: E731
end = min(a.to or 1e9, float(probe(["-show_entries", "format=duration"])[0]))
cut = ["ffmpeg", "-v", "error", "-n", "-ss", str(a.start), "-t", str(end - a.start), "-i", a.video]
kinds = probe(["-show_entries", "stream=codec_type"])
if "video" in kinds:
    subprocess.run([*cut, "-vf", f"fps={a.fps},scale=360:360:force_original_aspect_ratio=decrease,pad=360:360:(ow-iw)/2:(oh-ih)/2,tile=4x4:padding=4", str(out / "sheet-%02d.png")], check=True)
    for n, sheet in enumerate(sorted(out.glob("sheet-*.png"))):
        rows = [" ".join(f"{a.start + (16 * n + 4 * r + c) / a.fps:6.2f}" for c in range(4) if a.start + (16 * n + 4 * r + c) / a.fps < end) for r in range(4)]
        print(f"{sheet}  seconds, row by row:  " + "  |".join(rows))
if "audio" in kinds:
    subprocess.run([*cut, "-vn", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(out / "track.wav")], check=True)
    print(f"{out / 'track.wav'}  begins at {a.start} s of the video")
