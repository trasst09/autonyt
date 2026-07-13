"""
Fetch a relevant image for a video from a configurable list of sources
(config.IMAGE_SOURCES, default "wikipedia,commons,openverse,pexels,pixabay,unsplash"):

  - wikipedia: the lead image of the best-matching Wikipedia article, no key --
    great for named people/places/things, and works with zero API keys.
  - commons: Wikimedia Commons' own media search, no key -- covers any topic with
    a Commons category/gallery, far more than just each article's one lead image.
  - openverse: openverse.org's CC-licensed image search, no key -- itself an
    aggregator over Flickr, Wikimedia Commons, museums, and more.
  - pexels / pixabay / unsplash: free stock photos, need an API key (see
    .env.example).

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


def _unsplash_pick(data: dict):
    """Best image URL from an Unsplash /search/photos response, or None."""
    results = data.get("results") or []
    if not results:
        return None
    urls = results[0].get("urls") or {}
    return urls.get("regular") or urls.get("small") or urls.get("full")


def _search_unsplash(query: str):
    q = urllib.parse.quote(query)
    url = f"https://api.unsplash.com/search/photos?query={q}&per_page=1&orientation=portrait"
    data = _get_json(url, {"Authorization": f"Client-ID {config.UNSPLASH_API_KEY}"})
    return _unsplash_pick(data)


def _openverse_pick(data: dict):
    """Best image URL from an Openverse /images response, or None."""
    results = data.get("results") or []
    if not results:
        return None
    return results[0].get("url") or results[0].get("thumbnail")


def _search_openverse(query: str):
    # Openverse itself aggregates CC-licensed images from many sources
    # (Flickr, Wikimedia Commons, museums, ...). No API key needed.
    q = urllib.parse.quote(query)
    url = f"https://api.openverse.org/v1/images/?q={q}&page_size=1"
    return _openverse_pick(_get_json(url, {}))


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


def _commons_pick(data: dict):
    """Best file URL from a Wikimedia Commons file-search response, or None.
    Prefers the rendered thumbnail (a raster PNG/JPG even for an SVG/PDF source
    file) over the raw file URL."""
    pages = list(((data.get("query") or {}).get("pages") or {}).values())
    pages.sort(key=lambda p: p.get("index", 999))  # search rank
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        src = info.get("thumburl") or info.get("url")
        if src:
            return src
    return None


def _search_commons(query: str):
    # Wikimedia Commons is the media library behind Wikipedia -- searching it
    # directly (rather than just each article's one lead image) covers far more
    # ground: any topic with a Commons category/gallery, not just an article match.
    # No API key. namespace 6 = File: (media only).
    q = urllib.parse.quote(query)
    url = ("https://commons.wikimedia.org/w/api.php?action=query&format=json"
           f"&generator=search&gsrsearch={q}&gsrlimit=3&gsrnamespace=6"
           "&prop=imageinfo&iiprop=url&iiurlwidth=1000")
    return _commons_pick(_get_json(url, {}))


# name -> (search fn, is-available predicate). Keyless sources are always on.
_PROVIDERS = {
    "pexels": (_search_pexels, lambda: bool(config.PEXELS_API_KEY)),
    "pixabay": (_search_pixabay, lambda: bool(config.PIXABAY_API_KEY)),
    "unsplash": (_search_unsplash, lambda: bool(config.UNSPLASH_API_KEY)),
    "wikipedia": (_search_wikipedia, lambda: True),
    "commons": (_search_commons, lambda: True),
    "openverse": (_search_openverse, lambda: True),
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


def cue_windows(script_text: str, duration: float, cues: list, hold_seconds: float = None) -> list:
    """Time each image to where its `cue` phrase appears in the narration, so it
    comes ON screen when the script calls for it -- then back OFF again after
    `hold_seconds` (default config.IMAGE_HOLD_SECONDS), leaving a blank gap
    until the next cue rather than covering the video contiguously. If the next
    image's cue arrives sooner than that, this one is cut off then instead (no
    overlap). `cues` is one phrase per image (same length/order). A cue that's
    empty or not found falls back to even spacing by its position. The first
    image always starts at 0 (top never blank at the open).
    """
    n = len(cues)
    if n == 0:
        return []
    dur = max(duration, 0.1)
    hold = config.IMAGE_HOLD_SECONDS if hold_seconds is None else hold_seconds
    total = max(len(script_text or ""), 1)
    low = (script_text or "").lower()

    starts = []
    for i, cue in enumerate(cues):
        c = (cue or "").strip().lower()
        pos = low.find(c) if c else -1
        frac = (pos / total) if pos >= 0 else (i / n)  # script position, else even
        starts.append(min(frac * dur, dur))
    starts[0] = 0.0
    for i in range(1, n):  # keep the narration order; never jump backwards
        if starts[i] <= starts[i - 1]:
            starts[i] = min(starts[i - 1] + 0.5, dur)

    wins = []
    for i in range(n):
        s = starts[i]
        next_s = starts[i + 1] if i < n - 1 else dur
        e = min(next_s, s + hold)
        if e >= dur - 0.01:  # reaches the tail -- pad so rounding can't clip the last frame
            e += 0.5
        wins.append((round(s, 3), round(max(e, s + 0.5), 3)))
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
    assert _unsplash_pick({"results": [{"urls": {"regular": "R", "small": "S"}}]}) == "R"
    assert _unsplash_pick({"results": [{"urls": {"small": "S"}}]}) == "S"
    assert _unsplash_pick({"results": []}) is None
    assert _openverse_pick({"results": [{"url": "U", "thumbnail": "T"}]}) == "U"
    assert _openverse_pick({"results": [{"thumbnail": "T"}]}) == "T"
    assert _openverse_pick({"results": []}) is None
    # Wikipedia: prefer thumbnail, fall back to original, respect search rank.
    assert _wikipedia_pick({"query": {"pages": {
        "5": {"index": 2, "original": {"source": "O2"}},
        "9": {"index": 1, "thumbnail": {"source": "T1"}}}}}) == "T1"
    assert _wikipedia_pick({"query": {"pages": {
        "5": {"index": 1, "original": {"source": "O"}}}}}) == "O"
    assert _wikipedia_pick({"query": {"pages": {}}}) is None
    # Commons: prefer thumburl, fall back to url, respect search rank.
    assert _commons_pick({"query": {"pages": {
        "5": {"index": 2, "imageinfo": [{"url": "O2"}]},
        "9": {"index": 1, "imageinfo": [{"thumburl": "T1"}]}}}}) == "T1"
    assert _commons_pick({"query": {"pages": {
        "5": {"index": 1, "imageinfo": [{"url": "O"}]}}}}) == "O"
    assert _commons_pick({"query": {"pages": {}}}) is None
    assert _looks_like_raster(b"\xff\xd8\xff jpeg bytes") is True
    assert _looks_like_raster(b"<?xml version='1.0'?><svg>...") is False
    assert _looks_like_raster(b"  <svg xmlns=...") is False
    # cue_windows: images land where their cue appears, in order, first at 0.
    script = "First we talk about apples. Then oranges show up. Finally bananas win."
    cues = ["apples", "oranges", "bananas"]
    w = cue_windows(script, 30.0, cues, hold_seconds=100.0)  # generous hold -> old contiguous behavior
    assert w[0][0] == 0.0, w                       # first image opens the video
    assert w[1][0] > w[0][0] and w[2][0] > w[1][0], w  # ordered by script position
    assert w[2][1] > 30.0, w                       # padded so it still holds to the very end
    assert w[0][1] == w[1][0], w                   # contiguous when hold outlasts the gap
    # a short hold instead lets each image go OFF screen before the next comes on
    w3 = cue_windows(script, 30.0, cues, hold_seconds=1.0)
    assert w3[0][1] - w3[0][0] <= 1.0 + 1e-6, w3    # capped to the hold duration
    assert w3[0][1] <= w3[1][0], w3                 # gap (or exact touch), never overlapping
    assert w3[2][1] < 30.0, w3                      # even the last image can end before the video does
    # missing cue falls back but order/first-at-0 still hold
    w2 = cue_windows(script, 30.0, ["apples", "zzz not in script", "bananas"])
    assert w2[0][0] == 0.0 and w2[2][0] >= w2[1][0], w2
    assert cue_windows("", 10.0, []) == []
    print("images.py self-check passed")
