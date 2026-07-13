"""
Local web dashboard for AutoVid. Two pages:

  /         Library -- browse videos you've made, grouped by topic, with tags,
            category editing, and per-topic "memory" links.
  /create   Create  -- start a single-narrator or dialogue job and watch a live,
            per-video step tracker (Script -> Voice -> Captions -> Background ->
            Assemble) while it runs. Also: add a new character.

Run:  .\dashboard.ps1   (or  .venv\Scripts\python.exe dashboard.py )
Then open http://localhost:5000
"""

import glob
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime

from flask import Flask, render_template_string, request, send_from_directory
from werkzeug.utils import secure_filename

import config
import characters
import catalog
import memory
import images

_TAGS_PATH = os.path.join(config.OUTPUT_DIR, "tags.json")
_CHAR_IMG_DIR = "assets/characterPNG"


def _load_tags() -> dict:
    try:
        with open(_TAGS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _save_tags(tags: dict):
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)
    with open(_TAGS_PATH, "w", encoding="utf-8") as f:
        json.dump(tags, f, indent=2)


app = Flask(__name__)

# Single job at a time -- generation is sequential and CPU-bound anyway.
# `meta` holds what we asked for (count/mode/topic/who) so /status can render a
# per-video step tracker; it's set in generate() and left intact by _run_job.
JOB = {"running": False, "lines": [], "cmd": "", "returncode": None, "started": None,
       "meta": {}}
_LOCK = threading.Lock()

# Pipeline steps, in order. Each maps to a substring the pipeline logs per video
# (see main.py); the parser advances a video to the furthest step it has logged.
STEPS = ["Script", "Voice", "Captions", "Background", "Images", "Assemble"]
# Order matters: checked top-down, first match wins. "assembling" is above
# "choosing scene images" because the assemble log also mentions scene images.
_STEP_KEYS = [
    ("done ->", 7),
    ("assembling", 6),
    ("choosing scene images", 5),
    ("generating background", 4),
    ("generating captions", 3),
    ("synthesizing", 2),
    ("writing dialogue", 1),
]
_DONE_STEP = 7

# Keep only our own pipeline log lines (and warnings/errors) in the progress
# feed -- everything else is RVC/fairseq/httpx noise.
_KEEP = ("] __main__:", "] script_gen:", "] tts_gen:", "] captions:",
         "] background:", "] assemble:", "[WARNING]", "[ERROR]")


def _wanted(line: str) -> bool:
    return any(k in line for k in _KEEP) or line.startswith("ERROR")


def _run_job(cmd, env_overrides=None):
    JOB.update(running=True, lines=[], cmd=" ".join(cmd[1:]), returncode=None,
               started=time.time())
    env = {**os.environ, **(env_overrides or {})}
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, cwd=os.path.dirname(os.path.abspath(__file__)),
                                env=env)
        for line in proc.stdout:
            line = line.rstrip()
            if line and _wanted(line):
                JOB["lines"].append(line)
        proc.wait()
        JOB["returncode"] = proc.returncode
    except Exception as e:  # surface launch failures in the feed
        JOB["lines"].append(f"ERROR launching job: {e}")
        JOB["returncode"] = -1
    finally:
        JOB["running"] = False


_UNCAT = "uncategorized"


def _list_videos():
    tags = _load_tags()
    cats = catalog.categories()
    vids = []
    for path in glob.glob(os.path.join(config.OUTPUT_DIR, "*.mp4")):
        name = os.path.basename(path)
        st = os.stat(path)
        stem = os.path.splitext(name)[0]
        stem = stem.split("-", 1)[1] if stem[:2].isdigit() and "-" in stem else stem
        dialogue = "dialogue" in name
        title = stem.replace("dialogue-", "").replace("-", " ").strip().title()
        vids.append({
            "file": name, "title": title, "dialogue": dialogue,
            "tags": tags.get(name, []),
            "category": cats.get(name, ""),
            "size_mb": round(st.st_size / 1e6, 1),
            "when": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
            "mtime": st.st_mtime,
        })
    vids.sort(key=lambda v: v["mtime"], reverse=True)
    return vids


