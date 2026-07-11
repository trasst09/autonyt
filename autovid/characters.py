"""
Loads the character index (assets/characters.json): each character maps to an
on-screen image and a voice (edge-tts base voice + optional RVC model).

To add a character later: drop its PNG in assets/characterPNG/, its RVC .pth
(+ .index) in assets/, and add an entry here -- no code changes needed.
"""

import json
import logging

import config

log = logging.getLogger(__name__)

_cache = None


def _load():
    global _cache
    if _cache is None:
        with open(config.CHARACTERS_INDEX, encoding="utf-8") as f:
            _cache = json.load(f)
    return _cache


def get(name: str) -> dict:
    chars = _load()
    if name not in chars:
        raise RuntimeError(
            f"Character {name!r} not found in {config.CHARACTERS_INDEX}. "
            f"Known characters: {sorted(chars)}"
        )
    return {"name": name, **chars[name]}


def names() -> list:
    return sorted(_load())


def add(name: str, base_voice: str, image: str, pitch: int = 0):
    """Add a character to the index and persist it. No RVC model -- the pipeline
    falls back to the base voice (see tts_gen._rvc_convert), so a new character
    speaks in `base_voice` until you drop in a .pth and edit the entry."""
    chars = _load()
    if name in chars:
        raise RuntimeError(f"Character {name!r} already exists.")
    chars[name] = {"image": image, "base_voice": base_voice, "pitch": pitch}
    with open(config.CHARACTERS_INDEX, "w", encoding="utf-8") as f:
        json.dump(chars, f, indent=2)
