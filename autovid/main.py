"""
Usage:
    python main.py --topic "economics" --count 3

For the given topic, generates `count` finished short-form videos in output/.
"""

import argparse
import logging
import os
import re
import sys
import wave

import config
import logging_setup
import script_gen
import tts_gen
import captions
import background
import assemble

log = logging.getLogger(__name__)


def slugify(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower())
    return text.strip("-")[:60]


def wav_duration(wav_path: str) -> float:
    with wave.open(wav_path, "rb") as f:
        frames = f.getnframes()
        rate = f.getframerate()
        return frames / float(rate)


def build_one_video(topic: str, idea_title: str, script_text: str, idx: int):
    slug = f"{idx:02d}-{slugify(idea_title)}"
    os.makedirs(config.WORK_DIR, exist_ok=True)
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)

    wav_path = os.path.join(config.WORK_DIR, f"{slug}.wav")
    ass_path = os.path.join(config.WORK_DIR, f"{slug}.ass")
    bg_path = os.path.join(config.WORK_DIR, f"{slug}_bg.mp4")
    out_path = os.path.join(config.OUTPUT_DIR, f"{slug}.mp4")

    log.info("[%d] '%s' -> synthesizing audio...", idx, idea_title)
    tts_gen.synthesize(script_text, wav_path)

    duration = wav_duration(wav_path)

    log.info("[%d] generating captions...", idx)
    captions.generate_captions(wav_path, ass_path)

    log.info("[%d] generating background (%.1fs)...", idx, duration)
    background.generate_background(duration, bg_path, seed=idx)

    log.info("[%d] assembling final video...", idx)
    assemble.assemble(bg_path, wav_path, ass_path, out_path)

    log.info("[%d] done -> %s", idx, out_path)
    return out_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--topic", required=True, help='Broad topic, e.g. "economics"')
    parser.add_argument("--count", type=int, default=3, help="How many videos to generate")
    args = parser.parse_args()

    logging_setup.configure_logging()

    log.info("Brainstorming %d video ideas for topic: %s", args.count, args.topic)
    try:
        batch = script_gen.generate_batch(args.topic, args.count)
    except Exception:
        log.exception("Failed to generate scripts from Nemotron; aborting.")
        sys.exit(1)

    results = []
    failures = []
    for i, item in enumerate(batch, start=1):
        try:
            path = build_one_video(args.topic, item["title"], item["script"], i)
            results.append(path)
        except Exception:
            log.exception("[%d] Failed to build video for '%s'; skipping.", i, item["title"])
            failures.append(item["title"])

    log.info("All done. Generated %d/%d videos:", len(results), len(batch))
    for r in results:
        log.info(" - %s", r)
    if failures:
        log.warning("%d video(s) failed: %s", len(failures), failures)
        sys.exit(1)


if __name__ == "__main__":
    main()