def _group_by_category(vids):
    """[(key, display_name, [videos]), ...] -- topic-sets alphabetically,
    Uncategorized last."""
    groups = {}
    for v in vids:
        groups.setdefault(v["category"] or _UNCAT, []).append(v)
    ordered = sorted(k for k in groups if k != _UNCAT)
    if _UNCAT in groups:
        ordered.append(_UNCAT)
    return [(k, k.title(), groups[k]) for k in ordered]


def _topics_done(vids):
    """The log: every topic ever generated (from topics_log.json) plus any topic
    a video is currently filed under. Live video count + last-generated date."""
    log = catalog.topics_log()
    counts = {}
    for v in vids:
        if v["category"]:
            counts[v["category"]] = counts.get(v["category"], 0) + 1
    keys = sorted(set(log) | set(counts))
    return [{"key": k, "name": k.title(), "count": counts.get(k, 0),
             "last": log.get(k, "")} for k in keys]


def _parse_progress():
    """Turn the raw job log into a per-video step model the Create page renders:
    each requested video 1..count with its furthest-reached step (0=queued,
    1..5=that step in progress, 6=done) and, for single narration, its title."""
    meta = JOB.get("meta") or {}
    mode = meta.get("mode", "single")
    per = {}
    for line in JOB["lines"]:
        m = re.search(r"\[(\d+)\]\s", line)
        if not m:
            continue
        idx = int(m.group(1))
        e = per.setdefault(idx, {"step": 0, "title": None})
        low = line.lower()
        for key, val in _STEP_KEYS:
            if key in low:
                e["step"] = max(e["step"], val)
                break
        tm = re.search(r"\[\d+\] '(.+?)' -> synthesizing", line)
        if tm:
            e["title"] = tm.group(1)

    count = meta.get("count") or (max(per) if per else 0)
    topic = meta.get("topic", "")
    describe = meta.get("describe", "")
    videos = []
    for i in range(1, count + 1):
        e = per.get(i, {"step": 0, "title": None})
        videos.append({"idx": i, "step": e["step"], "done": e["step"] >= _DONE_STEP,
                       "title": e["title"] or describe or (topic and topic.title()) or f"Video {i}"})
    started = any(v["step"] > 0 for v in videos)
    return {"steps": STEPS, "count": count, "mode": mode, "topic": topic,
            "describe": describe, "who": meta.get("who", ""), "videos": videos,
            "scripting": bool(JOB["running"] and mode == "single" and not started)}


@app.route("/")
def index():
    vids = _list_videos()
    topics = _topics_done(vids)
    return render_template_string(LIBRARY_PAGE, active="library",
                                  groups=_group_by_category(vids),
                                  topics=topics, video_count=len(vids),
                                  all_categories=[t["key"] for t in topics if t["key"] != _UNCAT])


@app.route("/create")
def create():
    img_sources = images.source_names()
    # Known topics = built-in presets plus every topic ever generated, so newly
    # created topics show up as suggestions next time. You can still type a new one.
    topics = sorted({catalog.norm(t) for t in config.TOPICS} | set(catalog.topics_log()))
    return render_template_string(CREATE_PAGE, active="create",
                                  video_count=len(_list_videos()),
                                  characters=characters.names(),
                                  default_char=config.DEFAULT_CHARACTER,
                                  topics=topics,
                                  min_seconds=config.MIN_SECONDS,
                                  sweet_seconds=config.MIN_SECONDS + 5,
                                  max_seconds=config.MAX_SECONDS,
                                  tts_rate_default=int(config.TTS_RATE.rstrip("%")),
                                  done_step=_DONE_STEP,
                                  img_sources=img_sources)


@app.route("/video/<path:name>")
def video(name):
    return send_from_directory(os.path.abspath(config.OUTPUT_DIR), name, conditional=True)


@app.route("/status")
def status():
    return {"running": JOB["running"], "returncode": JOB["returncode"],
            "cmd": JOB["cmd"], "lines": JOB["lines"], **_parse_progress()}


