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


def write_script(describe: str, idea_title: str) -> str:
    client = get_client()
    # ~2.5 spoken words/sec at the sped-up short-form rate -> word window for
    # the target length, so scripts land in the 30-60s range, not shorter.
    lo_words = int(config.MIN_SECONDS * 2.5)
    hi_words = int(config.MAX_SECONDS * 2.5)
    prompt = f"""Write a spoken narration script for a short-form video (TikTok/Shorts style,
{config.MIN_SECONDS}-{config.MAX_SECONDS} seconds when read aloud -- roughly {lo_words}-{hi_words} words,
and NOT shorter than {lo_words} words so it fills at least {config.MIN_SECONDS} seconds).

Video description: {describe}
Specific angle: {idea_title}

Rules:
- Open with a hook in the first sentence (a question, surprising fact, or bold claim)
- Plain conversational spoken English, short sentences, no headers or bullet points
- End with a punchy one-line takeaway
- Output ONLY the narration text, nothing else (no title, no stage directions)
"""
    log.info("Writing script for idea: %r", idea_title)
    return _chat(client, prompt, temperature=0.8)


def visual_keywords(topic: str, subject: str, script_text: str, n: int = 4) -> list[str]:
    """Ask the model for `n` concrete, stock-photo-searchable image keywords that
    illustrate the narration IN ORDER, so images can change through the video.
    Best-effort: returns [] on any failure (caller falls back)."""
    prompt = f"""Here is a short-form video narration about "{topic}" ({subject}).
List {n} concrete image search keywords (1-3 words each) for stock photos that
illustrate the narration IN ORDER as it's spoken. Each must be a real, filmable
thing -- an object, place, animal, or scene -- NOT an abstract idea.

NARRATION:
{script_text}

Respond ONLY with a JSON array of exactly {n} short strings, nothing else."""
    try:
        kws = _parse_ideas(_chat(get_client(), prompt, temperature=0.5))
    except Exception:
        log.exception("visual_keywords call failed; caller will fall back.")
        return []
    return kws[:n] if kws else []


def generate_dialogue(describe: str, speakers: list[str], max_seconds: int = 60) -> list[dict]:
    """Return a back-and-forth dialogue as [{"speaker": <name>, "line": ...}, ...],
    using only the given speaker names, timed to land in the target length window."""
    client = get_client()
    word_budget = int(max_seconds * 2.2)  # ~sped-up short-form pacing
    min_words = int(config.MIN_SECONDS * 2.2)
    names = ", ".join(speakers)
    tones = "neutral, excited, angry, shouting, sarcastic, deadpan, smug, confused, nervous, sad, whisper"
    prompt = f"""Write a funny, fast-paced dialogue between {names} based on this brief: "{describe}",
in the style of Family Guy cutaway banter.

Rules:
- {config.MIN_SECONDS}-{max_seconds} seconds total when read aloud -- between {min_words} and {word_budget}
  words across ALL lines combined (at least {min_words} so it isn't too short).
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
    if turns is not None:
        return turns

    log.warning("Dialogue wasn't valid JSON, attempting repair. Raw: %.200s", raw)
    repair = f"""Fix this into ONLY a valid JSON array of objects with keys "speaker"
(one of {speakers}) and "line". No markdown, no commentary.

TEXT TO FIX:
{raw}
"""
    turns = _parse_turns(_chat(client, repair, temperature=0.0), speakers)
    if turns is not None:
        return turns
    raise ValueError("Could not get a valid dialogue JSON from the model.")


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
