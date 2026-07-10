"""
Generates a free, license-safe looping background clip using ffmpeg's built-in
video generators (no downloads, no stock footage licensing to worry about).
"""

import logging
import shutil
import subprocess

import config

log = logging.getLogger(__name__)


def _check_ffmpeg():
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "Could not find the 'ffmpeg' command on PATH. Install it as a "
            "system package (e.g. `apt install ffmpeg`, `brew install "
            "ffmpeg`, or download from ffmpeg.org) -- `pip install` alone "
            "will not install it."
        )


def generate_background(duration_seconds: float, out_path: str, seed: int = 0):
    _check_ffmpeg()
    w, h, fps = config.VIDEO_WIDTH, config.VIDEO_HEIGHT, config.FPS

    # Guard against a zero/near-zero duration (e.g. an empty script produced
    # an empty wav) which would otherwise produce an unusable 0-frame video.
    duration_seconds = max(duration_seconds, 0.5)

    filter_expr = (
        f"nullsrc=size={w}x{h}:duration={duration_seconds}:rate={fps},"
        f"geq="
        f"r='128+80*sin(2*PI*(X/{w}+T/6+{seed}))':"
        f"g='128+80*sin(2*PI*(Y/{h}+T/8+{seed*1.3}))':"
        f"b='128+80*sin(2*PI*((X+Y)/({w}+{h})+T/5+{seed*0.7}))'"
    )

    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", filter_expr,
        "-t", str(duration_seconds),
        "-pix_fmt", "yuv420p",
        out_path,
    ]
    log.info("Generating %.1fs background -> %s", duration_seconds, out_path)
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed generating background '{out_path}' (exit code "
            f"{result.returncode}).\nstderr:\n"
            f"{result.stderr.decode('utf-8', errors='replace')}"
        )
    return out_path


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()
    generate_background(10, "work/test_bg.mp4", seed=1)
    print("Wrote work/test_bg.mp4")
