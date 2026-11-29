"""Read Coursera's sitemap XML into a cached list of slugs.

Both the course mapper (`link`) and the expansion pass (`expand`) need the same
thing: download a sitemap once, keep the slugs under a path segment, and re-read
the cache on later runs. The only differences are the URL, the segment and
whether language variants are dropped.
"""

from __future__ import annotations

import re
from pathlib import Path

from .fetch import fetch_page
from .paths import CACHE_DIR

PROGRAM_SITEMAP_URL = "https://www.coursera.org/sitemap~www~specializations.xml"
PROGRAM_SITEMAP_CACHE = CACHE_DIR / "coursera-specializations.txt"
# Professional Certificates share the specialization page shape (a course list
# under `sdp-course-list-link`), but live in their own sitemap. The other entries
# there are `/certificates/...` marketing pages, so the marker filters them out.
PROCERT_SITEMAP_URL = "https://www.coursera.org/sitemap~www~certificates.xml"
PROCERT_SITEMAP_CACHE = CACHE_DIR / "coursera-professional-certificates.txt"
# Guided Projects are single, short products rather than bundles, but their reviews
# page renders the same hooks as a course, so they are scored. They are never mixed
# into the course leaderboard — that is a presentation rule, not a parsing one.
PROJECT_SITEMAP_URL = "https://www.coursera.org/sitemap~www~guided-projects.xml"
PROJECT_SITEMAP_CACHE = CACHE_DIR / "coursera-projects.txt"

_LOC = re.compile(r"<loc>([^<]+)</loc>")


def load_slugs(
    url: str,
    marker: str,
    cache_path: Path,
    fetch=fetch_page,
    refresh: bool = False,
    reject: re.Pattern[str] | None = None,
) -> list[str]:
    """Slugs under `marker`, cached to disk.

    `marker` includes its trailing slash (`/learn/`), so the slug is whatever
    follows it. `reject` drops variants that are not separate entries (language
    suffixes, in the course sitemap).
    """
    if not cache_path.exists() or refresh:
        xml = fetch(url)
        found = []
        for loc in _LOC.findall(xml):
            if marker not in loc:
                continue
            slug = loc.rsplit(marker, 1)[1].strip("/")
            if slug and (reject is None or not reject.search(slug)):
                found.append(slug)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text("\n".join(sorted(set(found))) + "\n", encoding="utf-8")

    return [
        line.strip()
        for line in cache_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def program_slugs(
    fetch=fetch_page,
    refresh: bool = False,
    cache_path: Path = PROGRAM_SITEMAP_CACHE,
) -> list[str]:
    """Specialization slugs: the list programs are discovered from.

    Expansion resolves certificates against it; discovery samples it in a spread
    order (stable hash) instead of from the top, because this list is sorted and a
    nightly walk from the start would never leave the first letters. One cache
    file, one download.
    """
    return load_slugs(
        PROGRAM_SITEMAP_URL,
        "/specializations/",
        cache_path,
        fetch=fetch,
        refresh=refresh,
    )


def procert_slugs(
    fetch=fetch_page,
    refresh: bool = False,
    cache_path: Path = PROCERT_SITEMAP_CACHE,
) -> list[str]:
    """Professional Certificate slugs, the second program source."""
    return load_slugs(
        PROCERT_SITEMAP_URL,
        "/professional-certificates/",
        cache_path,
        fetch=fetch,
        refresh=refresh,
    )


def project_slugs(
    fetch=fetch_page,
    refresh: bool = False,
    cache_path: Path = PROJECT_SITEMAP_CACHE,
) -> list[str]:
    """Guided Project slugs: the family the crawler scores but nothing expands."""
    return load_slugs(
        PROJECT_SITEMAP_URL,
        "/projects/",
        cache_path,
        fetch=fetch,
        refresh=refresh,
    )
