# AutoVid — Peter Griffin over Minecraft Parkour

**Describe** the video you want and pick a **topic** category, and it generates a
batch of short-form videos (30–60s each) — Peter Griffin narrating over gameplay
footage:

1. **OpenRouter** (free Nemotron 3 Ultra 550B by default) brainstorms N video
   ideas from your description and writes a 30–60s script for each.
2. **edge-tts** (free, no key) speaks each script in the character's voice (sped
   up for short-form), then **RVC** converts the timbre to that character. RVC is
   required by default (`REQUIRE_RVC`) so every voice is the real character.
3. **Captions** are timed by transcribing the narration with **faster-whisper**
   (real word-level timing), and the generated script fixes any word Whisper
   mis-hears — so timing is accurate *and* the words are always right.
4. **Scene images** relevant to the script (Wikipedia + optional Pexels/Pixabay)
   are overlaid near the top and **change through the video**, one per "scene".
   Wikipedia needs no key, so images work even with zero API keys.
5. **ffmpeg** picks a random clip from `assets/backgrounds/`, crops it to 9:16,
   overlays the character's PNG + scene images, and burns in audio + captions →
   final MP4.

The script step (OpenRouter) needs a key; the default model is free. Stock
images are optional and free with a Pexels/Pixabay key. Everything else runs
locally.

## Already set up

The heavy lifting is done: a Python 3.10 virtualenv (`.venv/`) with edge-tts +
RVC (PyTorch) is installed, and the Peter Griffin voice model is in `assets/`.
You do **not** need to install anything.

## Just add your key and go

1. Put your OpenRouter key in `.env` (the file exists — paste after
   `OPENROUTER_API_KEY=`). Get one at https://openrouter.ai/keys. It's used only
   for the script step, and the default model is **free**.
2. *(Optional)* Scene images come from **Wikipedia** by default (no key needed).
   To also pull free stock photos, add a **Pexels** and/or **Pixabay** key in
   `.env` (`PEXELS_API_KEY=` / `PIXABAY_API_KEY=`) — https://www.pexels.com/api/
   and https://pixabay.com/api/docs/.

### Option A — Dashboard (recommended)

    .\dashboard.ps1

Opens http://localhost:5000 in your browser: browse every video you've made,
create a new one (single narrator or dialogue) from a form, and watch live
progress as it generates. New videos appear automatically when done.

### Option B — Command line

    .\run.ps1 --topic economics --describe "why inflation makes everyone poorer at once" --count 3

`--topic` must be one of the preset categories (economics, history, science,
technology, psychology, health, nature, space, sports, "pop culture" — edit the
`TOPICS` list in `config.py` or set the `TOPICS` env var). `--describe` is the
free-text subject that actually drives the script; if omitted it defaults to the
topic. Finished MP4s land in `output/`, one per sub-angle. Logs go to the console
and `logs/autovid.log`.

That's it. ffmpeg is already on your PATH.

## Background videos

Drop any number of gameplay clips into **`assets/backgrounds/`** — each video
picks one at random and cuts a random segment from it. More clips = more
variety. (Empty folder → falls back to a generated gradient.)

## Characters (on-screen image + voice)

Each character is one entry in **`assets/characters.json`** — the index mapping
a character to its on-screen PNG and its voice:

```json
{
  "peter": {
    "image": "assets/characterPNG/Peter_Griffin.png",
    "base_voice": "en-US-GuyNeural",
    "rvc_model": "assets/peter_griffin.pth",
    "rvc_index": "assets/peter_griffin.index",
    "pitch": 0
  }
}
```

Pick who narrates with `--character`:

    .\run.ps1 --topic space --describe "how black holes bend time" --count 3 --character peter

### Adding a new character

