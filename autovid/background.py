"""
Background clip for a video.

Picks a random gameplay clip from config.BACKGROUND_DIR (e.g. Minecraft parkour
clips), cuts a segment of the needed length, crops it to vertical 9:16, and
strips its audio. If the folder is empty/missing we fall back to a procedural
ffmpeg gradient so the pipeline still runs.
"""

import glob
import json
import logging
import os
import random
import shutil
import subprocess

import config
import ffmpeg_util

log = logging.getLogger(__name__)

_VIDEO_EXTS = ("*.mp4", "*.mov", "*.webm", "*.mkv", "*.m4v")


def _pick_clip(seed: int):
    if not config.BACKGROUND_DIR or not os.path.isdir(config.BACKGROUND_DIR):
        return None
    clips = []
    for ext in _VIDEO_EXTS:
        clips.extend(glob.glob(os.path.join(config.BACKGROUND_DIR, ext)))
    if not clips:
        return None
    return random.Random(seed).choice(sorted(clips))


def _check_ffmpeg():
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "Could not find the 'ffmpeg' command on PATH. Install it as a "
            "system package (e.g. `apt install ffmpeg`, `brew install "
            "ffmpeg`, or download from ffmpeg.org) -- `pip install` alone "
            "will not install it."
        )


def _probe_duration(path: str):
    """Source clip length in seconds, or None if ffprobe is unavailable."""
    if shutil.which("ffprobe") is None:
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", path],
            capture_output=True, check=True,
        ).stdout
        return float(json.loads(out)["format"]["duration"])
    except Exception:
        return None


def _cover_filter():
    w, h = config.VIDEO_WIDTH, config.VIDEO_HEIGHT
    # Scale to cover the 9:16 frame, then center-crop the overflow.
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},setsar=1,fps={config.FPS}"
    )


def _from_gameplay(duration_seconds, out_path, seed, src):
    src_dur = _probe_duration(src)

    pre = []
    if src_dur is not None and src_dur > duration_seconds:
        # Start at a random point so each video looks different.
        rng = random.Random(seed)
        start = rng.uniform(0, src_dur - duration_seconds)
        pre = ["-ss", f"{start:.3f}"]
    else:
        # Clip is shorter than we need (or unprobeable): loop it from the start.
        # ponytail: loop-from-0 means short clips repeat the same opening;
        # use a longer source clip if that bothers you.
        pre = ["-stream_loop", "-1"]

    def _build(encoder):
        return [
            "ffmpeg", "-y", *pre,
            "-i", src,
            "-t", f"{duration_seconds:.3f}",
            "-an",
            "-vf", _cover_filter(),
            *config.vcodec_args(encoder),
            out_path,
        ]
    log.info("Cutting %.1fs of gameplay from %s -> %s", duration_seconds, src, out_path)
    ffmpeg_util.run_encode(_build, f"cutting gameplay background '{out_path}'")


def _procedural(duration_seconds, out_path, seed):
    w, h, fps = config.VIDEO_WIDTH, config.VIDEO_HEIGHT, config.FPS
    filter_expr = (
        f"nullsrc=size={w}x{h}:duration={duration_seconds}:rate={fps},"
        f"geq="
        f"r='128+80*sin(2*PI*(X/{w}+T/6+{seed}))':"
        f"g='128+80*sin(2*PI*(Y/{h}+T/8+{seed*1.3}))':"
        f"b='128+80*sin(2*PI*((X+Y)/({w}+{h})+T/5+{seed*0.7}))'"
    )
    def _build(encoder):
        return [
            "ffmpeg", "-y", "-f", "lavfi", "-i", filter_expr,
            "-t", str(duration_seconds), *config.vcodec_args(encoder), out_path,
        ]
    log.info("No gameplay clip found; generating %.1fs procedural background -> %s",
             duration_seconds, out_path)
    ffmpeg_util.run_encode(_build, f"generating procedural background '{out_path}'")


def generate_background(duration_seconds: float, out_path: str, seed: int = 0):
    _check_ffmpeg()
    # Guard against a zero/near-zero duration (empty script -> empty wav).
    duration_seconds = max(duration_seconds, 0.5)

    clip = _pick_clip(seed)
    if clip:
        log.info("Background clip: %s", clip)
        _from_gameplay(duration_seconds, out_path, seed, clip)
    else:
        _procedural(duration_seconds, out_path, seed)
    return out_path


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()
    generate_background(10, "work/test_bg.mp4", seed=1)
    print("Wrote work/test_bg.mp4")
