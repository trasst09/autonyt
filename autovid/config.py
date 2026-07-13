"""
Central config.

Secrets (API key) are loaded from environment variables / a local .env file
via python-dotenv -- never hardcode them here or commit them.

Copy .env.example to .env and fill in OPENROUTER_API_KEY before running main.py.
The script step uses OpenRouter (OpenAI-compatible); TTS, captions, and video
are all local/free.
"""

import os

from dotenv import load_dotenv

load_dotenv()  # reads a local .env file if present; no-op if it doesn't exist

# --- OpenRouter (OpenAI-compatible chat endpoint) ---
# Secret: must come from the environment (.env or a real env var).
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://openrouter.ai/api/v1")

# Free model on OpenRouter, good at short script writing + JSON. Override with
# OPENAI_CHAT_MODEL (e.g. a paid model, or another :free one) if you like.
CHAT_MODEL = os.environ.get("OPENAI_CHAT_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")

# Captions are timed by transcribing the narration with faster-whisper
# ('base.en', CPU int8 -- downloaded on first run), with the generated script as
# a text backup for mis-heard words. See captions.py.

# --- Voice (free) ---
# Fallback base voice (edge-tts, free) if a character doesn't specify one.
BASE_TTS_VOICE = os.environ.get("BASE_TTS_VOICE", "en-US-GuyNeural")
# Speech rate for short-form pacing. edge-tts syntax, e.g. "+25%", "-10%".
TTS_RATE = os.environ.get("TTS_RATE", "+25%")
# RVC voice conversion runs on the GPU (cuda:0) when available -- it's sub-second
# per line on this RTX 4060. tts_gen.resolve_device() automatically falls back to
# CPU if CUDA isn't available, so this is safe on GPU-less machines too. Force CPU
# with RVC_DEVICE=cpu:0 (much slower -- only if the GPU path misbehaves).
RVC_DEVICE = os.environ.get("RVC_DEVICE", "cuda:0")
# Require every character's voice to go through RVC. When set (default), a failed
# or missing RVC conversion is a hard error instead of silently falling back to
# the plain edge-tts base voice. Set REQUIRE_RVC=0 to allow the base-voice fallback.
REQUIRE_RVC = os.environ.get("REQUIRE_RVC", "1").lower() not in ("0", "false", "no", "")

# --- Characters ---
# Index mapping each character -> on-screen image + voice. See characters.json.
CHARACTERS_INDEX = os.environ.get("CHARACTERS_INDEX", "assets/characters.json")
DEFAULT_CHARACTER = os.environ.get("DEFAULT_CHARACTER", "peter")
# Character overlay: width as a fraction of the frame, and bottom margin in px.
CHARACTER_WIDTH_FRAC = float(os.environ.get("CHARACTER_WIDTH_FRAC", "0.5"))
CHARACTER_MARGIN = int(os.environ.get("CHARACTER_MARGIN", "80"))

# --- Video output settings ---
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30
# Ideal short-form length window (seconds): scripts aim for the low end of this
# (the "sweet spot" ~MIN..MIN+5), can run up to MAX, and assembly hard-caps
# anything longer than MAX_SECONDS as a safety net.
MIN_SECONDS = int(os.environ.get("MIN_SECONDS", "45"))
MAX_SECONDS = int(os.environ.get("MAX_SECONDS", "75"))
# Spoken words per second at the sped-up short-form rate -- used to turn the
# target seconds into a word budget for the script. This is a CALIBRATION knob:
# it depends on TTS_RATE and the voice, so if videos come out shorter/longer than
# the target, nudge this (higher = longer scripts). Measured ~3.0 at TTS_RATE=+25%.
WORDS_PER_SECOND = float(os.environ.get("WORDS_PER_SECOND", "3.0"))

# Preset topic categories -- the dashboard shows these as a dropdown and the CLI
# restricts --topic to them. The free-text "describe" is separate (the video's
# actual subject); topic is just the category a video is filed under.
TOPICS = [t.strip() for t in os.environ.get(
    "TOPICS",
    "economics,history,science,technology,psychology,health,nature,space,sports,pop culture"
).split(",") if t.strip()]

