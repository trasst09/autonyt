"""
Per-video topic (a.k.a. category) plus a persistent log of topics ever done.

Two small sidecar files in output/:
  categories.json  filename -> topic          groups videos into topic-sets
  topics_log.json  topic    -> "YYYY-MM-DD HH:MM"   when a topic was last generated;
                                                    persists even if its videos are deleted

main.py calls record() as each video finishes, so every generated video is filed
under its --topic automatically. The dashboard reads these to group videos and show
the "Topics done" log, and lets you re-file a video via set_category().
"""

import json
import os
from datetime import datetime

import config

_CATS = os.path.join(config.OUTPUT_DIR, "categories.json")
_LOG = os.path.join(config.OUTPUT_DIR, "topics_log.json")


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _save(path: str, data: dict):
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def norm(topic: str) -> str:
    """Canonical topic key: trimmed, whitespace-collapsed, lowercased -- so
    'Medieval History' and 'medieval  history' land in the same set."""
    return " ".join((topic or "").split()).lower()


def categories() -> dict:
    return _load(_CATS)


def topics_log() -> dict:
    return _load(_LOG)


def set_category(filename: str, topic: str):
    """Assign a video's topic, or clear it when topic is empty. Does not stamp the
    done-log -- re-filing an existing video isn't a new run."""
    cats = _load(_CATS)
    t = norm(topic)
    if t:
        cats[filename] = t
    else:
        cats.pop(filename, None)
    _save(_CATS, cats)


def record(filename: str, topic: str, now: str = None):
    """main.py: file a freshly generated video under its topic and stamp the
    done-log with the time. `now` is injectable for testing."""
    t = norm(topic)
    if not t:
        return
    set_category(filename, t)
    log = _load(_LOG)
    log[t] = now or datetime.now().strftime("%Y-%m-%d %H:%M")
    _save(_LOG, log)


def _demo():
    # ponytail: self-check -- point the module at a temp dir and exercise the logic.
    import tempfile
    global _CATS, _LOG, config
    d = tempfile.mkdtemp()
    _CATS, _LOG = os.path.join(d, "c.json"), os.path.join(d, "l.json")
    orig_out = config.OUTPUT_DIR
    config.OUTPUT_DIR = d

    assert categories() == {} and topics_log() == {}
    record("01-inflation.mp4", "Economics", now="2026-07-10 12:00")
    record("02-supply.mp4", "  economics ", now="2026-07-10 12:05")  # same set after norm
    assert categories() == {"01-inflation.mp4": "economics", "02-supply.mp4": "economics"}
    assert topics_log() == {"economics": "2026-07-10 12:05"}          # last stamp wins

    set_category("03-old.mp4", "Medieval History")                    # manual file, no log stamp
    assert categories()["03-old.mp4"] == "medieval history"
    assert "medieval history" not in topics_log()

    set_category("01-inflation.mp4", "")                              # clear
    assert "01-inflation.mp4" not in categories()

    config.OUTPUT_DIR = orig_out
    print("catalog self-check OK")


if __name__ == "__main__":
    _demo()
