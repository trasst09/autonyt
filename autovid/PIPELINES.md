# AutoVid Pipelines

How the main processes work, end to end. Each section names the files involved, the
inputs and outputs, and where the tunable knobs live (`config.py`).

AutoVid turns a free-text **description** (filed under a preset **topic** category)
into finished vertical short-form videos (~45–50s, up to 75) in `output/`. The script step
uses a hosted LLM (OpenRouter) and scene-image lookup uses Wikipedia/Openverse
(free, keyless) plus Pexels/Pixabay/Unsplash (free keys, optional); everything
else — voice, captions, background, assembly — runs locally and free.

---

## 0. The two entry points

| Entry point | What it drives | Notes |
|---|---|---|
| **`main.py`** (CLI) | The full generation pipeline | `python main.py --topic economics --describe "why inflation hurts" --count 3 [--character peter \| --dialogue peter,stewie]` |
| **`dashboard.py`** (web UI) | Two pages — **`/create`** (form + live per-video step tracker) and **`/`** Library (browse/tag/categorize past videos, topic memory) | `.\dashboard.ps1` → http://localhost:5000 |

The dashboard never re-implements generation — it builds a `main.py` command and runs
it as a subprocess ([dashboard.py:99](dashboard.py) `generate()`), streaming the log
back to the browser. So the two modes always produce identical output.

The Create form also has **Talking speed** and **Video length** sliders. Both map straight to
env vars `config.py` already reads (`TTS_RATE`, `MIN_SECONDS`/`MAX_SECONDS`) — `generate()`
clamps them (speed -40%..+100%, length 20..90s, `MAX_SECONDS = length + 30`) and passes them as
`env_overrides` to the `main.py` subprocess's environment ([dashboard.py](dashboard.py)
`_run_job`), so no CLI flags or config plumbing were needed for this. Only that one generation
run is affected; the `.env` defaults are untouched.

There are two generation modes, chosen by whether `--dialogue` is present:

- **Single narrator** — one character reads an LLM-written script. `build_one_video()` ([main.py:40](main.py)).
- **Dialogue** — 2+ characters trade lines, each in their own voice, with the on-screen
  character switching to whoever is speaking. `build_dialogue_video()` ([main.py:69](main.py)).

---

## 1. Script generation (`script_gen.py`)

**Input:** a free-text **describe** string (+ count, or speaker list). The **topic** is a
preset category (`config.TOPICS`) used only for filing/memory — the script is written from
`describe` (which defaults to the topic if omitted). **Output:** narration text, or a list
of dialogue turns.

The only step that calls the LLM. Uses an OpenAI-compatible client pointed at
OpenRouter ([config.py](config.py) `get_client()`); model set by `OPENAI_CHAT_MODEL`.

**Single-narrator batch** — `generate_batch(describe, count)`:
1. `brainstorm_ideas(describe, count)` — asks the model for `count` distinct sub-angles as a
   JSON array of hook-worthy titles.
2. `write_script(describe, title)` — writes a spoken script per idea sized for the target
   length. It aims for the **sweet spot ~`MIN_SECONDS`..`MIN_SECONDS+5`** (default 45–50s),
   may run up to `MAX_SECONDS`, and uses `WORDS_PER_SECOND` (default 3.0, a calibration knob
   tracking `TTS_RATE`) to turn seconds into a word budget. Hook first, punchy takeaway last.
   Small/free models often ignore that word-count target and default to a habitual ~90-word
   answer regardless (which is exactly 30s at the default rate) — so the word count is checked
   after the fact, and if it's under the floor, a follow-up prompt asks the model to expand the
   *same* script (up to 2 tries) instead of silently shipping an under-length video.

**Dialogue** — `generate_dialogue(describe, speakers, max_seconds)` returns
`[{"speaker", "line", "tone"}, ...]`, using the same `WORDS_PER_SECOND` word budget and the same
expand-if-short enforcement (summed across all lines). Each line carries a **tone** (`excited`,
`sarcastic`, `deadpan`, …) that later shapes delivery — see §2.

**Scene keywords** — `visual_keywords(describe, subject, script_text, max_n)` asks the model to
find its *own* scenes *in order*: as many moments as the narration's visual focus actually
changes, PLUS one for every specific named subject mentioned (a named person, place, event,
object, or statistic) even without a broader topic shift -- it's told to err toward more images
rather than fewer. Each is `{"query", "cue"}` (`query` a concrete image search keyword, `cue` a
short exact quote marking **where** that image should appear), up to `max_n` as a sanity ceiling
only — the model decides the real count, not a forced target, so §5 brings a new image on
exactly when the script moves to something new. Best-effort: returns `[]` on any failure and the
caller falls back to the description/title (no cue → even spacing).

