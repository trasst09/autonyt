"""
Turns a script into a character .wav in two steps, both free:

  1. edge-tts (Microsoft's free online TTS, no API key) speaks the script in the
     character's base voice, sped up per config.TTS_RATE for short-form pacing
     -> mp3, which we convert to wav with ffmpeg.
  2. If the character has an RVC model, we convert the timbre to that voice.
     If it's absent, we keep the base voice so the pipeline still runs.

The character (image + voice) comes from the characters index; see characters.py.
RVC pulls PyTorch and is the heavy part of the install.
"""

import asyncio
import logging
import os
import shutil
import subprocess

import config

log = logging.getLogger(__name__)


# Per-line delivery. `rate` is a delta added to config.TTS_RATE; pitch/volume are
# absolute edge-tts values. Unknown tones fall back to neutral.
TONE_PROSODY = {
    "neutral":   {},
    "excited":   {"rate": "+15%", "pitch": "+12Hz", "volume": "+15%"},
    "angry":     {"rate": "+10%", "pitch": "+8Hz",  "volume": "+25%"},
    "shouting":  {"rate": "+10%", "pitch": "+15Hz", "volume": "+35%"},
    "sarcastic": {"rate": "-5%",  "pitch": "-4Hz"},
    "deadpan":   {"rate": "-8%",  "pitch": "-6Hz"},
    "smug":      {"rate": "-3%",  "pitch": "+3Hz"},
    "confused":  {"rate": "-5%",  "pitch": "+6Hz"},
    "nervous":   {"rate": "+18%", "pitch": "+8Hz"},
    "sad":       {"rate": "-12%", "pitch": "-8Hz", "volume": "-5%"},
    "whisper":   {"rate": "-5%",  "pitch": "-2Hz", "volume": "-35%"},
}


def _pct(s) -> int:
    return int(str(s).replace("%", "").replace("+", "")) if s else 0


def _combine_rate(base: str, delta) -> str:
    return f"{_pct(base) + _pct(delta):+d}%"


def _edge_tts(text, mp3_path, voice, rate, volume="+0%", pitch="+0Hz"):
    import edge_tts

    async def _run():
        await edge_tts.Communicate(text, voice, rate=rate, volume=volume, pitch=pitch).save(mp3_path)

    asyncio.run(_run())


def _trim_silence(wav_path: str):
    """Trim leading/trailing silence so concatenated dialogue lines flow instead
    of leaving dead air between turns. Internal pauses are left intact."""
    tmp = wav_path + ".trim.wav"
    af = (
        "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB:detection=peak,"
        "areverse,"
        "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-45dB:detection=peak,"
        "areverse"
    )
    r = subprocess.run(["ffmpeg", "-y", "-i", wav_path, "-af", af, tmp], capture_output=True)
    if r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 1000:
        os.replace(tmp, wav_path)
    elif os.path.exists(tmp):
        os.remove(tmp)


def _ffmpeg_to_wav(src: str, wav_path: str):
    result = subprocess.run(
        ["ffmpeg", "-y", "-i", src, "-ac", "1", wav_path],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "ffmpeg failed converting the base TTS audio to wav:\n"
            + result.stderr.decode("utf-8", errors="replace")
        )


_rvc_cache = {}


def _patch_torch_load():
    """PyTorch >= 2.6 defaults torch.load(weights_only=True), which rejects the
    fairseq globals in hubert_base.pt and breaks RVC. These checkpoints are
    trusted (official RVC assets + the model you chose), so force the old
    behaviour. Idempotent."""
    import torch

    if getattr(torch.load, "_rvc_patched", False):
        return
    _orig = torch.load

    def _patched(*a, **k):
        k.setdefault("weights_only", False)
        return _orig(*a, **k)

    _patched._rvc_patched = True
    torch.load = _patched


def _resolve_device():
    """Honor config.RVC_DEVICE but fall back to CPU if CUDA was asked for and
    isn't actually available, so a missing/broken GPU never crashes a run."""
    dev = config.RVC_DEVICE
    if dev.startswith("cuda"):
        import torch

        if not torch.cuda.is_available():
            log.warning("RVC_DEVICE=%s but CUDA is unavailable; using CPU.", dev)
            return "cpu:0"
    return dev


def _get_rvc(model: str, index: str):
    # Loading the model + hubert takes several seconds; cache per model so a
    # batch of videos (or multiple characters) only pays that once each.
    if model not in _rvc_cache:
        _patch_torch_load()
        from rvc_python.infer import RVCInference

        rvc = RVCInference(device=_resolve_device())
        rvc.load_model(model, index_path=index or "")
        _rvc_cache[model] = rvc
    return _rvc_cache[model]


