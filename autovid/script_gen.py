"""
Calls the OpenAI chat model to:
  1. Brainstorm N distinct sub-angles for a broad topic
  2. Write a full short-form narration script for each angle

Returns a list of dicts: [{"title": ..., "script": ...}, ...]

API calls are wrapped with retries (transient network/5xx failures are
common with hosted LLM endpoints) and the brainstorm step validates that the
model actually returned parseable JSON, falling back to a "repair" prompt
if not before giving up.
"""

import json
import logging
import re

from tenacity import (
    retry,
    stop_after_attempt,
    wait_random_exponential,
    retry_if_exception_type,
    before_sleep_log,
)

import config

log = logging.getLogger(__name__)

# Errors worth retrying: network hiccups, rate limits, transient 5xx from the
# OpenAI-compatible client all surface as these.
_RETRYABLE_ERRORS = (
    ConnectionError,
    TimeoutError,
)

try:
    import openai as _openai_pkg

    _RETRYABLE_ERRORS = _RETRYABLE_ERRORS + (
        _openai_pkg.APIConnectionError,
        _openai_pkg.APITimeoutError,
        _openai_pkg.RateLimitError,
        _openai_pkg.InternalServerError,
    )
except Exception:  # pragma: no cover - defensive, openai should always import
    pass


def get_client():
    return config.get_client()


def _extract_json_array(text: str) -> str:
    """Nemotron/OpenAI-compatible models frequently wrap JSON in markdown
    code fences or add stray commentary. Strip that down to the JSON array
    substring before parsing."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text.strip())
    text = re.sub(r"```$", "", text.strip())
    text = text.strip()

    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _retry_llm_call():
    return retry(
        reraise=True,
        stop=stop_after_attempt(4),
        wait=wait_random_exponential(multiplier=1, max=20),
        retry=retry_if_exception_type(_RETRYABLE_ERRORS),
        before_sleep=before_sleep_log(log, logging.WARNING),
    )


@_retry_llm_call()
def _chat(client, prompt: str, temperature: float) -> str:
    resp = client.chat.completions.create(
        model=config.CHAT_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
    )
    return resp.choices[0].message.content.strip()


def brainstorm_ideas(describe: str, count: int) -> list[str]:
    client = get_client()
    prompt = f"""You are brainstorming short-form video ideas ({config.MIN_SECONDS}-{config.MAX_SECONDS}
seconds when narrated) for this description of what the video should be about:
"{describe}".

Give me {count} distinct, specific sub-angles. Each should:
- Be narrow enough to explain fully in {config.MIN_SECONDS}-{config.MAX_SECONDS} seconds
- Have a hook-worthy title (curiosity gap, surprising claim, or concrete question)
- Not overlap with the others

Respond ONLY with a JSON array of strings, nothing else. Example format:
["Why does inflation make everyone poorer at once?", "The 2008 crash, explained in one grocery store analogy"]
"""
    log.info("Brainstorming %d ideas for %r", count, describe)
    raw = _chat(client, prompt, temperature=0.9)

    ideas = _parse_ideas(raw)
    if ideas is not None:
        return ideas

    log.warning("Brainstorm response wasn't valid JSON, attempting repair. Raw: %.200s", raw)
    repair_prompt = f"""The following text was supposed to be a JSON array of {count} strings
(video idea titles) but it is not valid JSON. Fix it and respond with ONLY the
corrected JSON array, nothing else -- no markdown fences, no commentary.

TEXT TO FIX:
{raw}
"""
    repaired_raw = _chat(client, repair_prompt, temperature=0.0)
    ideas = _parse_ideas(repaired_raw)
    if ideas is not None:
        return ideas

    raise ValueError(
        f"Nemotron did not return valid JSON for brainstorm_ideas after a repair "
        f"attempt. Last raw response: {repaired_raw!r}"
    )


def _parse_ideas(raw: str):
    candidate = _extract_json_array(raw)
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None

    if not isinstance(parsed, list) or not all(isinstance(x, str) for x in parsed):
        return None
    if not parsed:
        return None
    return parsed


def _word_count(text: str) -> int:
    return len(text.split())


def write_script(describe: str, idea_title: str) -> str:
    client = get_client()
    wps = config.WORDS_PER_SECOND
    sweet_lo = config.MIN_SECONDS          # e.g. 35
    sweet_hi = config.MIN_SECONDS + 5      # e.g. 40 -- the target sweet spot
    lo_words = int(sweet_lo * wps)         # floor, so it isn't too short
    sweet_words = int(sweet_hi * wps)      # aim here
    hi_words = int(config.MAX_SECONDS * wps)
    prompt = f"""Write a spoken narration script for a short-form video (TikTok/Shorts style).
