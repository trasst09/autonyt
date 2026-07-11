"""
Smoke test for the media half of the pipeline (edge-tts + RVC -> script-based
.ass captions -> ffmpeg background -> ffmpeg assemble). Skips the script step and
uses a hardcoded sentence. Every stage here is local/free, so no API key is needed.

Run directly:
    python test_pipeline.py

Or with pytest:
    pytest test_pipeline.py

On failure, prints a clear message naming which dependency/stage broke,
instead of a bare traceback, so a broken setup (missing ffmpeg, no network for
first-run model downloads, etc.) is easy to diagnose.
"""

import os
import shutil
import sys

import logging_setup

logging_setup.configure_logging()

import logging

log = logging.getLogger(__name__)

TEST_SCRIPT = (
    "This is a smoke test of the auto vid pipeline. "
    "If you can hear this sentence with captions on screen, "
    "text to speech, transcription, and video assembly are all working."
)

SMOKE_DIR = "work/smoke_test"


def _fail(stage: str, hint: str, exc: Exception = None):
    log.error("SMOKE TEST FAILED at stage: %s", stage)
    log.error("Likely cause / fix: %s", hint)
    if exc is not None:
        log.error("Underlying error: %s", exc)
    sys.exit(1)


def run_smoke_test():
    os.makedirs(SMOKE_DIR, exist_ok=True)

    wav_path = os.path.join(SMOKE_DIR, "smoke.wav")
    ass_path = os.path.join(SMOKE_DIR, "smoke.ass")
    bg_path = os.path.join(SMOKE_DIR, "smoke_bg.mp4")
    out_path = os.path.join(SMOKE_DIR, "smoke_final.mp4")

    # --- Stage 0: fast pre-flight checks with clear names ---
    if shutil.which("ffmpeg") is None:
        _fail(
            "pre-flight (ffmpeg)",
            "ffmpeg is not on PATH. Install the system binary: "
            "`apt install ffmpeg` / `brew install ffmpeg` / "
            "download from ffmpeg.org. `pip install` does not provide it.",
        )

    # Note: this smoke test is fully free/local -- no API key needed. Only the
    # real run's script step (main.py) uses OpenRouter.
    import config
    import characters

    character = characters.get(config.DEFAULT_CHARACTER)

    # --- Stage 1: edge-tts base voice (+ RVC if a model is present) ---
    log.info("Stage 1/4: edge-tts synthesis (+ RVC if configured)...")
    try:
        import tts_gen

        tts_gen.synthesize(TEST_SCRIPT, wav_path, character)
    except Exception as e:
        _fail(
            "TTS (tts_gen.synthesize)",
            "edge-tts failed. It's free but needs internet access; check your "
            "connection. (RVC is optional and falls back to the base voice.)",
            e,
        )

    if not os.path.exists(wav_path) or os.path.getsize(wav_path) == 0:
        _fail("TTS output check", f"'{wav_path}' was not created or is empty.")

    # --- Stage 2: script-based .ass captions ---
    log.info("Stage 2/4: building .ass captions from the script...")
    try:
        import wave
        import captions

        with wave.open(wav_path, "rb") as f:
            _dur = f.getnframes() / float(f.getframerate())
        captions.from_audio(wav_path, TEST_SCRIPT, _dur, ass_path)
    except Exception as e:
        _fail(
            "captions (captions.from_script)",
            "Building the .ass caption file from the script failed (see error below).",
            e,
        )

    if not os.path.exists(ass_path) or os.path.getsize(ass_path) == 0:
        _fail("Captions output check", f"'{ass_path}' was not created or is empty.")

    # --- Stage 3: ffmpeg background ---
    log.info("Stage 3/4: ffmpeg background generation...")
    try:
        import wave

        with wave.open(wav_path, "rb") as f:
            duration = f.getnframes() / float(f.getframerate())

        import background

        background.generate_background(duration, bg_path, seed=1)
    except Exception as e:
        _fail(
            "ffmpeg background (background.generate_background)",
            "ffmpeg is installed but the background-generation filtergraph "
            "failed. Check your ffmpeg version supports the geq/lavfi "
            "filters (any recent build should).",
            e,
        )

    if not os.path.exists(bg_path) or os.path.getsize(bg_path) == 0:
        _fail("Background output check", f"'{bg_path}' was not created or is empty.")

    # --- Stage 4: ffmpeg assemble ---
    log.info("Stage 4/4: ffmpeg final assembly (burning in captions)...")
    try:
        import assemble

        assemble.assemble(bg_path, wav_path, ass_path, out_path,
                          overlays=[{"image": character.get("image")}])
    except Exception as e:
        _fail(
            "ffmpeg assemble (assemble.assemble)",
            "ffmpeg failed to burn captions into the final video. Common "
            "cause: your ffmpeg build lacks libass support (`ffmpeg "
            "-filters | grep ass`) -- reinstall ffmpeg with libass enabled.",
            e,
        )

    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        _fail("Final output check", f"'{out_path}' was not created or is empty.")

    log.info("SMOKE TEST PASSED. Final video: %s", out_path)
    return out_path


def test_pipeline():
    """pytest entry point."""
    run_smoke_test()


if __name__ == "__main__":
    run_smoke_test()
