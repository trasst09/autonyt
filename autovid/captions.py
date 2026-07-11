"""
Word-by-word .ass captions, timed by transcribing the narration with
faster-whisper (real word-level timestamps), with the generated script used as
a backup for the *text*: wherever Whisper mis-hears a word (a nonsensical or
wrong word), we keep Whisper's timing but swap in the correct word from the
script. Whisper and the script are aligned with difflib, so this works even
when Whisper drops or invents words.

If Whisper produces nothing (or isn't available), we fall back entirely to the
script text spread across the clip -- the run never breaks over captions.
"""

import difflib
import logging
import re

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
    seconds = max(seconds, 0.0)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _distribute(text: str, start: float, end: float) -> list[dict]:
    """Spread `text`'s words across [start, end], each slice proportional to word
    length. Used for the script fallback and for stretches Whisper mis-heard."""
    words = [w for w in text.split() if w]
    if not words:
        return []
    weights = [len(w) + 1 for w in words]
    total = sum(weights)
    span = max(end - start, 0.0)
    out, t = [], start
    for w, wt in zip(words, weights):
        dur = span * wt / total
        out.append({"word": w, "start": t, "end": t + dur})
        t += dur
    return out


def _get_model():
    # Load once per process (main.py builds several videos per run).
    if "model" not in _model_cache:
        from faster_whisper import WhisperModel

        log.info("Loading faster-whisper 'base.en' (first run downloads it)...")
        _model_cache["model"] = WhisperModel("base.en", device="cpu", compute_type="int8")
    return _model_cache["model"]


def transcribe_words(wav_path: str) -> list[dict]:
    model = _get_model()
    log.info("Transcribing %s for word-level timestamps...", wav_path)
    segments, _ = model.transcribe(wav_path, word_timestamps=True)
    words = []
    for segment in segments:
        for w in segment.words:
            words.append({"word": w.word.strip(), "start": w.start, "end": w.end})
    return words


def _norm(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


def _reconcile(whisper_words: list[dict], script_text: str) -> list[dict]:
    """Align Whisper's words to the script and correct the text on divergence,
    keeping Whisper's timing. difflib opcodes:
      equal   -> Whisper matched the script: trust Whisper (word + timing).
      replace -> Whisper mis-heard: keep the timing span, use the script words.
      delete  -> Whisper invented words not in the script: drop them.
      insert  -> Whisper missed script words: slot them into the gap.
    """
    sw = [w for w in script_text.split() if w]
    if not sw:
        return whisper_words
    a = [_norm(x["word"]) for x in whisper_words]
    b = [_norm(x) for x in sw]
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)

    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out.extend(whisper_words[i1:i2])
        elif tag == "replace":
            out.extend(_distribute(" ".join(sw[j1:j2]),
                                   whisper_words[i1]["start"], whisper_words[i2 - 1]["end"]))
        elif tag == "delete":
            continue
        elif tag == "insert":
            start = out[-1]["end"] if out else 0.0
            end = whisper_words[i1]["start"] if i1 < len(whisper_words) else start
            if end <= start:
                # ponytail: no next word to bound against -> 0.4s/word nominal.
                end = start + 0.4 * (j2 - j1)
            out.extend(_distribute(" ".join(sw[j1:j2]), start, end))
    return out


def write_ass(words: list[dict], out_ass_path: str):
    lines = [ASS_HEADER]
    for w in words:
        if not w["word"]:
            continue
        lines.append(
            f"Dialogue: 0,{_fmt_time(w['start'])},{_fmt_time(w['end'])},Word,,0,0,0,,{w['word'].upper()}"
        )
    with open(out_ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    log.info("Wrote captions -> %s (%d words)", out_ass_path, len(words))
    return out_ass_path


def from_audio(wav_path: str, script_text: str, duration: float, out_ass_path: str):
    """Whisper-timed captions for `wav_path`, corrected against `script_text`.
    Any transcription failure falls back to the script spread across the clip."""
    try:
        words = transcribe_words(wav_path)
    except Exception:
        log.exception("Whisper transcription failed; using the script text for captions.")
        words = []
    if words:
        words = _reconcile(words, script_text)
    else:
        log.warning("Whisper returned no words; using the script text for captions.")
        words = _distribute(script_text, 0.0, max(duration, 0.1))
    return write_ass(words, out_ass_path)


def from_script(script_text: str, duration: float, out_ass_path: str):
    """Pure script-timed captions (no audio) -- the backup path, exposed for
    tests and callers that don't have a wav."""
    return write_ass(_distribute(script_text, 0.0, max(duration, 0.1)), out_ass_path)


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()

    # Self-check: Whisper mis-hears "inflation" as gibberish -> reconcile must
    # restore the script word while keeping Whisper's timing, and drop an
    # invented word.
    whisper = [
        {"word": "why", "start": 0.0, "end": 0.4},
        {"word": "inflashun", "start": 0.4, "end": 1.0},   # nonsensical
        {"word": "hurts", "start": 1.0, "end": 1.4},
        {"word": "uh", "start": 1.4, "end": 1.5},           # invented (not in script)
    ]
    fixed = _reconcile(whisper, "why inflation hurts")
    got = [w["word"] for w in fixed]
    assert got == ["why", "inflation", "hurts"], got
    assert fixed[1]["start"] == 0.4 and fixed[1]["end"] == 1.0, fixed[1]  # Whisper timing kept
    print("captions.py self-check passed")
