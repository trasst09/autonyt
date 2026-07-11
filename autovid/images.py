"""
Fetch a relevant stock image for a video from Pexels and/or Pixabay.

Both are free with an API key (see .env.example). We try Pexels first, then
Pixabay, and try each query term in turn (e.g. the specific idea title, then
the broad topic) until one returns a hit. Everything here is best-effort: any
missing key / no result / network error just returns None and the pipeline
builds the video without a top image.
"""

import logging
import os
import urllib.parse
import urllib.request

import config
import ratelimit

log = logging.getLogger(__name__)

_TIMEOUT = 15
# Both the Pexels API and Pixabay's image CDN 403 the default "Python-urllib"
# User-Agent, so present a normal browser one.
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def _open(url: str, headers: dict = None):
    h = {"User-Agent": _UA}
    if headers:
        h.update(headers)
    return urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=_TIMEOUT)


def _get_json(url: str, headers: dict) -> dict:
    with _open(url, headers) as resp:
        import json
        return json.loads(resp.read().decode("utf-8"))


def _pexels_pick(data: dict):
    """Best image URL from a Pexels /v1/search response, or None."""
    photos = data.get("photos") or []
    if not photos:
        return None
    src = photos[0].get("src") or {}
    return src.get("large") or src.get("medium") or src.get("original")


def _pixabay_pick(data: dict):
    """Best image URL from a Pixabay response, or None."""
    hits = data.get("hits") or []
    if not hits:
        return None
    return hits[0].get("largeImageURL") or hits[0].get("webformatURL")


def _search_pexels(query: str):
    q = urllib.parse.quote(query)
    url = f"https://api.pexels.com/v1/search?query={q}&per_page=1&orientation=landscape"
    data = _get_json(url, {"Authorization": config.PEXELS_API_KEY})
    return _pexels_pick(data)


def _search_pixabay(query: str):
    q = urllib.parse.quote(query)
    url = (f"https://pixabay.com/api/?key={config.PIXABAY_API_KEY}&q={q}"
           f"&image_type=photo&per_page=3&safesearch=true")
    return _pixabay_pick(_get_json(url, {}))


def _find_url(queries):
    """Try each provider (that has a key) and each query; first hit wins."""
    providers = []
    if config.PEXELS_API_KEY:
        providers.append(("pexels", _search_pexels))
    if config.PIXABAY_API_KEY:
        providers.append(("pixabay", _search_pixabay))
    if not providers:
        log.info("No PEXELS_API_KEY or PIXABAY_API_KEY set; skipping top image.")
        return None

    for query in queries:
        if not query:
            continue
        for name, search in providers:
            if not ratelimit.allow(name):  # over the free-tier limit -- skip
                continue
            try:
                url = search(query)
            except Exception as e:  # network / auth / bad JSON -- non-fatal
                log.warning("%s image search failed for %r: %s", name, query, e)
                continue
            if url:
                log.info("Found %s image for %r", name, query)
                return url
    return None


def fetch_many(queries, out_prefix: str) -> list:
    """Fetch one image per query (each is a single search term, no fallback
    chaining). Returns the downloaded paths for the successful ones, in order."""
    paths = []
    for i, q in enumerate(queries):
        if not q:
            continue
        path = f"{out_prefix}_{i}.jpg"
        if fetch([q], path):
            paths.append(path)
    return paths


def spread_windows(count: int, duration: float) -> list:
    """`count` contiguous (start, end) time windows over the runtime. The last
    one runs long so the final image stays on screen until the video ends."""
    slot = max(duration, 0.1) / max(count, 1)
    wins = []
    for i in range(count):
        start = i * slot
        end = (i + 1) * slot if i < count - 1 else duration + 5
        wins.append((round(start, 3), round(end, 3)))
    return wins


def fetch(queries, out_path: str):
    """Download a relevant image to out_path. `queries` is an ordered list of
    search terms (most specific first). Returns out_path on success, else None."""
    if isinstance(queries, str):
        queries = [queries]
    url = _find_url(queries)
    if not url:
        return None
    try:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with _open(url) as resp, open(out_path, "wb") as f:
            f.write(resp.read())
    except Exception as e:
        log.warning("Failed to download image %s: %s", url, e)
        return None
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        return None
    return out_path


if __name__ == "__main__":
    # Offline self-check of the response parsers (no network / key needed).
    assert _pexels_pick({"photos": [{"src": {"large": "L", "medium": "M"}}]}) == "L"
    assert _pexels_pick({"photos": [{"src": {"medium": "M"}}]}) == "M"
    assert _pexels_pick({"photos": []}) is None
    assert _pixabay_pick({"hits": [{"largeImageURL": "L", "webformatURL": "W"}]}) == "L"
    assert _pixabay_pick({"hits": [{"webformatURL": "W"}]}) == "W"
    assert _pixabay_pick({"hits": []}) is None
    w = spread_windows(3, 30.0)
    assert w[0] == (0.0, 10.0) and w[1] == (10.0, 20.0), w
    assert w[2][0] == 20.0 and w[2][1] > 30.0, w  # last window runs to the end
    assert spread_windows(1, 12.0)[0][1] > 12.0
    print("images.py self-check passed")