**Robustness** (worth knowing because hosted LLMs are flaky):
- All calls retry with exponential backoff on network/rate-limit/5xx errors
  ([script_gen.py:70](script_gen.py) `_retry_llm_call`).
- Models love wrapping JSON in markdown fences or commentary. `_extract_json_array()`
  strips that; if parsing still fails, a **repair prompt** feeds the bad output back and
  asks the model to fix it before giving up.
- Dialogue turns are validated against the allowed speaker set — an unknown speaker name
  fails the parse and triggers the repair path.

**Knobs:** `CHAT_MODEL`, `OPENAI_BASE_URL`, `OPENROUTER_API_KEY` (required — set in `.env`).

---

## 2. Voice / TTS (`tts_gen.py`)

**Input:** text + a character dict + optional tone. **Output:** a mono `.wav`.

Two stages, both free:

1. **edge-tts** (Microsoft's free online TTS, no key) speaks the text in the character's
   `base_voice`, sped up by `TTS_RATE`. Tone maps to prosody deltas — rate/pitch/volume —
   via `TONE_PROSODY` ([tts_gen.py:27](tts_gen.py)). Produces an mp3, converted to wav with ffmpeg.
2. **RVC voice conversion** — if the character has an `rvc_model`, the timbre is converted
   to that trained voice ([tts_gen.py:136](tts_gen.py) `_rvc_convert`). This is the heavy
   part (pulls PyTorch; first use per model loads several seconds, then cached).

**RVC is required by default:** with `REQUIRE_RVC` on (the default), a missing model or a
failed conversion is a **hard error** — so every voice is guaranteed to be the trained
character, never a silent drop to the plain edge-tts voice ([tts_gen.py](tts_gen.py)
`synthesize`). Set `REQUIRE_RVC=0` in `.env` to allow the base-voice fallback (handy for a
brand-new character that doesn't have a `.pth` yet, or a keyless smoke run).

Finally silence is trimmed off both ends so concatenated dialogue lines flow
([tts_gen.py:59](tts_gen.py)).

**Dialogue** — `synthesize_dialogue()` synthesizes each turn separately, concatenates them
into one wav, and returns **timed segments** `[{"speaker", "image", "start", "end"}]` so
assembly knows which face to show when.

**Knobs:** `BASE_TTS_VOICE`, `TTS_RATE`, `RVC_DEVICE` (`cuda:0` default — sub-second per line on
a GPU; `tts_gen._resolve_device()` auto-falls back to CPU when CUDA is unavailable, so it's
safe on GPU-less machines. `cpu:0` forces CPU but is much slower).

---

## 3. Captions (`captions.py`)

**Input:** the narration `.wav` + the generated script text. **Output:** a styled `.ass`
subtitle file, one big bold word per event.

`from_audio(wav_path, script_text, duration, ass_path)` transcribes the audio with
**faster-whisper** (`base.en`, CPU int8, downloaded on first run) for real word-level
timestamps, then **reconciles** the transcript against the script so the words are always
right *and* the timing is real:

- `transcribe_words()` returns Whisper's `[{word, start, end}]`.
- `_reconcile()` aligns Whisper's words to the script with `difflib` and, per opcode:
  **equal** → trust Whisper (word + timing); **replace** → Whisper mis-heard, so keep its
  timing span but use the script's word(s); **delete** → Whisper invented a word not in the
  script → drop it; **insert** → Whisper missed a script word → slot it into the gap. This is
  the "script as backup for a nonsensical word" behaviour.
- Fallback: if Whisper returns nothing (or isn't available), `_distribute()` spreads the
  script text across `[0, duration]` — the run never breaks over captions. `from_script()`
  exposes this pure-script path for callers without audio.

Dialogue captions come from the same `from_audio` call on the concatenated dialogue wav, with
the joined turn lines as the script backup — Whisper's real timing tracks the speaker
switches on its own.

**Knobs:** none required; the model id is fixed in `_get_model()`.

---

## 4. Background (`background.py`)

**Input:** a duration. **Output:** a silent, vertical 9:16 `.mp4` clip of that length.

Picks a random gameplay clip from `BACKGROUND_DIR` (seeded by video index so each video in
a batch differs), cuts a segment of the needed length starting at a random offset, scales+
center-crops it to 1080×1920, and strips audio ([background.py:71](background.py)).

If the folder is empty/missing, it falls back to a **procedural ffmpeg gradient** so the
pipeline still runs with zero assets ([background.py:100](background.py)).

**Knobs:** `BACKGROUND_DIR` (drop more `.mp4`s in for variety), `VIDEO_WIDTH/HEIGHT`, `FPS`.

---

## 5. Assembly (`assemble.py`)

**Input:** background + narration wav + `.ass` captions + character overlays.
**Output:** the final `output/NN-slug.mp4`.

One ffmpeg call layers: background → overlays → burned-in captions → narration audio. Each
overlay is a dict that carries its own geometry and optional time window, so the same code
handles both the bottom character and the top scene images:

- `width_frac` → scaled to that fraction of the frame width (default `CHARACTER_WIDTH_FRAC`).
- `pos` → ffmpeg overlay position (default bottom-center; scene images pass a top-center pos).
- `start`/`end` → gated with `enable='between(t,start,end)'`; omit for always-visible.

So: the **character** is one bottom-center overlay (dialogue uses one per speaker, each gated
to its `[start, end]` so the face switches to the current speaker), and the **scene images**
(§ below) are top-center overlays, each gated to its window so they change through the video.
Overlays whose image file doesn't exist are silently dropped ([assemble.py](assemble.py)), so
a missing file won't crash the render. Output is hard-capped at `MAX_SECONDS`. Encoding uses
libx264 by default, with optional NVENC that auto-falls back to CPU if the GPU path fails
([config.py](config.py), `ffmpeg_util.run_encode`).

**Knobs:** `CHARACTER_WIDTH_FRAC`, `CHARACTER_MARGIN`, `VIDEO_ENCODER`, `MAX_SECONDS`.

### Scene images (`images.py`) & rate limiting (`ratelimit.py`)

Relevant images are overlaid near the top and **appear when the script calls for them** (see
timing below). The count/timing is decided by §1's `visual_keywords()`, not a fixed interval;
`config.image_cap_for(duration)` ≈ one image every `SECONDS_PER_IMAGE` (default 2) is passed
in only as a sanity ceiling (a 60s video caps at ~30), the model can and does return fewer. For
each scene, `top_image_overlays()` downloads one image from the first source that hits, trying
sources in `IMAGE_SOURCES` order (default `wikipedia,commons,openverse,pexels,pixabay,unsplash`):

- **wikipedia** — `generator=search` + `pageimages` returns the lead image of the best-matching
  article; **no key**, unlimited, so images work with zero API keys and it nails named entities.
  Prefers the rasterized thumbnail (SVG originals are skipped — ffmpeg can't read them).
- **commons** — Wikimedia Commons' own `generator=search` over the File: namespace, returning
  `imageinfo.thumburl`; **no key**. Broader than `wikipedia` since it's not limited to one
  article's lead image — anything with a Commons category/gallery is reachable.
- **openverse** — openverse.org's CC-licensed image search; **no key**, and itself an aggregator
  over Flickr, Wikimedia Commons, museums, and more, so it broadens the pool beyond any one site.
  All three keyless sources are **first by default**, so most images come from them and the
  rate-limited stock APIs are only a fallback.
- **pexels / pixabay / unsplash** — free stock photos, need an API key, used as a fallback. A
  browser User-Agent is sent to avoid the CDNs' 403s.

Downloads are guarded by `_looks_like_raster()`, which drops SVG/HTML (e.g. an error page) so a
bad input can never fail the whole assemble — it's just skipped. `cue_windows()` times each
kept image to where its cue phrase appears in the script (the first image opens the video); each
then holds for `IMAGE_HOLD_SECONDS` (default 5s) and goes back OFF screen — a blank gap — before
the next one's window starts, unless that next cue arrives sooner, in which case this one is cut
off right there instead (no overlap, no contiguous coverage of the whole video). A missing cue
falls back to even spacing. `main.top_image_overlays()` turns each kept scene into a top-center
overlay with a `[start, end]`. No sources / no results / offline → no images, video still builds.

Every source request first passes `ratelimit.allow(source)`, a **cross-run ticker**
(`.api_usage.json`) that records call timestamps and refuses a call once any limit is hit —
**Pexels** 200/hour + 20,000/month, **Pixabay** 100/60s, **Unsplash** 50/hour, **Wikipedia**,
**Commons**, and **Openverse** self-limited 100/60s. Over the limit → that image is skipped,
not an error.

**Knobs:** `IMAGE_SOURCES`, `SECONDS_PER_IMAGE`, `IMAGE_HOLD_SECONDS`, `IMAGE_WIDTH_FRAC`,
`IMAGE_MARGIN_TOP`, `PEXELS_API_KEY`, `PIXABAY_API_KEY`, `UNSPLASH_API_KEY`.

---

## 6. Character creation

A character is one entry in **`assets/characters.json`** plus its asset files. That's the
whole model — no code changes needed to add one.

### Anatomy of a character

```json
"trump": {
  "image": "assets/characterPNG/donaldtrump.png",  // shown on screen (PNG, ideally transparent)
  "base_voice": "en-US-GuyNeural",                  // edge-tts voice it speaks in
  "rvc_model": "assets/trump.pth",                  // OPTIONAL trained voice
  "rvc_index": "assets/trump.index",                // OPTIONAL, pairs with the .pth
  "pitch": 0                                         // RVC pitch shift in semitones
}
```

- **`image`** and **`base_voice`** are the only truly required fields. With just these, the
  character speaks in the base edge-tts voice (see §2 fallback).
- **`rvc_model` + `rvc_index`** upgrade it to a trained timbre. Omit them and the character
  still works — it just sounds like the base voice until you add them.
- `characters.py` loads and caches this file; `get(name)` raises a clear error listing known
  characters if you reference a missing one ([characters.py:27](characters.py)).

### Two ways to create one

**A. Dashboard form** (`+ New character`, no RVC) — for a quick character on a stock voice.
`POST /character` ([dashboard.py](dashboard.py) `add_character()`):
1. Validates: name is a single alphanumeric word, unused; `base_voice` non-empty; a PNG is uploaded.
2. Saves the image to `assets/characterPNG/<name>.<ext>`.
3. Calls `characters.add(name, base_voice, image, pitch)`, which appends the entry to
   `characters.json` ([characters.py:42](characters.py)) — **no RVC**, so it speaks in the
   base voice.

This is the intended flow for "give me a character that talks with voice X and looks like
this picture." To later give it a trained voice, drop in a `.pth`/`.index` and add those two
keys to its JSON entry.

**B. Adding a full RVC voice** (what the Kirk / Trump / Meg models are) — the timbre models
ship as HuggingFace zips containing a `.pth` and an `.index`. The steps:
1. Download and unzip the model.
2. Copy the `.pth` and `.index` into `assets/` with clean names (e.g. `trump.pth`, `trump.index`).
3. Place the character's PNG in `assets/characterPNG/`.
4. Add the full entry (all five keys) to `characters.json`.
5. Restart the dashboard — **the character list is cached at startup** ([characters.py:19](characters.py)),
   so new entries only appear after a restart.

**Base-voice guidance:** RVC converts *timbre*, but edge-tts still speaks first, so pick a
base voice of the right gender/accent (male US → `en-US-GuyNeural`, female US →
`en-US-AriaNeural`, British → `en-GB-RyanNeural`). If a converted voice sounds off, adjust
`base_voice` or nudge `pitch`. First generation with a new model is slow (loads once, then
cached per process).

### Gaps / where this could improve

- The dashboard form only creates **base-voice** characters — it can't ingest an RVC zip.
  Adding an RVC voice is still a manual file-drop + JSON edit + restart.
- There's **no edit or delete** in the UI — changing a voice or removing a character means
  editing `characters.json` by hand.
- New characters require a **restart** to show up (cache isn't invalidated on write for the
  running server; `characters.add()` does update the in-process cache, but the dashboard
  process that shelled out is separate).

---

## 7. Organization: topics, categories & the topics-done log

Two complementary layers, both stored as sidecars in `output/` — the `.mp4` files are never
renamed or touched. Managed by **`catalog.py`** (topic) and the tag helpers in
`dashboard.py` (tags).

### Topic / category (the primary organizer) — `catalog.py`

Every video belongs to one **topic** (= the `--topic` category it was generated under, now a
preset choice from `config.TOPICS`), which groups videos into sets — economics, history,
science… The free-text `--describe` is *not* the topic; it's the video's subject and drives
the script (§1), while the topic is purely the filing category.

- **`output/categories.json`** maps `filename → topic`. Written **automatically at generation
  time**: `main.py` calls `catalog.record()` as each video finishes ([main.py:65](main.py),
  [main.py:96](main.py)), so every new video is filed under its topic with no manual step.
- Topics are normalized (`catalog.norm()` — trimmed, whitespace-collapsed, lowercased) so
  "Medieval History" and "medieval  history" are the same set.
- The dashboard **groups the video grid into per-topic sections** (`_group_by_category`),
  Uncategorized last. You can re-file any video via its topic input → `POST /category
  {file, category}` → `catalog.set_category()`. Re-filing does *not* stamp the done-log
  (it isn't a new run).

### Topics-done log — `output/topics_log.json`

A persistent record of `topic → last-generated datetime`, stamped by `catalog.record()` on
every generation. Because it's separate from `categories.json`, **it survives deleting the
videos** — so it answers "which topics have I already covered?" even after cleanup. The
dashboard's **"Topics done"** panel unions this log with the topics currently in use and
shows, per topic, the live video count + last-generated date; clicking one filters to that
set ([dashboard.py](dashboard.py) `_topics_done`).

### Per-topic memory — `memory.py` → `output/memory/<slug>.md`

Each topic also gets a **markdown memory file** — a shared, human-readable record of everything
made under that topic: per video, the date, angle/title, character(s), source file, and the
**full script or dialogue text**. `main.py` calls `memory.remember()` as each video finishes
([main.py:66](main.py), [main.py:99](main.py)), so the memory grows automatically.

- The top of each file is a **free notes area you can edit**; entries are only ever *appended*
  below a marker line, so hand-written notes are never overwritten ([memory.py:38](memory.py)).
- The dashboard links each topic section to `GET /memory/<topic>`, which serves the raw markdown.
- Purpose: a running memory of covered angles (and a ready context blob to feed back into
  `script_gen`'s brainstorm so future videos in a topic don't repeat earlier ones — not wired
  in yet, but that's the intended next use).

### Tags (secondary, free-form) — `output/tags.json`

Cross-cutting labels orthogonal to topic (e.g. "funny", "reup"), `filename → [tags]`. Set via
`POST /tags {file, tags[]}` (lowercased, de-duped; empty clears). Shown as chips + a per-card
input.

**Gaps:** no rename/merge of a topic or tag across all videos; existing pre-feature videos
start Uncategorized until you assign them (only videos made *after* this change auto-file);
the dashboard must be restarted to reflect changes made by a separate `main.py` CLI run.

---

## 8. Job runner & live progress (dashboard)

Generation is **one job at a time** (`JOB` dict + lock, [dashboard.py:29](dashboard.py)) —
generation is sequential and CPU-bound, so there's no queue.

- `POST /generate` validates the form, builds the `main.py` command, and runs it in a
  background thread. A second request while one is running returns `409`.
- The thread streams stdout, keeping only our own pipeline log lines (filtered by `_KEEP`)
  and dropping RVC/fairseq/httpx noise.
- The browser polls `GET /status`, which returns a **structured per-video progress model**:
  `generate()` stashes the request (`count`, `mode`, `topic`, `describe`) in `JOB["meta"]`, and
  `_parse_progress()` scans the log for each `[i]` line to compute how far each video has
  advanced through the five steps (Script → Voice → Captions → Background → Assemble). The
  Create page renders one step-tracker row per requested video, so a batch of 4 shows all
  four progressing in parallel-looking rows (they actually run sequentially).
- The Create page shows a "✓ Done → Library" link on success (no auto-reload); the Library
  page is a separate route, so finishing a job never triggers a reload loop.

**Gotcha:** `JOB` is in-process memory. Edits to `dashboard.py` (and new characters) require
**restarting the server** to take effect — Flask serves the page template and character list
from the loaded process.

---

## Data flow at a glance

```
describe  ──> script_gen (LLM) ──> text / dialogue turns
(topic = category)   │        └──> visual_keywords ──> images (Wikipedia/Commons/Openverse/Pexels/Pixabay/Unsplash) ──> imgs ─┐
                     ▼                                     (ratelimit ticker)                  │
             tts_gen (edge-tts ─▶ RVC) ──> narration.wav ──────────────────────────────────┐  │
                     │                          │                                           │  │
                     │                          └──> captions (whisper + script) ──> .ass ──┤  │
                     │                                                                       │  │
   video index ──> background (gameplay/gradient) ──> bg.mp4 ──────────────────────────────┤  │
                                                                                            ▼  ▼
                                     character image(s) ────────────────────────> assemble (ffmpeg)
                                                                                            │
                                                                                            ▼
                                                                                  output/NN-slug.mp4
```

Intermediate artifacts land in `work/`; finished videos in `output/`.