@app.route("/generate", methods=["POST"])
def generate():
    if JOB["running"]:
        return {"error": "A video is already being generated."}, 409

    data = request.get_json(force=True)
    topic = (data.get("topic") or "").strip()
    if not topic:
        return {"error": "Pick a topic or type a new one."}, 400
    describe = (data.get("describe") or "").strip()
    if not describe:
        return {"error": "Describe the video you want to make."}, 400
    try:
        count = max(1, min(10, int(data.get("count", 1))))
    except (TypeError, ValueError):
        return {"error": "Count must be a number."}, 400
    try:
        rate = max(-40, min(100, int(data.get("ttsRate", config.TTS_RATE.rstrip("%")))))
    except (TypeError, ValueError):
        return {"error": "Talking speed must be a number."}, 400
    try:
        target = max(20, min(90, int(data.get("targetSeconds", config.MIN_SECONDS))))
    except (TypeError, ValueError):
        return {"error": "Video length must be a number."}, 400
    # TTS_RATE/MIN_SECONDS/MAX_SECONDS are read straight from the environment by
    # config.py, so overriding them for just this subprocess is enough -- no
    # argparse/config plumbing needed. Keep the same MIN..MAX gap (30s) as the
    # defaults these sliders start from.
    env_overrides = {"TTS_RATE": f"{rate:+d}%", "MIN_SECONDS": str(target),
                      "MAX_SECONDS": str(target + 30)}

    cmd = [sys.executable, "main.py", "--topic", topic, "--describe", describe,
           "--count", str(count)]
    mode = data.get("mode")
    known = set(characters.names())
    if mode == "dialogue":
        speakers = [s for s in data.get("speakers", []) if s in known]
        if len(speakers) < 2:
            return {"error": "Pick at least two characters for a dialogue."}, 400
        cmd += ["--dialogue", ",".join(speakers)]
        who = ", ".join(speakers)
    else:
        mode = "single"
        char = data.get("character")
        if char not in known:
            return {"error": f"Unknown character {char!r}."}, 400
        cmd += ["--character", char]
        who = char

    JOB["meta"] = {"count": count, "mode": mode, "topic": topic,
                   "describe": describe, "who": who}
    threading.Thread(target=_run_job, args=(cmd,), kwargs={"env_overrides": env_overrides},
                     daemon=True).start()
    return {"ok": True}


@app.route("/tags", methods=["POST"])
def set_tags():
    data = request.get_json(force=True)
    name = data.get("file")
    if not name or not os.path.exists(os.path.join(config.OUTPUT_DIR, secure_filename(name))):
        return {"error": "Unknown video."}, 400
    clean = sorted({t.strip().lower() for t in data.get("tags", []) if t.strip()})
    tags = _load_tags()
    if clean:
        tags[name] = clean
    else:
        tags.pop(name, None)
    _save_tags(tags)
    return {"ok": True, "tags": clean}


@app.route("/category", methods=["POST"])
def set_category():
    data = request.get_json(force=True)
    name = data.get("file")
    if not name or not os.path.exists(os.path.join(config.OUTPUT_DIR, secure_filename(name))):
        return {"error": "Unknown video."}, 400
    catalog.set_category(name, data.get("category", ""))
    return {"ok": True, "category": catalog.norm(data.get("category", ""))}


@app.route("/memory/<path:topic>")
def memory_view(topic):
    p = memory.path_for(topic)
    if not os.path.exists(p):
        return ("No memory yet for this topic — it fills in as videos are generated.",
                404, {"Content-Type": "text/plain; charset=utf-8"})
    with open(p, encoding="utf-8") as f:
        return f.read(), 200, {"Content-Type": "text/plain; charset=utf-8"}


