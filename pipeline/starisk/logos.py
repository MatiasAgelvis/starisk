"""Self-host the provider logos.

Coursera serves course images through a third-party image proxy. Hotlinking it
means every visitor's IP reaches Coursera's CDN, one URL change breaks every logo
at once, and we get no cache headers. So: download each *unique* provider image
once, keep the bytes, and point `scores.json` at the local copy.

No transcoding. The originals are ~160x60 PNGs of a few KB — smaller than the
HTTP overhead of the page that shows them — and re-encoding would drag a
non-stdlib encoder into a pipeline that is deliberately stdlib-only.

    cd pipeline
    python3 -m starisk.logos             # fetch whatever is missing
    python3 -m starisk.logos --force     # re-download everything
    python3 -m starisk.logos --prune     # drop lockups the square marks replaced
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from .cache import CACHE_DIR as PAGE_CACHE
from .cache import load_page
from .crawl import SCORES_PATH, write_atomic
from .fetch import fetch_bytes, jitter
from .naming import IMAGE_PREFIX, stem

LOGO_DIR = Path(__file__).resolve().parents[2] / "web" / "public" / "logos"

# Images come from a CDN, but a burst of two hundred downloads is still a burst.
LOGO_DELAY = 0.5

# Extensions we are willing to store. Alpha matters: several provider marks are
# white-on-transparent, which is why JPEG is not a safe blanket choice.
_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
)


def sniff_extension(body: bytes) -> str | None:
    """Identify an image from its bytes. Returns None for anything unknown."""
    for signature, extension in _SIGNATURES:
        if body.startswith(signature):
            return extension
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return ".webp"
    if body[4:8] == b"ftyp" and body[8:12] in (b"avif", b"avis"):
        return ".avif"
    if body.lstrip()[:4] in (b"<svg", b"<?xm"):
        return ".svg"
    return None


# The partner mark in a course page header, not the 160x60 JSON-LD thumbnail.
_HEADER_LOGO = re.compile(r'<img src="(https://[^"]*coursera-university-assets[^"]*)"')


def header_logo_url(html: str) -> str | None:
    """The partner mark in a course page's header (not the JSON-LD thumbnail)."""
    match = _HEADER_LOGO.search(html)
    if match is None:
        return None
    return match.group(1).replace("&amp;", "&")


def _cached_header_logo(keys: list[str], cache_dir: Path) -> str | None:
    """A provider's header mark from any of its cached course pages, if present."""
    for key in keys:
        for candidate in (key, f"{key}.landing"):
            html = load_page(candidate, cache_dir)
            if not html:
                continue
            url = header_logo_url(html)
            if url:
                # The header copy carries w=28&h=28 sizing; ask for the asset
                # itself, as `logo_hires` does when it requests a dpr.
                return url.split("?", 1)[0]
    return None


def _is_remote(image: object) -> bool:
    return isinstance(image, str) and image.startswith(("http://", "https://"))


def _existing(out_dir: Path, stem: str) -> Path | None:
    for candidate in sorted(out_dir.glob(f"{stem}.*")):
        return candidate
    return None


def localize_images(
    scores: dict,
    fetch=fetch_bytes,
    out_dir: Path = LOGO_DIR,
    force: bool = False,
    log=print,
    delay: float = 0.0,
    sleep=time.sleep,
    cache_dir: Path = PAGE_CACHE,
) -> dict:
    """Download each unique provider logo and rewrite `image` to a local path.

    Fail-safe: a logo that cannot be fetched keeps its remote URL, so a bad
    download never blanks the site. If the JSON-LD lockup is missing, malformed
    or not a browser image (TIFF course photos), fall back to the partner header
    mark from a cached course page — the same source `logo_hires` uses. Idempotent:
    an existing file is reused unless `force` is set.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    # One download per provider: three DeepLearning.AI courses, one file.
    wanted: dict[str, str] = {}
    keys_by_name: dict[str, list[str]] = {}
    for key, record in scores.items():
        name = stem(record)
        keys_by_name.setdefault(name, []).append(key)
        image = record.get("image")
        if not _is_remote(image):
            continue
        wanted.setdefault(name, image)

    def download(url: str):
        try:
            body = fetch(url)
        except Exception as error:  # noqa: BLE001 - a logo must not stop the pipeline
            return None, None, error
        finally:
            # Pause even after a failure: the request still reached the CDN.
            if delay:
                sleep(jitter(delay))
        return body, sniff_extension(body), None

    resolved: dict[str, str] = {}
    for name, url in wanted.items():
        found = None if force else _existing(out_dir, name)
        if found is not None:
            resolved[name] = f"{IMAGE_PREFIX}{found.name}"
            continue

        body, extension, error = download(url)
        if extension is None:
            fallback = _cached_header_logo(keys_by_name.get(name, []), cache_dir)
            if fallback and fallback != url.split("?", 1)[0]:
                tried_body, tried_ext, tried_error = download(fallback)
                if tried_ext is not None:
                    body, extension, error = tried_body, tried_ext, None
                elif error is None:
                    error = tried_error

        if body is None:
            log(f"  ! logo failed ({name}): {error}")
            continue
        if extension is None:
            log(f"  ! logo skipped ({name}): unrecognised image format")
            continue

        path = out_dir / f"{name}{extension}"
        descriptor, temporary = tempfile.mkstemp(dir=out_dir, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(body)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        resolved[name] = f"{IMAGE_PREFIX}{path.name}"

    for record in scores.values():
        if not _is_remote(record.get("image")):
            continue
        name = stem(record)
        if name in resolved:
            record["image"] = resolved[name]

    return scores


def prune_base_logos(scores: dict, out_dir: Path = LOGO_DIR, log=print) -> int:
    """Delete the 160x60 lockups that the square marks have replaced.

    Only when both derived sizes exist — otherwise the lockup is the only mark the
    page has. Records are repointed at the tile file, so `image` never names a file
    that is not there.
    """
    variants = {"tile", "full"}
    by_image: dict[str, list[dict]] = {}
    for record in scores.values():
        image = record.get("image")
        if not isinstance(image, str) or not image.startswith(IMAGE_PREFIX):
            continue
        if Path(image).parent.name in variants:
            continue
        by_image.setdefault(image, []).append(record)

    removed = 0
    for image, group in by_image.items():
        name = stem(group[0])
        tile = _existing(out_dir / "tile", name)
        larger = _existing(out_dir / "full", name)
        base = out_dir / Path(image).name
        if not (tile and larger and base.exists()):
            continue

        base.unlink()
        removed += 1
        for record in group:
            record["image"] = f"{IMAGE_PREFIX}tile/{tile.name}"

    if removed:
        log(f"pruned {removed} base lockup(s)")
    return removed


def main(argv: list[str]) -> int:
    force = "--force" in argv
    prune = "--prune" in argv

    if not SCORES_PATH.exists():
        print(f"no scores yet. run the crawl first: {SCORES_PATH}")
        return 1

    scores = json.loads(SCORES_PATH.read_text(encoding="utf-8"))
    localize_images(scores, force=force, delay=LOGO_DELAY)
    if prune:
        prune_base_logos(scores)
    write_atomic(SCORES_PATH, scores)

    local = sum(1 for record in scores.values() if str(record.get("image", "")).startswith(IMAGE_PREFIX))
    print(f"logos: {local}/{len(scores)} local | dir: {LOGO_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
