"""
Smoke test for the local half of the pipeline (Piper -> faster-whisper ->
ffmpeg background -> ffmpeg assemble). Deliberately skips the Nemotron call
so it can run with no API key and no network access beyond what Piper /
faster-whisper need on first run (model downloads).

Run directly:
    python test_pipeline.py

Or with pytest:
    pytest test_pipeline.py

On failure, prints a clear message naming which dependency/stage broke,
instead of a bare traceback, so a broken local setup (missing ffmpeg,
missing piper binary, missing voice model, etc.) is easy to diagnose.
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
    if shutil.which("piper") is None:
        _fail(
            "pre-flight (piper)",
            "The 'piper' command is not on PATH. `pip install piper-tts` "
            "and make sure your environment's script directory is on PATH.",
        )

    import config

    if not os.path.exists(config.PIPER_VOICE_PATH):
        _fail(
            "pre-flight (piper voice model)",
            f"No voice model at '{config.PIPER_VOICE_PATH}'. Download a "
            "voice (.onnx + .onnx.json) from "
            "https://github.com/rhasspy/piper/blob/master/VOICES.md into "
            "voices/.",
        )

    try:
        import faster_whisper  # noqa: F401
    except ImportError as e:
        _fail(
            "pre-flight (faster-whisper)",
            "faster-whisper is not installed. `pip install faster-whisper`.",
            e,
        )

    # --- Stage 1: Piper TTS ---
    log.info("Stage 1/4: Piper TTS synthesis...")
    try:
        import tts_gen

        tts_gen.synthesize(TEST_SCRIPT, wav_path)
    except Exception as e:
        _fail(
            "Piper TTS (tts_gen.synthesize)",
            "Piper is installed but failed to run. Check that the voice "
            "model matches your installed piper version, and see the "
            "stderr captured in the error below.",
            e,
        )

    if not os.path.exists(wav_path) or os.path.getsize(wav_path) == 0:
        _fail("Piper TTS output check", f"'{wav_path}' was not created or is empty.")

    # --- Stage 2: faster-whisper captions ---
    log.info("Stage 2/4: faster-whisper transcription + .ass captions...")
    try:
        import captions

        captions.generate_captions(wav_path, ass_path)
    except Exception as e:
        _fail(
            "faster-whisper (captions.generate_captions)",
            "faster-whisper failed to transcribe the test audio. If this "
            "is the first run, it needs network access to download the "
            "'base.en' CTranslate2 model from Hugging Face.",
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

        assemble.assemble(bg_path, wav_path, ass_path, out_path)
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
