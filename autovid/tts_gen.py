"""
Converts a script string into a .wav file using Piper TTS (local, free, offline).

Piper's CLI flag spelling has drifted across releases of the piper-tts pip
package (`--output_file` vs `--output-file`). We try the documented spelling
first and transparently retry with the alternate spelling if argument
parsing fails, so this keeps working across versions without the caller
needing to know which one is installed.
"""

import logging
import os
import shutil
import subprocess

import config

log = logging.getLogger(__name__)

_OUTPUT_FLAG_CANDIDATES = ["--output_file", "--output-file"]


def _piper_binary() -> str:
    path = shutil.which("piper")
    if path is None:
        raise RuntimeError(
            "Could not find the 'piper' command on PATH. Install it with "
            "`pip install piper-tts` (and make sure your virtualenv's bin/ "
            "or Scripts/ directory is on PATH)."
        )
    return path


def _check_voice_model():
    if not os.path.exists(config.PIPER_VOICE_PATH):
        raise RuntimeError(
            f"Piper voice model not found at '{config.PIPER_VOICE_PATH}'. "
            "Download a voice (.onnx + .onnx.json) from "
            "https://github.com/rhasspy/piper/blob/master/VOICES.md into "
            "voices/, and make sure config.PIPER_VOICE_PATH points at the "
            ".onnx file."
        )
    json_sidecar = config.PIPER_VOICE_PATH + ".json"
    if not os.path.exists(json_sidecar):
        log.warning(
            "Expected Piper voice config sidecar at '%s' but it's missing; "
            "Piper may fail to load the voice.",
            json_sidecar,
        )


def synthesize(text: str, out_wav_path: str, _flag_index: int = 0):
    _check_voice_model()
    binary = _piper_binary()

    os.makedirs(os.path.dirname(out_wav_path) or ".", exist_ok=True)

    output_flag = _OUTPUT_FLAG_CANDIDATES[_flag_index]
    cmd = [
        binary,
        "--model", config.PIPER_VOICE_PATH,
        output_flag, out_wav_path,
    ]
    log.info("Running piper -> %s", out_wav_path)
    result = subprocess.run(
        cmd, input=text.encode("utf-8"), capture_output=True
    )

    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace")
        # If it looks like an argument-parsing problem and we haven't tried
        # the alternate flag spelling yet, retry once with it.
        looks_like_arg_error = (
            "unrecognized argument" in stderr.lower()
            or "unrecognized arguments" in stderr.lower()
            or "error: the following arguments are required" in stderr.lower()
        )
        if looks_like_arg_error and _flag_index + 1 < len(_OUTPUT_FLAG_CANDIDATES):
            log.warning(
                "piper rejected flag '%s' (%s); retrying with '%s'",
                output_flag, stderr.strip().splitlines()[-1] if stderr.strip() else "?",
                _OUTPUT_FLAG_CANDIDATES[_flag_index + 1],
            )
            return synthesize(text, out_wav_path, _flag_index=_flag_index + 1)

        raise RuntimeError(
            f"piper failed (exit code {result.returncode}) while synthesizing "
            f"'{out_wav_path}'.\nstderr:\n{stderr}"
        )

    if not os.path.exists(out_wav_path) or os.path.getsize(out_wav_path) == 0:
        raise RuntimeError(
            f"piper reported success but did not produce a non-empty file at "
            f"'{out_wav_path}'."
        )

    return out_wav_path


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()
    synthesize(
        "This is a test of the Piper text to speech engine.",
        "work/test.wav",
    )
    print("Wrote work/test.wav")
