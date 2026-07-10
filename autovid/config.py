"""
Central config.

Secrets (API key, base URL) are loaded from environment variables / a local
.env file via python-dotenv -- never hardcode them here or commit them.

Copy .env.example to .env and fill in NEMOTRON_API_KEY (and NEMOTRON_BASE_URL
if you're not using the NVIDIA integrate endpoint) before running main.py.
"""

import os

from dotenv import load_dotenv

load_dotenv()  # reads a local .env file if present; no-op if it doesn't exist

# --- Nemotron / OpenAI-compatible endpoint ---
# Secrets: must come from the environment (.env or real env vars).
NEMOTRON_API_KEY = os.environ.get("NEMOTRON_API_KEY", "")
NEMOTRON_BASE_URL = os.environ.get("NEMOTRON_BASE_URL", "https://integrate.api.nvidia.com/v1")

# Non-secret default: fine to hardcode, override with NEMOTRON_MODEL env var if desired.
NEMOTRON_MODEL = os.environ.get("NEMOTRON_MODEL", "nvidia/llama-3.1-nemotron-70b-instruct")

# --- Piper TTS ---
PIPER_VOICE_PATH = os.environ.get("PIPER_VOICE_PATH", "voices/en_US-lessac-medium.onnx")

# --- Video output settings ---
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 30

# --- Directories ---
WORK_DIR = "work"
OUTPUT_DIR = "output"


def require_nemotron_key():
    """Call this before any real Nemotron API call. Raises a clear error if
    no API key has been configured, instead of letting the OpenAI client
    fail with an opaque 401 later."""
    if not NEMOTRON_API_KEY:
        raise RuntimeError(
            "NEMOTRON_API_KEY is not set. Copy .env.example to .env and fill "
            "in your key, or export NEMOTRON_API_KEY in your shell."
        )