@app.route("/character", methods=["POST"])
def add_character():
    name = (request.form.get("name") or "").strip().lower()
    voice = (request.form.get("base_voice") or "").strip()
    if not name.isalnum():
        return {"error": "Name must be a single alphanumeric word."}, 400
    if name in set(characters.names()):
        return {"error": f"Character {name!r} already exists."}, 400
    if not voice:
        return {"error": "Base voice is required (e.g. en-US-GuyNeural)."}, 400
    img = request.files.get("image")
    if not img or not img.filename:
        return {"error": "A character image (PNG) is required."}, 400
    try:
        pitch = int(request.form.get("pitch", 0))
    except (TypeError, ValueError):
        return {"error": "Pitch must be a number."}, 400

    os.makedirs(_CHAR_IMG_DIR, exist_ok=True)
    ext = os.path.splitext(img.filename)[1].lower() or ".png"
    rel = f"{_CHAR_IMG_DIR}/{name}{ext}"
    img.save(rel)
    characters.add(name, voice, rel, pitch)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Templates. Shared shell (CSS + top nav), then the two page bodies + scripts.
# ---------------------------------------------------------------------------

_CSS = """
  :root { color-scheme: dark; --bg:#0f1115; --panel:#161922; --line:#232734;
    --line2:#2b3040; --txt:#e6e8ee; --mut:#8b93a7; --acc:#3b7bff; --accsoft:#2b6cff22; }
  * { box-sizing: border-box; }
  body { margin:0; font:15px/1.5 system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--txt); }
  a { color:inherit; }
  .nav { position:sticky; top:0; z-index:5; display:flex; align-items:center; gap:22px;
    padding:0 26px; height:56px; background:#12151c; border-bottom:1px solid var(--line); }
  .nav .brand { font-size:16px; font-weight:700; letter-spacing:.02em; }
  .nav .tabs { display:flex; gap:4px; }
  .nav .tabs a { padding:7px 14px; border-radius:8px; text-decoration:none; color:var(--mut); font-size:14px; }
  .nav .tabs a:hover { color:var(--txt); }
  .nav .tabs a.on { color:#fff; background:var(--accsoft); }
  .nav .stat { margin-left:auto; color:var(--mut); font-size:13px; }
  main { padding:28px 26px; }
  h2 { font-size:13px; text-transform:uppercase; letter-spacing:.08em; color:var(--mut); margin:0 0 14px; }
  label { display:block; margin:14px 0 5px; font-size:13px; color:#b6bccb; }
  input[type=text], input[type=number], input[type=file], select { width:100%; padding:9px 11px;
    background:#12151c; border:1px solid var(--line2); border-radius:8px; color:var(--txt); font-size:14px; }
  input[type=range] { width:100%; accent-color:var(--acc); }
  label .val { float:right; color:#cfe0ff; font-weight:600; }
  .go { margin-top:20px; width:100%; padding:11px; background:var(--acc); border:0; border-radius:8px;
    color:#fff; font-size:15px; font-weight:600; cursor:pointer; }
  .go:disabled { opacity:.5; cursor:not-allowed; }
  .err { color:#ff8080; margin-top:10px; font-size:13px; }
  .empty { color:var(--mut); }
  .spin { display:inline-block; width:12px; height:12px; border:2px solid var(--acc); border-top-color:transparent;
    border-radius:50%; animation:spin .8s linear infinite; vertical-align:-1px; margin-right:6px; }
  @keyframes spin { to { transform:rotate(360deg); } }

  /* --- Create page --- */
  .create-wrap { max-width:760px; margin:0 auto; }
  .card2 { background:var(--panel); border:1px solid var(--line); border-radius:14px; padding:22px 24px; margin-bottom:22px; }
  .row { display:flex; gap:14px; }
  .row .f { flex:1; } .row .f.narrow { flex:0 0 120px; }
  .modes { display:flex; gap:8px; margin-top:6px; }
  .modes button { flex:1; padding:9px; background:#12151c; border:1px solid var(--line2); color:#b6bccb;
    border-radius:8px; cursor:pointer; font-size:13px; }
  .modes button.active { background:var(--accsoft); border-color:var(--acc); color:#cfe0ff; }
  .chars { display:flex; flex-wrap:wrap; gap:8px; }
  .chars label { display:flex; align-items:center; gap:6px; margin:0; padding:6px 10px; background:#12151c;
    border:1px solid var(--line2); border-radius:20px; cursor:pointer; }
  .pbanner { font-size:14px; color:#cfe0ff; margin-bottom:16px; min-height:20px; }
  .jobs { display:flex; flex-direction:column; gap:12px; }
  .vjob { background:#12151c; border:1px solid var(--line); border-radius:12px; padding:14px 16px; }
  .vjob .h { display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:14px; }
  .vjob .name { font-weight:600; font-size:14px; } .vjob .name small { color:var(--mut); font-weight:400; }
  .pill { font-size:11px; padding:2px 10px; border-radius:20px; border:1px solid; white-space:nowrap; }
  .pill.queued { color:var(--mut); border-color:var(--line2); }
  .pill.working { color:#cfe0ff; border-color:var(--acc); background:var(--accsoft); }
  .pill.done { color:#7ee0a0; border-color:#2f6b45; background:#12331f; }
  .pill.failed { color:#ff8080; border-color:#5b2b2b; background:#331414; }
  .steps { display:flex; gap:7px; }
  .step { flex:1; text-align:center; font-size:10.5px; color:#5b6270; }
  .step .bar { height:6px; border-radius:4px; background:var(--line); margin-bottom:6px; transition:background .3s; }
  .step.done { color:#9fb0c9; } .step.done .bar { background:var(--acc); }
  .step.active { color:#cfe0ff; } .step.active .bar { background:var(--acc); animation:pulse 1s ease-in-out infinite; }
  @keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.35} }
  .donemsg { display:none; margin-top:16px; padding:12px 14px; border:1px solid #2f6b45; background:#12331f;
    border-radius:10px; color:#a7edc0; font-size:14px; }
  .donemsg a { color:#cfe0ff; font-weight:600; }
  details.rawlog { margin-top:16px; } details.rawlog summary { cursor:pointer; color:var(--mut); font-size:13px; }
  details.rawlog pre { margin-top:10px; background:#0a0c10; border:1px solid var(--line); border-radius:8px;
    padding:12px; font:12px/1.5 ui-monospace,monospace; color:#9fb0c9; max-height:260px; overflow:auto; white-space:pre-wrap; }
  details.newchar summary { cursor:pointer; font-size:14px; color:#b6bccb; font-weight:600; }
  details.newchar[open] summary { margin-bottom:6px; }

  /* --- Library page --- */
  .log { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:26px; }
  .log button { padding:6px 12px; background:var(--panel); border:1px solid var(--line2); color:#b6bccb;
    border-radius:10px; cursor:pointer; font-size:12px; text-align:left; }
  .log button.active { background:var(--accsoft); border-color:var(--acc); color:#cfe0ff; }
  .log button b { color:var(--txt); font-weight:600; } .log button .n { color:#7fb0ff; }
  .log button .d { color:#6b7280; font-size:11px; }
  section.cat { margin-bottom:32px; }
  section.cat h3 { font-size:16px; margin:0 0 14px; display:flex; align-items:baseline; gap:8px; }
  section.cat h3 .count { font-size:12px; color:var(--mut); font-weight:400; }
  section.cat h3 a.mem { font-size:12px; color:#7fb0ff; text-decoration:none; font-weight:400;
    border:1px solid var(--line2); padding:2px 8px; border-radius:6px; }
  section.cat h3 a.mem:hover { border-color:var(--acc); }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:20px; }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:12px; overflow:hidden; }
  .card video { width:100%; display:block; background:#000; aspect-ratio:9/16; object-fit:contain; }
  .card .meta { padding:10px 12px; }
  .card .t { font-size:14px; font-weight:600; margin:0 0 4px; }
  .card .s { font-size:12px; color:var(--mut); }
  .tag { display:inline-block; font-size:11px; padding:1px 7px; border-radius:20px; background:var(--accsoft);
    color:#7fb0ff; margin-left:6px; }
  .card .tags { padding:0 12px 10px; display:flex; flex-wrap:wrap; gap:5px; align-items:center; }
  .card .tags .t2 { font-size:11px; padding:1px 7px; border-radius:20px; background:#2b6cff18; color:#7fb0ff; }
  .card .tags input { flex:1; min-width:70px; padding:3px 7px; background:#0f1115; border:1px solid var(--line2);
    border-radius:6px; color:var(--txt); font-size:11px; }
  .card .tags input.cat-input { border-color:#3b4668; color:#cfe0ff; }
"""

