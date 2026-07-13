"""
Persistent, cross-run call ticker so we stay under the free-tier limits of the
stock-image APIs. Each `python main.py` run is a fresh process, so the count is
kept on disk (config.API_USAGE_FILE) as a list of call timestamps per provider,
pruned to the longest window.

Free-tier limits (looked up 2026-07):
  Pexels  : 200 requests / hour AND 20,000 requests / month
            https://help.pexels.com/hc/en-us/articles/900005851863
  Pixabay : 100 requests / 60 seconds
            https://pixabay.com/api/docs/
  Unsplash: 50 requests / hour (demo tier)
            https://unsplash.com/documentation#rate-limiting

A call is allowed only if EVERY limit for the provider still has headroom; the
image step is best-effort, so a blocked call just means "no image this time".
"""

import json
import logging
import os
import time

import config

log = logging.getLogger(__name__)

# provider -> list of (max_calls, window_seconds)
# Wikipedia, Commons, and Openverse have no per-key quota; we self-limit to stay polite.
LIMITS = {
    "pexels": [(200, 3600), (20000, 30 * 24 * 3600)],
    "pixabay": [(100, 60)],
    "unsplash": [(50, 3600)],
    "wikipedia": [(100, 60)],
    "commons": [(100, 60)],
    "openverse": [(100, 60)],
}


def _count_recent(calls, window, now):
    return sum(1 for t in calls if now - t < window)


def _allowed(calls, limits, now):
    """Pure check: True iff every (max, window) limit still has room."""
    return all(_count_recent(calls, w, now) < m for m, w in limits)


def _load():
    try:
        with open(config.API_USAGE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(data):
    tmp = config.API_USAGE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, config.API_USAGE_FILE)  # atomic-ish; avoids torn writes


def allow(provider: str) -> bool:
    """Record and permit a call to `provider` if it's under all its limits.
    Otherwise log which limit is hit and return False (caller skips the call).
    ponytail: not locked -- fine for one batch process; add a lock if you run
    concurrent generators against the same key."""
    limits = LIMITS.get(provider, [])
    now = time.time()
    data = _load()
    longest = max((w for _, w in limits), default=0)
    calls = [t for t in data.get(provider, []) if now - t < longest]  # prune

    if not _allowed(calls, limits, now):
        used = ", ".join(f"{_count_recent(calls, w, now)}/{m} per {w}s" for m, w in limits)
        log.warning("%s free-tier limit reached (%s); skipping image call.", provider, used)
        data[provider] = calls
        _save(data)
        return False

    calls.append(now)
    data[provider] = calls
    _save(data)
    return True


def status() -> dict:
    """{provider: [(used, max, window_seconds), ...]} for a quick readout."""
    now = time.time()
    data = _load()
    out = {}
    for provider, limits in LIMITS.items():
        calls = data.get(provider, [])
        out[provider] = [(_count_recent(calls, w, now), m, w) for m, w in limits]
    return out


if __name__ == "__main__":
    now = 1000.0
    assert _allowed([now - 1] * 99, [(100, 60)], now) is True
    assert _allowed([now - 1] * 100, [(100, 60)], now) is False   # per-minute cap
    assert _allowed([now - 61] * 100, [(100, 60)], now) is True   # old calls pruned by window
    # Pexels: spread over a month so the hourly cap is fine but the monthly one blocks.
    month = [now - i * 100 for i in range(20000)]
    assert _allowed(month, [(200, 3600), (20000, 30 * 24 * 3600)], now) is False
    print("ratelimit.py self-check passed")