AIM for about {sweet_lo}-{sweet_hi} seconds when read aloud -- roughly {lo_words}-{sweet_words} words.
HARD REQUIREMENT: it must NOT be shorter than {lo_words} words -- that is a strict minimum, not a
suggestion. It may run longer if the story needs it, up to {config.MAX_SECONDS} seconds
({hi_words} words) max -- but the sweet spot is {sweet_lo}-{sweet_hi} seconds.

Video description: {describe}
Specific angle: {idea_title}

Rules:
- Open with a hook in the first sentence (a question, surprising fact, or bold claim)
- Plain conversational spoken English, short sentences, no headers or bullet points
- End with a punchy one-line takeaway
- Output ONLY the narration text, nothing else (no title, no stage directions)
"""
    log.info("Writing script for idea: %r", idea_title)
    script = _chat(client, prompt, temperature=0.8)

    # Small/free models often ignore the word-count target and default to a
    # habitual short length regardless of what's asked -- so enforce the floor
    # instead of trusting it, rather than silently shipping an under-length video.
    for _ in range(3):
        words = _word_count(script)
        if words >= lo_words:
            break
        log.warning("Script for %r came back short (%d words, need >= %d); asking model to expand.",
                    idea_title, words, lo_words)
        expand_prompt = f"""This narration script is only {words} words, but it is a STRICT
REQUIREMENT that it be AT LEAST {lo_words} words -- aim for {sweet_words}+ to be safely over that
floor -- to fill {sweet_lo}-{sweet_hi} seconds when read aloud. Rewrite it, adding more detail,
examples, or story beats to reach that length -- keep the same subject, hook opening, and
punchy-takeaway ending. Count your words before answering; if you're unsure, write more rather
than less.

CURRENT SCRIPT:
{script}

Output ONLY the rewritten narration text, nothing else (no title, no stage directions)."""
        script = _chat(client, expand_prompt, temperature=0.7)
    return script


def visual_keywords(topic: str, subject: str, script_text: str, max_n: int = 24) -> list[dict]:
    """Ask the model to find its OWN moments in the narration that deserve an
    illustrating image -- however many that naturally is, not a forced count --
    each with a "cue": a short exact quote marking WHERE that image should come on
    screen, so a new image appears exactly when the script moves on to something new.
    Returns a list of {"query", "cue"}. Best-effort: returns [] on any failure
    (caller falls back). `max_n` is just a sanity ceiling, not a target."""
    prompt = f"""Here is a short-form video narration about "{topic}" ({subject}).
Go through the narration IN ORDER and pick out every moment worth illustrating with an image.
Err on the side of MORE images rather than fewer: start a new image whenever the topic shifts,
AND whenever the narration mentions a specific named subject -- a named person, place, event,
object, or number/statistic -- even if the broader topic hasn't changed. Concrete, nameable
things each deserve their own image. Don't repeat the same image back to back, but do give two
different specific subjects (e.g. two different named people or places) separate images. Use
your judgment on how many that is, but default to generous: use most of your budget of at most
{max_n} images unless the narration is genuinely sparse on concrete, nameable subjects.

For each moment give:
  - "query": a concrete image search keyword (1-3 words) -- a real, filmable thing
    (object, place, animal, person, scene), NOT an abstract idea.
  - "cue": a SHORT phrase (3-6 words) copied EXACTLY, word-for-word, from the narration
    below, marking the spot where that image should appear on screen.

NARRATION:
{script_text}

Respond ONLY with a JSON array of objects (as many as the narration calls for, up to
{max_n}), nothing else. Example:
[{{"query": "wildfire", "cue": "they burn like torches"}}, {{"query": "Aleppo pine", "cue": "most of those trees"}}]"""
    try:
        scenes = _parse_scenes(_chat(get_client(), prompt, temperature=0.5), max_n)
    except Exception:
        log.exception("visual_keywords call failed; caller will fall back.")
        return []
    return scenes or []


def _parse_scenes(raw: str, n: int):
    candidate = _extract_json_array(raw)
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list):
        return None
    scenes = []
    for item in parsed:
        if isinstance(item, dict) and str(item.get("query", "")).strip():
            scenes.append({"query": str(item["query"]).strip(),
                           "cue": str(item.get("cue", "")).strip()})
        elif isinstance(item, str) and item.strip():  # tolerate a bare keyword
            scenes.append({"query": item.strip(), "cue": ""})
    return scenes[:n] or None


def generate_dialogue(describe: str, speakers: list[str], max_seconds: int = 60) -> list[dict]:
    """Return a back-and-forth dialogue as [{"speaker": <name>, "line": ...}, ...],
    using only the given speaker names, timed to land in the target length window."""
    client = get_client()
    wps = config.WORDS_PER_SECOND
    sweet_hi = config.MIN_SECONDS + 5              # target sweet spot, e.g. 40s
    min_words = int(config.MIN_SECONDS * wps)      # floor
    word_budget = int(sweet_hi * wps)              # aim here (keeps it near the sweet spot)
    names = ", ".join(speakers)
    tones = "neutral, excited, angry, shouting, sarcastic, deadpan, smug, confused, nervous, sad, whisper"
    prompt = f"""Write a funny, fast-paced dialogue between {names} based on this brief: "{describe}",