def _rvc_convert(in_wav: str, out_wav: str, character: dict) -> bool:
    """Convert in_wav to the character's RVC voice. Returns True on success,
    False (with a warning) if the character has no model or the call fails --
    the caller then falls back to the base voice."""
    model = character.get("rvc_model")
    if not model or not os.path.exists(model):
        log.warning(
            "Character %r has no RVC model at %r -- using the base voice.",
            character.get("name"), model,
        )
        return False
    try:
        rvc = _get_rvc(model, character.get("rvc_index", ""))
        rvc.set_params(f0up_key=int(character.get("pitch", 0)))
        rvc.infer_file(in_wav, out_wav)
    except Exception:
        log.exception(
            "RVC conversion failed for %r; falling back to the base voice.",
            character.get("name"),
        )
        return False
    if not os.path.exists(out_wav) or os.path.getsize(out_wav) == 0:
        log.warning("RVC produced no output; falling back to the base voice.")
        return False
    return True


def synthesize(text: str, out_wav_path: str, character: dict, tone: str = None):
    """Speak `text` in `character`'s voice -> out_wav_path. `tone` (e.g.
    "excited", "sarcastic") shapes the delivery -- see TONE_PROSODY."""
    out_dir = os.path.dirname(out_wav_path) or "."
    os.makedirs(out_dir, exist_ok=True)

    base_mp3 = out_wav_path + ".base.mp3"
    base_wav = out_wav_path + ".base.wav"

    prosody = TONE_PROSODY.get((tone or "neutral").lower(), {})
    rate = _combine_rate(config.TTS_RATE, prosody.get("rate"))
    volume = prosody.get("volume", "+0%")
    pitch = prosody.get("pitch", "+0Hz")

    voice = character.get("base_voice") or config.BASE_TTS_VOICE
    log.info("edge-tts (%s, %s, rate %s) -> %r", voice, tone or "neutral", rate,
             character.get("name"))
    _edge_tts(text, base_mp3, voice, rate, volume, pitch)
    _ffmpeg_to_wav(base_mp3, base_wav)

    try:
        if not _rvc_convert(base_wav, out_wav_path, character):
            if config.REQUIRE_RVC:
                raise RuntimeError(
                    f"RVC voice conversion failed for character {character.get('name')!r} "
                    f"and REQUIRE_RVC is on, so the base voice will not be used. Check the "
                    f"RVC warning/traceback logged above (missing rvc_model .pth, or an RVC "
                    f"error). Set REQUIRE_RVC=0 in .env to allow the base-voice fallback."
                )
            shutil.copyfile(base_wav, out_wav_path)
    finally:
        for tmp in (base_mp3, base_wav):
            try:
                os.remove(tmp)
            except OSError:
                pass

    _trim_silence(out_wav_path)

    if not os.path.exists(out_wav_path) or os.path.getsize(out_wav_path) == 0:
        raise RuntimeError(f"TTS produced no audio at '{out_wav_path}'.")
    return out_wav_path


def _wav_duration(path: str) -> float:
    import wave

    with wave.open(path, "rb") as f:
        return f.getnframes() / float(f.getframerate())


def synthesize_dialogue(turns: list, out_wav_path: str, char_lookup):
    """Synthesize each dialogue turn in its speaker's voice, concatenate into one
    wav, and return timed segments [{"speaker","image","start","end"}] so the
    assembler can show the right character while each speaks.

    `turns`: [{"speaker": name, "line": text}, ...]
    `char_lookup`: name -> character dict (from characters.get).
    """
    out_dir = os.path.dirname(out_wav_path) or "."
    os.makedirs(out_dir, exist_ok=True)

    seg_paths, segments, t = [], [], 0.0
    for i, turn in enumerate(turns):
        char = char_lookup(turn["speaker"])
        seg_path = f"{out_wav_path}.seg{i}.wav"
        synthesize(turn["line"], seg_path, char, turn.get("tone"))
        dur = _wav_duration(seg_path)
        segments.append({
            "speaker": turn["speaker"], "image": char.get("image"),
            "start": round(t, 3), "end": round(t + dur, 3),
        })
        t += dur
        seg_paths.append(seg_path)

    # Concatenate all segment wavs into one (aresample guards against any
    # sample-rate mismatch, e.g. an RVC segment vs a base-voice fallback).
    parts = [f"[{i}:a]aresample=40000[a{i}]" for i in range(len(seg_paths))]
    concat_in = "".join(f"[a{i}]" for i in range(len(seg_paths)))
    filtergraph = ";".join(parts) + f";{concat_in}concat=n={len(seg_paths)}:v=0:a=1[out]"
    cmd = ["ffmpeg", "-y"]
    for p in seg_paths:
        cmd += ["-i", p]
    cmd += ["-filter_complex", filtergraph, "-map", "[out]", out_wav_path]
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(
            "ffmpeg failed concatenating dialogue segments:\n"
            + result.stderr.decode("utf-8", errors="replace")
        )

    for p in seg_paths:
        try:
            os.remove(p)
        except OSError:
            pass
    return segments


if __name__ == "__main__":
    import logging_setup
    import characters

    logging_setup.configure_logging()
    synthesize("Holy crap, Lois, this is the Peter Griffin voice test.",
               "work/test.wav", characters.get(config.DEFAULT_CHARACTER))
    print("Wrote work/test.wav")
