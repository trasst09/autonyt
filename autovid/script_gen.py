"""
Calls Nemotron to:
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

from openai import OpenAI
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
    config.require_nemotron_key()
    return OpenAI(
        api_key=config.NEMOTRON_API_KEY,
        base_url=config.NEMOTRON_BASE_URL,
    )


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
        model=config.NEMOTRON_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
    )
    return resp.choices[0].message.content.strip()


def brainstorm_ideas(topic: str, count: int) -> list[str]:
    client = get_client()
    prompt = f"""You are brainstorming short-form video ideas (45-90 seconds when narrated)
for the broad topic: "{topic}".

Give me {count} distinct, specific sub-angles. Each should:
- Be narrow enough to explain fully in under 90 seconds
- Have a hook-worthy title (curiosity gap, surprising claim, or concrete question)
- Not overlap with the others

Respond ONLY with a JSON array of strings, nothing else. Example format:
["Why does inflation make everyone poorer at once?", "The 2008 crash, explained in one grocery store analogy"]
"""
    log.info("Brainstorming %d ideas for topic %r", count, topic)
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


def write_script(topic: str, idea_title: str) -> str:
    client = get_client()
    prompt = f"""Write a spoken narration script for a short-form video (TikTok/Shorts style,
45-90 seconds when read aloud, roughly 120-200 words).

Broad topic: {topic}
Specific angle: {idea_title}

Rules:
- Open with a hook in the first sentence (a question, surprising fact, or bold claim)
- Plain conversational spoken English, short sentences, no headers or bullet points
- End with a punchy one-line takeaway
- Output ONLY the narration text, nothing else (no title, no stage directions)
"""
    log.info("Writing script for idea: %r", idea_title)
    return _chat(client, prompt, temperature=0.8)


def generate_batch(topic: str, count: int) -> list[dict]:
    ideas = brainstorm_ideas(topic, count)
    batch = []
    for idea in ideas:
        script = write_script(topic, idea)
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
