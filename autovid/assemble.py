"""
Combines a background video + narration audio + .ass captions into the final MP4.
"""

import logging
import os
import shutil
import subprocess

log = logging.getLogger(__name__)


def _check_ffmpeg():
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "Could not find the 'ffmpeg' command on PATH. Install it as a "
            "system package (e.g. `apt install ffmpeg`, `brew install "
            "ffmpeg`, or download from ffmpeg.org) -- `pip install` alone "
            "will not install it."
        )


def _escape_for_filtergraph(path: str) -> str:
    """Escape a filesystem path for safe use inside an ffmpeg -vf filtergraph.

    ffmpeg filtergraph syntax treats ':' , '\\', and "'" specially. This
    matters a lot on Windows, where paths look like 'C:\\Users\\me\\x.ass' --
    the drive-letter colon and backslashes would otherwise break filter
    option parsing. We convert to a forward-slash path and backslash-escape
    the characters the filtergraph parser treats as special.
    """
    p = path.replace("\\", "/")
    p = p.replace("\\", "\\\\")  # no-op after the line above, kept for clarity
    p = p.replace(":", "\\:")
    p = p.replace("'", "\\'")
    return p


def assemble(background_path: str, audio_path: str, ass_path: str, out_path: str):
    _check_ffmpeg()

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)

    ass_escaped = _escape_for_filtergraph(ass_path)
    vf = f"ass='{ass_escaped}'"

    cmd = [
        "ffmpeg", "-y",
        "-i", background_path,
        "-i", audio_path,
        "-vf", vf,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-c:a", "aac",
        "-shortest",
        out_path,
    ]
    log.info("Assembling final video -> %s", out_path)
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed assembling '{out_path}' (exit code "
            f"{result.returncode}).\nstderr:\n"
            f"{result.stderr.decode('utf-8', errors='replace')}"
        )

    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise RuntimeError(
            f"ffmpeg reported success but did not produce a non-empty file "
            f"at '{out_path}'."
        )

    return out_path


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()
    assemble("work/test_bg.mp4", "work/test.wav", "work/test.ass", "output/test_final.mp4")
    print("Wrote output/test_final.mp4")
