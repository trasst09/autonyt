"""
Transcribes a .wav file with word-level timestamps using faster-whisper,
then writes an .ass subtitle file styled as big bold word-by-word captions.
"""

import logging

import config

log = logging.getLogger(__name__)

ASS_HEADER = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {config.VIDEO_WIDTH}
PlayResY: {config.VIDEO_HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,Arial Black,90,&H00FFFFFF,&H00000000,&H00000000,-1,0,1,6,0,5,80,80,400,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

_model_cache = {}


def _fmt_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _get_model():
    # Cache the loaded model across calls within one process (main.py builds
    # several videos per run) so we only pay the load cost once.
    if "model" not in _model_cache:
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise RuntimeError(
                "faster-whisper is not installed. Install it with "
                "`pip install faster-whisper`."
            ) from e

        log.info("Loading faster-whisper model 'base.en' (first run downloads it)...")
        try:
            _model_cache["model"] = WhisperModel("base.en", device="cpu", compute_type="int8")
        except Exception as e:
            raise RuntimeError(
                "Failed to load the faster-whisper 'base.en' model. If this is "
                "the first run, it needs to download the model from Hugging "
                "Face -- check your network connection. Original error: "
                f"{e}"
            ) from e
    return _model_cache["model"]


def transcribe_words(wav_path: str) -> list[dict]:
    model = _get_model()
    log.info("Transcribing %s for word-level timestamps...", wav_path)
    segments, _ = model.transcribe(wav_path, word_timestamps=True)

    words = []
    for segment in segments:
        for w in segment.words:
            words.append({"word": w.word.strip(), "start": w.start, "end": w.end})

    if not words:
        log.warning(
            "faster-whisper returned zero words for %s -- captions file will "
            "be empty. Check that the audio isn't silent.",
            wav_path,
        )
    return words


def write_ass(words: list[dict], out_ass_path: str):
    lines = [ASS_HEADER]
    for w in words:
        if not w["word"]:
            continue
        start = _fmt_time(w["start"])
        end = _fmt_time(w["end"])
        text = w["word"].upper()
        lines.append(f"Dialogue: 0,{start},{end},Word,,0,0,0,,{text}")

    with open(out_ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    log.info("Wrote captions -> %s (%d words)", out_ass_path, len(words))
    return out_ass_path


def generate_captions(wav_path: str, out_ass_path: str):
    words = transcribe_words(wav_path)
    return write_ass(words, out_ass_path)


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()
    generate_captions("work/test.wav", "work/test.ass")
    print("Wrote work/test.ass")
