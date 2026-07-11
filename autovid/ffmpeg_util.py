"""
Shared ffmpeg encode helper: run with the configured GPU encoder, and if it
fails (e.g. NVENC unavailable on some machine), transparently retry on CPU
libx264 so a video always gets produced.
"""

import logging
import subprocess

import config

log = logging.getLogger(__name__)

# Encoders that failed once this run -- don't waste time re-attempting them for
# every subsequent clip (a 5-video batch does ~10 encodes). Once NVENC fails on a
# too-old driver, the whole run just uses libx264.
_dead_encoders = set()


def run_encode(build_cmd, what: str):
    """`build_cmd(encoder)` returns a full ffmpeg command list for that encoder.
    Try config.VIDEO_ENCODER, fall back to libx264 on failure (and remember the
    failure so the rest of the run skips the doomed GPU attempt)."""
    encoder = config.VIDEO_ENCODER
    if encoder in _dead_encoders:
        encoder = "libx264"
    result = subprocess.run(build_cmd(encoder), capture_output=True)
    if result.returncode != 0 and encoder != "libx264":
        tail = result.stderr.decode("utf-8", errors="replace")[-300:]
        log.warning("Encoder %s failed for %s; using CPU (libx264) for the rest of "
                    "this run. %s", encoder, what, tail)
        _dead_encoders.add(encoder)
        result = subprocess.run(build_cmd("libx264"), capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed {what} (exit {result.returncode}).\nstderr:\n"
            f"{result.stderr.decode('utf-8', errors='replace')}"
        )
    return result
