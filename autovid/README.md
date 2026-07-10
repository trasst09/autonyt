# AutoVid — Topic-to-Video Pipeline

Give it a topic ("economics", "space", "psychology") and it generates a batch of
short-form narrated videos automatically:

1. **Nemotron** (via OpenAI-compatible API) brainstorms N video ideas for the topic
   and writes a full script for each one.
2. **Piper TTS** (local, free, no GPU needed) turns each script into speech.
3. **faster-whisper** (local, free) re-transcribes the audio to get word-level
   timestamps, so captions land exactly on the right word.
4. **ffmpeg** generates a looping background animation and burns in
   audio + word-by-word captions to produce a final 9:16 MP4.

Everything runs locally except the one Nemotron call per script.

## 1. Install dependencies

    pip install -r requirements.txt --break-system-packages

ffmpeg must be installed as a system binary (not just python package):
- macOS:   brew install ffmpeg
- Ubuntu:  sudo apt install ffmpeg
- Windows: choco install ffmpeg   (or download from ffmpeg.org)

Piper also needs a voice model (a small .onnx file, a few dozen MB, downloaded
once). Get one free from:
https://github.com/rhasspy/piper/blob/master/VOICES.md
Pick any English voice (e.g. `en_US-lessac-medium`) and download both the
`.onnx` and `.onnx.json` files into a `voices/` folder.

## 2. Configure

Copy `.env.example` to `.env` and fill in:
- `NEMOTRON_API_KEY` — your Nemotron access key (secret, never commit this)
- `NEMOTRON_BASE_URL` — only if you're not using the default NVIDIA endpoint

`.env` is gitignored. Non-secret settings (model name, video dimensions,
Piper voice path) live in `config.py` and can be overridden with the
matching environment variable if you'd rather not edit the file.

## 3. Verify your setup

Before spending API calls, confirm Piper / faster-whisper / ffmpeg are all
correctly installed and wired together (this step needs no API key):

    python test_pipeline.py

It runs the whole local half of the pipeline on a hardcoded sentence and
fails loudly, naming the exact stage and likely fix, if something's broken.

## 4. Run

    python main.py --topic "economics" --count 3

This produces 3 finished MP4s in output/, each on a different sub-angle of
"economics". Logs are written to both the console and `logs/autovid.log`.

## Automating it

`.github/workflows/generate.yml` runs the pipeline on a daily schedule (and
via manual "Run workflow" with a configurable topic) in GitHub Actions,
installing ffmpeg + the voice model fresh each run and uploading the
generated MP4s as a build artifact. Add `NEMOTRON_API_KEY` (and
`NEMOTRON_BASE_URL` if needed) as repository secrets under
Settings → Secrets and variables → Actions for it to work.