in the style of Family Guy cutaway banter.

Rules:
- AIM for {config.MIN_SECONDS}-{sweet_hi} seconds total when read aloud (up to {max_seconds}s max) --
  between {min_words} and {word_budget} words across ALL lines combined. HARD REQUIREMENT: at
  least {min_words} words total -- that is a strict minimum, not a suggestion.
- Write NATURAL, FLOWING spoken lines -- complete thoughts (1-2 full sentences each),
  not clipped one- or two-word fragments. It should sound like a real conversation
  with momentum, not a choppy list.
- FOLLOW any direction in the brief about who leads and how they interact -- e.g. one
  character mainly talks while the others chime in as support, or someone interrupts a
  lot. If the brief doesn't say, alternate speakers evenly. Keep everyone in-character,
  energetic and a little chaotic.
- Give EACH line a "tone" describing how it's delivered -- one of: {tones}.
  Vary the tones so the delivery has emotional range.
- Open with a hook, end on a punchline.
- Use ONLY these exact lowercase speaker names: {speakers}
- Output ONLY a JSON array of objects, nothing else. Example:
[{{"speaker": "{speakers[0]}", "tone": "excited", "line": "..."}}, {{"speaker": "{speakers[1] if len(speakers) > 1 else speakers[0]}", "tone": "sarcastic", "line": "..."}}]
"""
    log.info("Writing dialogue for %r among %s", describe, speakers)
    raw = _chat(client, prompt, temperature=0.9)
    turns = _parse_turns(raw, speakers)
    if turns is None:
        log.warning("Dialogue wasn't valid JSON, attempting repair. Raw: %.200s", raw)
        repair = f"""Fix this into ONLY a valid JSON array of objects with keys "speaker"
(one of {speakers}) and "line". No markdown, no commentary.

TEXT TO FIX:
{raw}
"""
        turns = _parse_turns(_chat(client, repair, temperature=0.0), speakers)
        if turns is None:
            raise ValueError("Could not get a valid dialogue JSON from the model.")

    # Small/free models often ignore the word-count target and default to a
    # habitual short length regardless of what's asked -- so enforce the floor
    # instead of trusting it, rather than silently shipping an under-length video.
    for _ in range(3):
        words = sum(_word_count(t["line"]) for t in turns)
        if words >= min_words:
            break
        log.warning("Dialogue came back short (%d words, need >= %d); asking model to expand.",
                    words, min_words)
        expand_prompt = f"""This dialogue is only {words} words total, but it is a STRICT
REQUIREMENT that it be AT LEAST {min_words} words -- aim for {word_budget}+ to be safely over that
floor -- to fill {config.MIN_SECONDS}-{sweet_hi} seconds when read aloud. Add more back-and-forth
banter -- more lines and/or longer lines -- keeping the same characters, brief, tone variety, and
energy. Count the total words before answering; if you're unsure, write more rather than less.

CURRENT DIALOGUE (JSON):
{json.dumps(turns)}

Use ONLY these exact lowercase speaker names: {speakers}. Output ONLY a JSON array of objects
with keys "speaker", "tone", "line" -- one of {tones} for "tone" -- nothing else."""
        new_turns = _parse_turns(_chat(client, expand_prompt, temperature=0.7), speakers)
        if new_turns is not None:
            turns = new_turns
    return turns


def _parse_turns(raw: str, speakers: list[str]):
    candidate = _extract_json_array(raw)
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list) or not parsed:
        return None
    allowed = set(speakers)
    turns = []
    for item in parsed:
        if not isinstance(item, dict):
            return None
        speaker = str(item.get("speaker", "")).strip().lower()
        line = str(item.get("line", "")).strip()
        tone = str(item.get("tone", "neutral")).strip().lower() or "neutral"
        if speaker not in allowed or not line:
            return None
        turns.append({"speaker": speaker, "line": line, "tone": tone})
    return turns


def generate_batch(describe: str, count: int) -> list[dict]:
    ideas = brainstorm_ideas(describe, count)
    batch = []
    for idea in ideas:
        script = write_script(describe, idea)
        batch.append({"title": idea, "script": script})
    return batch


if __name__ == "__main__":
    import logging_setup

    logging_setup.configure_logging()
    batch = generate_batch("economics", 2)
    for item in batch:
        print("=== ", item["title"], " ===")
        print(item["script"])
        print()