# Video encoder. "libx264" is CPU (default, always works). "h264_nvenc" uses the
# GPU -- but this ffmpeg build needs Nvidia driver >= 610 for it (you're on
# 595.95), so it's off by default. After updating the driver, set
# VIDEO_ENCODER=h264_nvenc in .env. Encoding auto-falls back to libx264 if NVENC
# fails, so flipping it on is safe (see ffmpeg_util.run_encode).
VIDEO_ENCODER = os.environ.get("VIDEO_ENCODER", "libx264")


def vcodec_args(encoder=None):
    enc = encoder or VIDEO_ENCODER
    if enc == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
                "-cq", "23", "-b:v", "0", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-pix_fmt", "yuv420p"]

# --- Stock images (optional; a relevant image is shown near the top of each video) ---
# Free keys: https://www.pexels.com/api/, https://pixabay.com/api/docs/,
# https://unsplash.com/developers. Wikipedia and Openverse need no key at all.
# Set any subset in .env; if none are set, videos build without a top image.
PEXELS_API_KEY = os.environ.get("PEXELS_API_KEY", "")
PIXABAY_API_KEY = os.environ.get("PIXABAY_API_KEY", "")
UNSPLASH_API_KEY = os.environ.get("UNSPLASH_API_KEY", "")
# Top image overlay geometry: width as a fraction of the frame, top margin in px.
IMAGE_WIDTH_FRAC = float(os.environ.get("IMAGE_WIDTH_FRAC", "0.9"))
IMAGE_MARGIN_TOP = int(os.environ.get("IMAGE_MARGIN_TOP", "120"))
# How long a scene image stays on screen after its cue before disappearing again
# (if the next image's cue hasn't already arrived sooner). Leaves a blank gap
# between images instead of covering the video contiguously.
IMAGE_HOLD_SECONDS = float(os.environ.get("IMAGE_HOLD_SECONDS", "5"))
# Images cycle through the video (one per script "scene") -- but WHEN and HOW MANY
# is decided by the script step itself (script_gen.visual_keywords), which places
# a new image only when the narration's visual focus actually changes. This knob
# is just a sanity ceiling on that count, scaled to video length so it never
# meaningfully constrains a normal script. Minimum is always 1.
SECONDS_PER_IMAGE = float(os.environ.get("SECONDS_PER_IMAGE", "2"))


def image_cap_for(duration: float) -> int:
    """Upper bound on scene images for a video of this length -- a safety
    ceiling, not a target; the actual count is the model's call."""
    return max(1, round(duration / SECONDS_PER_IMAGE))


# Image sources to try, in priority order. Wikipedia, Commons, and Openverse are
# first by default: all three are keyless and unlimited (Commons is Wikipedia's
# own media search, broader than one article's lead image; Openverse itself
# aggregates CC images from Flickr, Wikimedia Commons, museums, and more), so
# most images come from them and the rate-limited stock APIs (pexels/pixabay/
# unsplash, need keys above) are only a fallback. Reorder/trim via IMAGE_SOURCES,
# e.g. "pexels,wikipedia".
IMAGE_SOURCES = [s.strip().lower() for s in os.environ.get(
    "IMAGE_SOURCES", "wikipedia,commons,openverse,pexels,pixabay,unsplash").split(",") if s.strip()]
# Cross-run call ticker (keeps us under the free-tier rate limits; see ratelimit.py).
API_USAGE_FILE = os.environ.get("API_USAGE_FILE", ".api_usage.json")

# --- Backgrounds ---
# Folder of gameplay clips; a random one is picked per video. Drop more .mp4s
# in here to add variety. Empty folder -> procedural gradient fallback.
BACKGROUND_DIR = os.environ.get("BACKGROUND_DIR", "assets/backgrounds")

# --- Directories ---
WORK_DIR = "work"
OUTPUT_DIR = "output"


def require_api_key():
    """Call this before the script step. Raises a clear error if no API key has
    been configured, instead of letting the client fail with an opaque 401."""
    if not OPENROUTER_API_KEY:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. Put your OpenRouter key in .env "
            "(OPENROUTER_API_KEY=...), or export it in your shell. Get one at "
            "https://openrouter.ai/keys"
        )


def get_client():
    """OpenAI-compatible client pointed at OpenRouter, used by the script step."""
    from openai import OpenAI

    require_api_key()
    return OpenAI(api_key=OPENROUTER_API_KEY, base_url=OPENAI_BASE_URL)
