"""
Fetch a relevant image for a video from a configurable list of sources
(config.IMAGE_SOURCES, default "pexels,pixabay,wikipedia"):

  - pexels / pixabay: free stock photos, need an API key (see .env.example).
  - wikipedia: the lead image of the best-matching Wikipedia article, no key --
    great for named people/places/things, and works with zero API keys.

We try the sources in order, and each query term in turn, until one returns a
hit. Everything here is best-effort: a missing key / no result / network error
just moves on, and if nothing hits the pipeline builds the video without images.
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


def _wikipedia_pick(data: dict):
    """Lead image of the top-ranked page in a MediaWiki search response, or None.
    Prefers the rasterized thumbnail (always a PNG/JPG) over the original, which
    can be an SVG that ffmpeg can't read."""
    pages = list(((data.get("query") or {}).get("pages") or {}).values())
    pages.sort(key=lambda p: p.get("index", 999))  # search rank
    for page in pages:
        src = (page.get("thumbnail") or {}).get("source") \
            or (page.get("original") or {}).get("source")
        if src:
            return src
    return None


def _search_wikipedia(query: str):
    # generator=search finds the best-matching article; pageimages returns its
    # lead image. No API key. namespace 0 = articles only (skip talk/category).
    q = urllib.parse.quote(query)
    url = ("https://en.wikipedia.org/w/api.php?action=query&format=json"
           f"&generator=search&gsrsearch={q}&gsrlimit=3&gsrnamespace=0"
           "&prop=pageimages&piprop=original|thumbnail&pithumbsize=1000")
    return _wikipedia_pick(_get_json(url, {}))


# name -> (search fn, is-available predicate). Keyless sources are always on.
_PROVIDERS = {
    "pexels": (_search_pexels, lambda: bool(config.PEXELS_API_KEY)),
    "pixabay": (_search_pixabay, lambda: bool(config.PIXABAY_API_KEY)),
    "wikipedia": (_search_wikipedia, lambda: True),
}


def _active_sources():
    """Sources from config.IMAGE_SOURCES (in order) that are usable right now."""
    out = []
    for name in config.IMAGE_SOURCES:
        entry = _PROVIDERS.get(name)
        if entry and entry[1]():
            out.append((name, entry[0]))
    return out


def source_names():
    """Human-readable names of the currently-usable image sources, in order.
    Used by the dashboard to show what's on."""
    return [name.capitalize() for name, _ in _active_sources()]


def _find_url(queries):
    """Try each active source (in config order) and each query; first hit wins."""
    sources = _active_sources()
    if not sources:
        log.info("No image sources available (check IMAGE_SOURCES / API keys); skipping.")
        return None

    for query in queries:
        if not query:
            continue
        for name, search in sources:
            if not ratelimit.allow(name):  # over the rate limit -- skip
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
        with _open(url) as resp:
            data = resp.read()
    except Exception as e:
        log.warning("Failed to download image %s: %s", url, e)
        return None
    if not data or not _looks_like_raster(data):
        # SVG / HTML error page / empty -> ffmpeg can't overlay it and a bad
        # input would fail the whole assemble, so skip rather than use it.
        log.warning("Skipping non-raster image from %s", url)
        return None
    with open(out_path, "wb") as f:
        f.write(data)
    return out_path


def _looks_like_raster(data: bytes) -> bool:
    """True unless the bytes look like SVG/XML/HTML (text) rather than a raster
    image. ffmpeg reads JPEG/PNG/WebP/GIF fine; it can't read SVG here."""
    head = data[:512].lstrip().lower()
    return not (head.startswith(b"<?xml") or head.startswith(b"<svg")
                or head.startswith(b"<!doctype") or head.startswith(b"<html"))


if __name__ == "__main__":
    # Offline self-check of the response parsers (no network / key needed).
    assert _pexels_pick({"photos": [{"src": {"large": "L", "medium": "M"}}]}) == "L"
    assert _pexels_pick({"photos": [{"src": {"medium": "M"}}]}) == "M"
    assert _pexels_pick({"photos": []}) is None
    assert _pixabay_pick({"hits": [{"largeImageURL": "L", "webformatURL": "W"}]}) == "L"
    assert _pixabay_pick({"hits": [{"webformatURL": "W"}]}) == "W"
    assert _pixabay_pick({"hits": []}) is None
    # Wikipedia: prefer thumbnail, fall back to original, respect search rank.
    assert _wikipedia_pick({"query": {"pages": {
        "5": {"index": 2, "original": {"source": "O2"}},
        "9": {"index": 1, "thumbnail": {"source": "T1"}}}}}) == "T1"
    assert _wikipedia_pick({"query": {"pages": {
        "5": {"index": 1, "original": {"source": "O"}}}}}) == "O"
    assert _wikipedia_pick({"query": {"pages": {}}}) is None
    assert _looks_like_raster(b"\xff\xd8\xff jpeg bytes") is True
    assert _looks_like_raster(b"<?xml version='1.0'?><svg>...") is False
    assert _looks_like_raster(b"  <svg xmlns=...") is False
    w = spread_windows(3, 30.0)
    assert w[0] == (0.0, 10.0) and w[1] == (10.0, 20.0), w
    assert w[2][0] == 20.0 and w[2][1] > 30.0, w  # last window runs to the end
    assert spread_windows(1, 12.0)[0][1] > 12.0
    print("images.py self-check passed")
