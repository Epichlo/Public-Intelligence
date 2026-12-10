#!/usr/bin/env python3
"""Assemble the recorded scenes into demo.mp4 (1080p, H.264), demo.gif and a poster.

    make_video.py <video-dir> <out-dir>

Each scene is a directory of frames from `record.mjs`. Stepped scenes (terminal,
cards) carry a frame rate; the browser scene carries the paint time of every frame,
and each frame is held until the next one was painted, so its pacing is real.
Nothing is re-timed here beyond that.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ORDER = ["c_title", "c_problem", "s_nat", "s_sdk", "f_browser4", "s_restart", "c_end"]
FADE = 0.35
X264 = ["-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-r", "30"]


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(out.stdout.strip())


def segment(scene: Path, out: Path) -> Path:
    timing = json.loads((scene / "timing.json").read_text())
    target = out / f"{scene.name}.mp4"
    if "fps" in timing:
        seconds = timing["count"] / timing["fps"]
        fades = (
            []
            if scene.name.startswith("c_")
            else ["-vf", f"fade=t=in:st=0:d={FADE},fade=t=out:st={seconds - FADE:.3f}:d={FADE}"]
        )
        ffmpeg(
            "-framerate",
            str(timing["fps"]),
            "-i",
            str(scene / "f%05d.jpg"),
            *fades,
            *X264,
            str(target),
        )
        return target
    frames = timing["frames"]
    lines = []
    for index, frame in enumerate(frames):
        following = frames[index + 1]["t"] if index + 1 < len(frames) else timing["end_t"]
        lines += [
            f"file '{scene / frame['name']}'",
            f"duration {max(following - frame['t'], 0.001):.4f}",
        ]
    lines.append(f"file '{scene / frames[-1]['name']}'")
    listing = out / f"{scene.name}.txt"
    listing.write_text("\n".join(lines) + "\n")
    seconds = timing["end_t"] - frames[0]["t"]
    ffmpeg(
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(listing),
        "-vf",
        f"fps=30,fade=t=in:st=0:d={FADE},fade=t=out:st={seconds - FADE:.3f}:d={FADE}",
        *X264,
        str(target),
    )
    return target


def main() -> int:
    video_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    parts = [segment(video_dir / name, out) for name in ORDER]
    listing = out / "parts.txt"
    listing.write_text("".join(f"file '{p}'\n" for p in parts))
    demo = out / "demo.mp4"
    ffmpeg(
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(listing),
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(demo),
    )
    print(f"{demo}: {duration(demo):.1f}s, {demo.stat().st_size / 1e6:.1f} MB")
    for part in parts:
        print(f"  {part.name}: {duration(part):.1f}s")

    # The GIF: the NAT scene, the part that is this project's own, at README width.
    nat = out / "s_nat.mp4"
    palette = out / "palette.png"
    scale = "fps=12,scale=1200:-1:flags=lanczos"
    ffmpeg("-i", str(nat), "-vf", f"{scale},palettegen=max_colors=96:stats_mode=diff", str(palette))
    gif = out / "demo.gif"
    ffmpeg(
        "-i",
        str(nat),
        "-i",
        str(palette),
        "-lavfi",
        f"{scale}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle",
        str(gif),
    )
    print(f"{gif}: {gif.stat().st_size / 1e6:.1f} MB")

    poster = out / "poster.png"
    ffmpeg("-sseof", "-1.5", "-i", str(nat), "-frames:v", "1", str(poster))
    print(poster)
    return 0


if __name__ == "__main__":
    sys.exit(main())
