"""
Usage:
    python main.py --topic "economics" --count 3
    python main.py --topic "hot dogs" --dialogue peter,stewie   # multi-character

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
import characters
import catalog
import memory
import images

log = logging.getLogger(__name__)


def top_image_overlays(slug: str, duration: float, scenes: list, script_text: str) -> list:
    """Fetch an image per scene and time each to where its cue appears in the
    script, so images come on when the narration calls for them. `scenes` is a
    list of {"query", "cue"}. Empty list if none could be fetched (no sources /
    no results / offline)."""
    prefix = os.path.join(config.WORK_DIR, f"{slug}_top")
    kept = []
    for i, sc in enumerate(scenes):
        query = (sc.get("query") or "").strip()
        if not query:
            continue
        path = f"{prefix}_{i}.jpg"
        if images.fetch([query], path):
            kept.append({"path": path, "cue": sc.get("cue", "")})
    if not kept:
        return []
    pos = f"(W-w)/2:{config.IMAGE_MARGIN_TOP}"
    windows = images.cue_windows(script_text, duration, [k["cue"] for k in kept])
    return [{"image": k["path"], "pos": pos, "width_frac": config.IMAGE_WIDTH_FRAC,
             "start": s, "end": e} for k, (s, e) in zip(kept, windows)]


def slugify(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower())
    return text.strip("-")[:60]


def wav_duration(wav_path: str) -> float:
    with wave.open(wav_path, "rb") as f:
        frames = f.getnframes()
        rate = f.getframerate()
        return frames / float(rate)


def build_one_video(topic: str, describe: str, idea_title: str, script_text: str, idx: int, character: dict):
    slug = f"{idx:02d}-{slugify(idea_title)}"
    os.makedirs(config.WORK_DIR, exist_ok=True)
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)

    wav_path = os.path.join(config.WORK_DIR, f"{slug}.wav")
    ass_path = os.path.join(config.WORK_DIR, f"{slug}.ass")
    bg_path = os.path.join(config.WORK_DIR, f"{slug}_bg.mp4")
    out_path = os.path.join(config.OUTPUT_DIR, f"{slug}.mp4")

    log.info("[%d] '%s' -> synthesizing audio as %s...", idx, idea_title, character["name"])
    tts_gen.synthesize(script_text, wav_path, character)

    duration = wav_duration(wav_path)

    log.info("[%d] generating captions (whisper)...", idx)
    captions.from_audio(wav_path, script_text, duration, ass_path)

    log.info("[%d] generating background (%.1fs)...", idx, duration)
    background.generate_background(duration, bg_path, seed=idx)

    log.info("[%d] choosing scene images...", idx)
    scenes = script_gen.visual_keywords(describe, idea_title, script_text,
                                        config.image_cap_for(duration)) \
        or [{"query": idea_title, "cue": ""}, {"query": describe, "cue": ""}]
    tops = top_image_overlays(slug, duration, scenes, script_text)

    log.info("[%d] assembling final video (%d scene image(s))...", idx, len(tops))
    overlays = tops + [{"image": character.get("image")}]
    assemble.assemble(bg_path, wav_path, ass_path, out_path, overlays=overlays)

    fname = os.path.basename(out_path)
    catalog.record(fname, topic)
    memory.remember(topic, idea_title, script_text, character["name"], fname)
    log.info("[%d] done -> %s", idx, out_path)
    return out_path


def build_dialogue_video(topic: str, describe: str, idx: int, speakers: list):
    slug = f"{idx:02d}-dialogue-{slugify(describe)}"
    os.makedirs(config.WORK_DIR, exist_ok=True)
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)

    wav_path = os.path.join(config.WORK_DIR, f"{slug}.wav")
    ass_path = os.path.join(config.WORK_DIR, f"{slug}.ass")
    bg_path = os.path.join(config.WORK_DIR, f"{slug}_bg.mp4")
    out_path = os.path.join(config.OUTPUT_DIR, f"{slug}.mp4")

    log.info("[%d] writing dialogue (%s)...", idx, ", ".join(speakers))
    turns = script_gen.generate_dialogue(describe, speakers, config.MAX_SECONDS)

    log.info("[%d] synthesizing %d lines...", idx, len(turns))
    segments = tts_gen.synthesize_dialogue(turns, wav_path, characters.get)

    duration = min(wav_duration(wav_path), config.MAX_SECONDS)

    log.info("[%d] generating captions (whisper)...", idx)
    # Whisper times the concatenated dialogue wav; the joined lines are the
    # script backup for any mis-heard word.
    full_script = " ".join(t["line"] for t in turns)
    captions.from_audio(wav_path, full_script, duration, ass_path)

    log.info("[%d] generating background (%.1fs)...", idx, duration)
    background.generate_background(duration, bg_path, seed=idx)

    log.info("[%d] choosing scene images...", idx)
    scenes = script_gen.visual_keywords(describe, "a conversation", full_script,
                                        config.image_cap_for(duration)) \
        or [{"query": describe, "cue": ""}]
    tops = top_image_overlays(slug, duration, scenes, full_script)

    log.info("[%d] assembling final video (%d scene image(s), speaker overlays)...", idx, len(tops))
    overlays = tops + segments
    assemble.assemble(bg_path, wav_path, ass_path, out_path, overlays=overlays)

    fname = os.path.basename(out_path)
    catalog.record(fname, topic)
    body = "\n".join(f"**{t['speaker']}** ({t.get('tone', 'neutral')}): {t['line']}" for t in turns)
    memory.remember(topic, f"Dialogue ({', '.join(speakers)})", body, ", ".join(speakers), fname)
    log.info("[%d] done -> %s", idx, out_path)
    return out_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--topic", required=True, metavar="TOPIC",
                        help="Topic category to file the video under. Presets: "
                             + ", ".join(config.TOPICS)
                             + " -- or pass any new topic to create it.")
    parser.add_argument("--describe", default=None,
                        help='Describe the video you want (free text), e.g. '
                             '"why medieval siege weapons worked". For dialogue you '
                             'can also say how the characters interact, e.g. "peter '
                             'leads and the others chime in". Defaults to the topic.')
    parser.add_argument("--count", type=int, default=3, help="How many videos to generate")
    parser.add_argument("--character", default=config.DEFAULT_CHARACTER,
                        help="Which character narrates (see assets/characters.json)")
    parser.add_argument("--dialogue", default=None,
                        help='Comma-separated characters for a back-and-forth video, '
                             'e.g. "peter,stewie"')
    args = parser.parse_args()

    logging_setup.configure_logging()

    # Free-text description drives the script; topic is just the category.
    describe = (args.describe or "").strip() or args.topic

    results, failures = [], []

    if args.dialogue:
        speakers = [s.strip().lower() for s in args.dialogue.split(",") if s.strip()]
        for name in speakers:  # validate up front
            characters.get(name)
        log.info("Dialogue mode: %s (topic: %s)", ", ".join(speakers), args.topic)
        for i in range(1, args.count + 1):
            try:
                results.append(build_dialogue_video(args.topic, describe, i, speakers))
            except Exception:
                log.exception("[%d] Failed to build dialogue video; skipping.", i)
                failures.append(f"dialogue #{i}")
    else:
        character = characters.get(args.character)
        log.info("Narrator: %s", character["name"])
        log.info("Brainstorming %d video ideas (topic: %s) for: %s", args.count, args.topic, describe)
        try:
            batch = script_gen.generate_batch(describe, args.count)
        except Exception:
            log.exception("Failed to generate scripts; aborting.")
            sys.exit(1)
        for i, item in enumerate(batch, start=1):
            try:
                results.append(build_one_video(args.topic, describe, item["title"], item["script"], i, character))
            except Exception:
                log.exception("[%d] Failed to build video for '%s'; skipping.", i, item["title"])
                failures.append(item["title"])

    log.info("All done. Generated %d video(s):", len(results))
    for r in results:
        log.info(" - %s", r)
    if failures:
        log.warning("%d video(s) failed: %s", len(failures), failures)
        sys.exit(1)


if __name__ == "__main__":
    main()
