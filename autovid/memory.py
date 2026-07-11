"""
Per-topic memory: one markdown file per category at output/memory/<slug>.md that
accumulates what's been made in that topic -- the angle/title, character(s),
source file, and the full script or dialogue text. It's the shared "memory" for a
category: a human-readable record of covered ground (and a ready context blob to
feed back into script_gen so future videos don't repeat angles).

main.py calls remember() as each video finishes. The top of each file is a free
notes area you can edit by hand; entries are only ever *appended* below the marker
line, so your notes are never overwritten.
"""

import os
import re
from datetime import datetime

import config
import catalog

MEMORY_DIR = os.path.join(config.OUTPUT_DIR, "memory")

_MARK = "<!-- Entries below are appended automatically. Edit anything above this line. -->"


def slug(topic: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (topic or "").strip().lower()).strip("-")
    return s or "uncategorized"


def path_for(topic: str) -> str:
    return os.path.join(MEMORY_DIR, slug(catalog.norm(topic)) + ".md")


def _header(name: str) -> str:
    return (f"# {name} — memory\n\n"
            f"_Shared memory for the **{name}** topic. Jot notes above the line; "
            f"each generated video is logged below._\n\n{_MARK}\n")


def remember(topic: str, title: str, body: str, characters: str, filename: str,
             now: str = None):
    """Append one video's entry to its topic memory, creating the file (with a
    header) on first use. No-op for an empty topic."""
    topic = catalog.norm(topic)
    if not topic:
        return None
    os.makedirs(MEMORY_DIR, exist_ok=True)
    p = path_for(topic)
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            f.write(_header(topic.title()))
    stamp = now or datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = (f"\n## {stamp} — {title}\n"
             f"- character(s): {characters}\n"
             f"- file: `{filename}`\n\n"
             f"{(body or '').strip()}\n")
    with open(p, "a", encoding="utf-8") as f:
        f.write(entry)
    return p


def _demo():
    # ponytail: self-check -- header written once, entries appended, notes preserved.
    import tempfile
    global MEMORY_DIR
    MEMORY_DIR = tempfile.mkdtemp()

    p = remember("Economics", "Why inflation hurts", "Inflation is a hidden tax...",
                 "peter", "01-inflation.mp4", now="2026-07-10 12:00")
    with open(p, encoding="utf-8") as f:
        text = f.read()
    text = text.replace(_MARK, _MARK + "\nMy own note.")  # simulate a hand edit
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)

    remember("  economics ", "The 2008 crash", "Picture a grocery store...",
             "peter, stewie", "02-crash.mp4", now="2026-07-10 12:30")
    with open(p, encoding="utf-8") as f:
        out = f.read()

    assert out.count("# Economics — memory") == 1, "header written more than once"
    assert "My own note." in out, "hand-edited note was clobbered"
    assert "Why inflation hurts" in out and "The 2008 crash" in out, "entry missing"
    assert path_for("ECONOMICS") == p, "slug not stable across casing"
    print("memory self-check OK ->", p)


if __name__ == "__main__":
    _demo()