1. Put its cutout PNG (transparent background) in `assets/characterPNG/`.
2. Put its RVC model (`.pth` + optional `.index`) in `assets/`.
3. Add an entry to `assets/characters.json` (copy Peter's, change the paths).
   An RVC model is required by default (`REQUIRE_RVC`); set `REQUIRE_RVC=0` in
   `.env` if you want a character to fall back to its plain edge-tts voice.

That's all — `--character <name>` will use it.

## Multi-character dialogue

Make two (or more) characters banter back and forth in one video with
`--dialogue`:

    .\run.ps1 --topic "pop culture" --describe "whether a hot dog is a sandwich" --dialogue peter,stewie --count 1

The model writes an alternating dialogue, each line is spoken in that
character's voice, and the video shows whoever is currently speaking
(speaker-switching overlay) with captions throughout.

**Delivery:** each line gets a *tone* (excited, sarcastic, deadpan, angry,
whisper, …) that shapes its pitch/rate/volume, and silence is trimmed at each
line's edges so the exchange flows instead of sounding choppy. Tune the tone
presets in `TONE_PROSODY` in [tts_gen.py](tts_gen.py).

## Length & pacing

- **30–60s target:** scripts/dialogue aim to land between `MIN_SECONDS` (30) and
  `MAX_SECONDS` (60); assembly hard-caps the output at `MAX_SECONDS` as a safety
  net. Change either in `.env`.
- **Speed:** voice is sped up via `TTS_RATE` (default `+25%`). Change it in
  `.env` (e.g. `TTS_RATE=+40%` faster, `+10%` calmer).

## Scene images (Wikipedia / Pexels / Pixabay)

Each video shows relevant images near the top that **change through the runtime** —
the script step picks `IMAGE_COUNT` (default 4) ordered visual keywords, and one
image per keyword is fetched and shown for its slice of the video. Sources are
tried in the `IMAGE_SOURCES` order (default `pexels,pixabay,wikipedia`):

- **Wikipedia** — lead image of the best-matching article. **No key**, always on,
  and great for named people/places/things. This means images work even with
  **zero API keys**.
- **Pexels / Pixabay** — free stock photos; add `PEXELS_API_KEY` / `PIXABAY_API_KEY`
  to `.env` to enable. Reorder to taste, e.g. `IMAGE_SOURCES=wikipedia,pexels`.

`IMAGE_COUNT=1` restores a single image. A cross-run **rate-limit ticker**
(`ratelimit.py`, `.api_usage.json`) keeps calls under the free tiers — **Pexels**
200/hour + 20,000/month, **Pixabay** 100/60s, **Wikipedia** self-limited 100/60s.
Over the limit → that image is skipped, the video still builds. Geometry knobs:
`IMAGE_WIDTH_FRAC` (0.9), `IMAGE_MARGIN_TOP` (120).

## GPU

**RVC voice conversion runs on the GPU** (`RVC_DEVICE=cuda:0`, sub-second per line
on the RTX 4060). It auto-falls-back to CPU if CUDA is unavailable, so it's safe on
GPU-less machines too. Captions run **faster-whisper** (`base.en`, CPU int8) —
downloaded automatically on first run. If you rebuild the venv from
`requirements.txt` (CPU torch), restore the CUDA build:

    uv pip install --python .venv/Scripts/python.exe torch==2.13.0 torchaudio==2.11.0 \
      --index-url https://download.pytorch.org/whl/cu126 \
      --reinstall-package torch --reinstall-package torchaudio

### Video encoding — CPU (NVENC needs a newer driver)

Video encoding uses **CPU (libx264)** — set in `.env`. GPU encoding (`h264_nvenc`)
needs **Nvidia driver ≥ 610** and this machine is on **595.95**, so it just fails
and falls back to libx264 anyway. `.env` ships as `VIDEO_ENCODER=libx264` to skip
the doomed GPU attempt; after a driver update, switch it back to `h264_nvenc`.
`ffmpeg_util` also remembers a failed encoder and won't re-probe it for the rest
of a run.

## Tuning Peter's voice

If he sounds too high/low, set `RVC_PITCH` in `.env` (semitones, e.g. `-2`).

## Notes

- **Verify without a key at all:** `.\.venv\Scripts\python.exe test_pipeline.py`
  runs TTS → captions → background → assembly on a test sentence. Every stage is
  local/free, so no OpenRouter key is needed for this check (it does download the
  faster-whisper model on first run and, with `REQUIRE_RVC` on, needs the
  character's `.pth`).
- **Free model, real limits:** OpenRouter free models are rate-limited (a few
  req/min, limited/day). Fine for a handful of videos; set `OPENAI_CHAT_MODEL`
  to a paid model in `.env` if you hit the cap.
- **CI:** `.github/workflows/generate.yml` runs daily and uploads MP4s as an
  artifact. It falls back to the gradient background unless you make `assets/`
  available to the workflow (too large to commit — host + download in a step);
  note that with `REQUIRE_RVC` on, a run without the `.pth` models will error
  rather than use the base voice — set `REQUIRE_RVC=0` for a keyless CI smoke run.
