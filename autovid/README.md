# AutoVid — Peter Griffin over Minecraft Parkour

Give it a topic ("economics", "space", "psychology") and it generates a batch of
short-form videos — Peter Griffin narrating over gameplay footage:

1. **OpenRouter** (free Nemotron 3 Ultra 550B by default) brainstorms N video
   ideas for the topic and writes a script.
2. **edge-tts** (free, no key) speaks each script in the character's voice (sped
   up for short-form), then **RVC** converts the timbre to that character.
3. **Captions** are built directly from the script text (no transcription), timed
   across the audio so each word lands on screen as it's spoken.
4. **ffmpeg** picks a random clip from `assets/backgrounds/`, crops it to 9:16,
   overlays the character's PNG, and burns in audio + captions → final MP4.

The **only** paid/keyed step is the script (OpenRouter) — and the default model
is free. Everything else runs locally.

## Already set up

The heavy lifting is done: a Python 3.10 virtualenv (`.venv/`) with edge-tts +
RVC (PyTorch) is installed, and the Peter Griffin voice model is in `assets/`.
You do **not** need to install anything.

## Just add your key and go

1. Put your OpenRouter key in `.env` (the file exists — paste after
   `OPENROUTER_API_KEY=`). Get one at https://openrouter.ai/keys. It's used only
   for the script step, and the default model is **free**.

### Option A — Dashboard (recommended)

    .\dashboard.ps1

Opens http://localhost:5000 in your browser: browse every video you've made,
create a new one (single narrator or dialogue) from a form, and watch live
progress as it generates. New videos appear automatically when done.

### Option B — Command line

    .\run.ps1 --topic "economics" --count 3

Finished MP4s land in `output/`, one per sub-angle. Logs go to the console and
`logs/autovid.log`.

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

    .\run.ps1 --topic "space" --count 3 --character peter

### Adding a new character

1. Put its cutout PNG (transparent background) in `assets/characterPNG/`.
2. Put its RVC model (`.pth` + optional `.index`) in `assets/`.
3. Add an entry to `assets/characters.json` (copy Peter's, change the paths).
   No `base_voice`/`rvc_model`? It just uses the default edge-tts voice.

That's all — `--character <name>` will use it.

## Multi-character dialogue

Make two (or more) characters banter back and forth in one video with
`--dialogue`:

    .\run.ps1 --topic "whether a hot dog is a sandwich" --dialogue peter,stewie --count 1

The model writes an alternating dialogue, each line is spoken in that
character's voice, and the video shows whoever is currently speaking
(speaker-switching overlay) with captions throughout.

**Delivery:** each line gets a *tone* (excited, sarcastic, deadpan, angry,
whisper, …) that shapes its pitch/rate/volume, and silence is trimmed at each
line's edges so the exchange flows instead of sounding choppy. Tune the tone
presets in `TONE_PROSODY` in [tts_gen.py](tts_gen.py).

## Length cap & pacing

- **60-second cap:** scripts/dialogue target under 60s, and assembly hard-caps
  the output at `MAX_SECONDS` (default 60) as a safety net. Change it in `.env`.
- **Speed:** voice is sped up via `TTS_RATE` (default `+25%`). Change it in
  `.env` (e.g. `TTS_RATE=+40%` faster, `+10%` calmer).

## GPU

**RVC voice conversion runs on the GPU** (`RVC_DEVICE=cuda:0`, sub-second per line
on the RTX 4060). It auto-falls-back to CPU if CUDA is unavailable, so it's safe on
GPU-less machines too. Captions need no model at all (they're built from the script
text). If you rebuild the venv from `requirements.txt` (CPU torch), restore the
CUDA build:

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
  local/free, so no key is needed for this check.
- **Free model, real limits:** OpenRouter free models are rate-limited (a few
  req/min, limited/day). Fine for a handful of videos; set `OPENAI_CHAT_MODEL`
  to a paid model in `.env` if you hit the cap.
- **CI:** `.github/workflows/generate.yml` runs daily and uploads MP4s as an
  artifact. It falls back to the gradient/base voice unless you make `assets/`
  available to the workflow (too large to commit — host + download in a step).