_NAV = """
<div class="nav">
  <div class="brand">🎬 AutoVid</div>
  <div class="tabs">
    <a href="/create" class="{{ 'on' if active=='create' }}">Create</a>
    <a href="/" class="{{ 'on' if active=='library' }}">Library</a>
  </div>
  <span class="stat">{{ video_count }} video(s)</span>
</div>
"""

_HEAD = ("""<!doctype html><html><head><meta charset="utf-8"><title>AutoVid</title>"""
         """<meta name="viewport" content="width=device-width, initial-scale=1"><style>"""
         + _CSS + "</style></head><body>" + _NAV)


CREATE_PAGE = _HEAD + """
<main class="create-wrap">
  <div class="card2">
    <h2>Create videos</h2>
    <label>Describe the video</label>
    <input type="text" id="describe"
           placeholder="what it's about — for dialogue, also how they interact (e.g. 'peter leads, the others support')">
    <div class="row">
      <div class="f"><label>Topic <span style="color:var(--mut);font-weight:400">(pick one or type a new one)</span></label>
        <input type="text" id="topic" list="topiclist" placeholder="e.g. economics — or a new topic">
        <datalist id="topiclist">
          {% for t in topics %}<option value="{{t}}">{% endfor %}
        </datalist></div>
      <div class="f narrow"><label>How many</label>
        <input type="number" id="count" value="1" min="1" max="10"></div>
    </div>
    <div class="row">
      <div class="f"><label>Talking speed <span class="val" id="rate-val"></span></label>
        <input type="range" id="rate" min="-40" max="100" step="5" value="{{tts_rate_default}}" oninput="updRate()"></div>
      <div class="f"><label>Video length <span class="val" id="len-val"></span></label>
        <input type="range" id="length" min="20" max="90" step="5" value="{{min_seconds}}" oninput="updLen()"></div>
    </div>
    <p class="s" style="color:var(--mut);margin-top:8px;line-height:1.7">
      Voices via RVC · captions from Whisper (script-corrected)<br>
      {% if img_sources %}🖼️ Scene images: on — cued to the narration (appear as the script mentions them) via {{ img_sources|join(' + ') }}{% else %}🖼️ Scene images: off — set <code>IMAGE_SOURCES</code> in <code>.env</code>{% endif %}
    </p>
    <label>Mode</label>
    <div class="modes">
      <button id="m-single" class="active" onclick="setMode('single')">Single narrator</button>
      <button id="m-dialogue" onclick="setMode('dialogue')">Dialogue</button>
    </div>
    <div id="single-opts">
      <label>Character</label>
      <select id="character">
        {% for c in characters %}<option value="{{c}}" {{ 'selected' if c==default_char }}>{{c|capitalize}}</option>{% endfor %}
      </select>
    </div>
    <div id="dialogue-opts" style="display:none">
      <label>Characters (pick 2+)</label>
      <div class="chars">
        {% for c in characters %}<label><input type="checkbox" class="spk" value="{{c}}">{{c|capitalize}}</label>{% endfor %}
      </div>
    </div>
    <button class="go" id="go" onclick="generate()">Generate</button>
    <div class="err" id="err"></div>
    <div class="donemsg" id="done-msg">✓ Done — <a href="/">view them in the Library →</a></div>
  </div>

  <div class="card2" id="progress" style="display:none">
    <h2>Progress</h2>
    <div class="pbanner" id="pbanner"></div>
    <div class="jobs" id="jobs"></div>
    <details class="rawlog"><summary>Raw log</summary><pre id="feed"></pre></details>
  </div>

  <div class="card2">
    <details class="newchar">
      <summary>+ New character</summary>
      <label>Name (one word)</label>
      <input type="text" id="nc-name" placeholder="e.g. brian">
      <label>Base voice</label>
      <input type="text" id="nc-voice" list="voices" placeholder="en-US-GuyNeural">
      <datalist id="voices">
        <option value="en-US-GuyNeural"><option value="en-US-JennyNeural">
        <option value="en-US-AriaNeural"><option value="en-GB-RyanNeural">
        <option value="en-GB-SoniaNeural"><option value="en-AU-WilliamNeural">
      </datalist>
      <label>Pitch shift (0 = none)</label>
      <input type="number" id="nc-pitch" value="0">
      <label>Image (PNG)</label>
      <input type="file" id="nc-img" accept="image/*">
      <button class="go" onclick="addChar()">Add character</button>
      <div class="err" id="nc-err"></div>
    </details>
  </div>
</main>
<script>
let mode = 'single';
function setMode(m){ mode=m;
  document.getElementById('m-single').classList.toggle('active', m=='single');
  document.getElementById('m-dialogue').classList.toggle('active', m=='dialogue');
  document.getElementById('single-opts').style.display = m=='single'?'block':'none';
  document.getElementById('dialogue-opts').style.display = m=='dialogue'?'block':'none';
}
function updRate(){ const v=+document.getElementById('rate').value;
  document.getElementById('rate-val').textContent=(v>=0?'+':'')+v+'%'; }
function updLen(){ const v=+document.getElementById('length').value;
  document.getElementById('len-val').textContent='~'+v+'–'+(v+30)+'s'; }
updRate(); updLen();
function esc(s){ return (s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
function stepCls(s, step, running){
  if(step>={{done_step}} || s<step) return 'done';
  if(s===step) return running ? 'active' : 'done';
  return '';
}
function vpill(v, running, rc){
  if(v.done) return ['done','Done'];
  if(running && v.step>0) return ['working','Working'];
  if(!running && rc && rc!==0 && v.step>0) return ['failed','Failed'];
  if(!running && rc && rc!==0) return ['failed','Not started'];
  if(v.step>0) return ['working','Working'];
  return ['queued','Queued'];
}
function renderProgress(j){
  const banner=document.getElementById('pbanner');
  const done=j.videos.filter(v=>v.done).length;
  if(j.scripting){ banner.innerHTML='<span class="spin"></span> Writing scripts for “'+esc(j.describe||j.topic)+'”…'; }
  else if(j.running){ banner.innerHTML='<span class="spin"></span> Generating '+j.videos.length+
      ' video(s) · '+done+' done'+(j.who?' · '+esc(j.who):''); }
  else { banner.textContent = done+' of '+j.videos.length+' finished'; }
  document.getElementById('jobs').innerHTML = j.videos.map(v=>{
    const p=vpill(v,j.running,j.returncode);
    const steps=j.steps.map((name,i)=>'<div class="step '+stepCls(i+1,v.step,j.running)+
      '"><div class="bar"></div>'+name+'</div>').join('');
    return '<div class="vjob"><div class="h"><div class="name">Video '+v.idx+
      ' <small>'+esc(v.title)+'</small></div><span class="pill '+p[0]+'">'+p[1]+
      '</span></div><div class="steps">'+steps+'</div></div>';
  }).join('');
  document.getElementById('feed').textContent=(j.lines||[]).join('\\n');
}
async function generate(){
  const err=document.getElementById('err'); err.textContent='';
  document.getElementById('done-msg').style.display='none';
  const body={ topic:document.getElementById('topic').value,
    describe:document.getElementById('describe').value,
    count:document.getElementById('count').value, mode,
    ttsRate:document.getElementById('rate').value,
    targetSeconds:document.getElementById('length').value };
  if(mode=='single'){ body.character=document.getElementById('character').value; }
  else { body.speakers=[...document.querySelectorAll('.spk:checked')].map(x=>x.value); }
  const r=await fetch('/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const j=await r.json();
  if(!r.ok){ err.textContent=j.error||'Failed to start.'; return; }
  poll();
}
let sawRunning=false;  // only treat a job as "just finished" if we watched it run
async function poll(){
  const r=await fetch('/status'); const j=await r.json();
  const go=document.getElementById('go');
  if(j.running || sawRunning){ document.getElementById('progress').style.display='block'; renderProgress(j); }
  if(j.running){ sawRunning=true; go.disabled=true; go.innerHTML='<span class="spin"></span>Generating…';
    setTimeout(poll,1200); return; }
  if(sawRunning){ go.disabled=false; go.textContent='Generate';
    if(j.returncode===0){ document.getElementById('done-msg').style.display='block'; }
    else { document.getElementById('err').textContent='Job failed — see the raw log.'; }
  }
}
async function addChar(){
  const err=document.getElementById('nc-err'); err.textContent='';
  const img=document.getElementById('nc-img').files[0];
  const fd=new FormData();
  fd.append('name', document.getElementById('nc-name').value);
  fd.append('base_voice', document.getElementById('nc-voice').value);
  fd.append('pitch', document.getElementById('nc-pitch').value);
  if(img) fd.append('image', img);
  const r=await fetch('/character',{method:'POST',body:fd});
  const j=await r.json();
  if(!r.ok){ err.textContent=j.error||'Failed to add.'; return; }
  location.reload();
}
poll();  // resume the tracker if a job is already running when the page loads
</script>
</body></html>
"""


LIBRARY_PAGE = _HEAD + """
<main>
  <h2>Topics done</h2>
  <div class="log" id="log">
    <button class="active" data-cat="" onclick="showCat(this,'')">All topics</button>
    {% for t in topics %}
    <button data-cat="{{t.key}}" onclick="showCat(this,'{{t.key}}')">
      <b>{{t.name}}</b> <span class="n">· {{t.count}} vid{{ '' if t.count==1 else 's' }}</span>
      {% if t.last %}<span class="d">· {{t.last}}</span>{% endif %}
    </button>
    {% else %}
    <span class="empty">No topics yet — <a href="/create">create some videos</a>.</span>
    {% endfor %}
  </div>

  <datalist id="cats">{% for c in all_categories %}<option value="{{c}}">{% endfor %}</datalist>
  {% for key, name, vids in groups %}
  <section class="cat" data-cat="{{key}}">
    <h3>{{name}} <span class="count">{{vids|length}} video{{ '' if vids|length==1 else 's' }}</span>
      {% if key != 'uncategorized' %}<a class="mem" href="/memory/{{key}}" target="_blank">memory</a>{% endif %}</h3>
    <div class="grid">
      {% for v in vids %}
      <div class="card">
        <video controls preload="metadata" src="/video/{{v.file}}"></video>
        <div class="meta">
          <p class="t">{{v.title}}{% if v.dialogue %}<span class="tag">dialogue</span>{% endif %}</p>
          <p class="s">{{v.when}} · {{v.size_mb}} MB</p>
        </div>
        <div class="tags">
          <input class="cat-input" list="cats" placeholder="topic…" value="{{v.category}}"
                 onchange="saveCat('{{v.file}}', this)">
          {% for t in v.tags %}<span class="t2">{{t}}</span>{% endfor %}
          <input placeholder="+ tag, tag…" value="{{ v.tags|join(', ') }}"
                 onchange="saveTags('{{v.file}}', this)">
        </div>
      </div>
      {% endfor %}
    </div>
  </section>
  {% else %}
  <p class="empty">No videos yet — <a href="/create">create one</a>.</p>
  {% endfor %}
</main>
<script>
function showCat(btn, cat){
  document.querySelectorAll('#log button').forEach(b=>b.classList.toggle('active', b===btn));
  document.querySelectorAll('section.cat').forEach(s=>{
    s.style.display = (!cat || s.dataset.cat===cat) ? '' : 'none';
  });
}
async function saveCat(file, input){
  const r=await fetch('/category',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({file, category:input.value})});
  if(r.ok) location.reload();
}
async function saveTags(file, input){
  const tags=input.value.split(',').map(s=>s.trim()).filter(Boolean);
  const r=await fetch('/tags',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({file, tags})});
  if(r.ok) location.reload();
}
</script>
</body></html>
"""


if __name__ == "__main__":
    print("AutoVid dashboard -> http://localhost:5000")
    app.run(host="127.0.0.1", port=5000, threaded=True)
