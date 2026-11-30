"""Grow data/sources.json from pages that already list courses.

The crawl list is curated, but two kinds of page hand out more of it:

  instructors  a teacher already indexed -> everything else they teach
  programs     the derived program index -> the courses of a bundle we publish

Programs carry no request cost: `groupings.json` already holds the membership, so
the lever just makes sure every course in a published bundle is queued. That is
the purposeful version of the instructor lever — a bundle someone chose to
publish, not everything a publisher ever taught.

Neither lever is "crawl Coursera": the sitemap has ~23k courses and this stays
explicit and small.

The nightly runs **programs** only. Instructor profiles are a catalogue rather than
a curriculum — one scored course hands over everything the person teaches — so that
lever stays manual (`--instructors`).

    cd pipeline
    python3 -m starisk.expand                 # report both levers, write nothing
    python3 -m starisk.expand --write         # extend data/sources.json
    python3 -m starisk.expand --programs      # one lever only
    python3 -m starisk.expand --limit 10      # at most 10 parent pages
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from .adapter import extract_instructor_courses
from .cache import CACHE_DIR, load_page, store_page
from .crawl import (
    SCORES_PATH,
    SOURCES_PATH,
    canonical_source,
    load_retired,
    normalize_source,
    write_atomic,
)
from .fetch import JITTER, fetch_page, jitter
from .groupings import read_index
from .sitemap import project_slug_set

INSTRUCTOR_URL = "https://www.coursera.org/instructor/{slug}"

DELAY = 1.5


def _page(key: str, url: str, fetch, delay, sleep, cache_dir) -> str | None:
    """Cached GET. Instructor profile pages are fetched once."""
    html = load_page(key, cache_dir)
    if html is not None:
        return html
    try:
        html = fetch(url)
    except Exception:  # noqa: BLE001 - a dead parent page is not fatal
        return None
    store_page(key, html, cache_dir)
    if delay:
        sleep(jitter(delay))
    return html


def indexed_instructors(scores: dict) -> dict[str, dict]:
    """Every person with a Coursera profile, once."""
    people: dict[str, dict] = {}
    for record in scores.values():
        for person in record.get("instructors") or []:
            slug = person.get("slug")
            if slug and slug not in people:
                people[slug] = person
    return people


PUBLISHERS_PATH = SCORES_PATH.parent / "publishers.json"


def read_publishers(path: Path = PUBLISHERS_PATH) -> set[str]:
    """The verified publisher slugs. A missing or broken file means an empty list."""
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    return set(data) if isinstance(data, dict) else set()


def _norm(value: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def publisher_candidates(scores: dict, known: set[str]) -> list[tuple[str, str]]:
    """Instructor slugs that look like their provider, outside the verified list.

    Coursera offers no flag for publisher accounts and calls every profile a
    `Person`, so a name that is the partner's name is the only automatic signal.
    It is a review queue, not a decision: each candidate still needs its profile
    read by hand before it joins `data/publishers.json`.
    """
    providers: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    for record in scores.values():
        provider = _norm(record.get("provider"))
        if not provider:
            continue
        for person in record.get("instructors") or []:
            # The site keys teachers by `page`; `slug` is Coursera's raw handle
            # (`~136048342`), which is a different string for the same account.
            key = person.get("page") or person.get("slug") or person.get("name")
            if not key:
                continue
            providers.setdefault(key, set()).add(provider)
            names.setdefault(key, person.get("name") or key)

    found = []
    for key, values in providers.items():
        if key in known:
            continue
        page = _norm(key)
        name = _norm(names[key])
        if any(page == value or name == value or name.startswith(value) for value in values):
            found.append((key, names[key]))
    return sorted(found)


def instructor_courses(
    slugs: list[str],
    fetch=fetch_page,
    delay: float = DELAY,
    sleep=time.sleep,
    cache_dir: Path = CACHE_DIR,
    offline: bool = False,
    projects: frozenset[str] = frozenset(),
) -> dict[str, list[str]]:
    """Course keys for these instructor profiles, keyed by instructor slug.

    A slug missing from the result could not be read. With `offline`, only the
    page cache is consulted — the same rule as `build_groupings`.
    """
    found: dict[str, list[str]] = {}
    for slug in slugs:
        key = f"instructor/{slug}"
        html = (
            load_page(key, cache_dir)
            if offline
            else _page(key, INSTRUCTOR_URL.format(slug=slug), fetch, delay, sleep, cache_dir)
        )
        if html is None:
            continue
        found[slug] = [
            canonical_source(f"learn/{course}", projects)
            for course in extract_instructor_courses(html)
        ]
    return found


def plan(
    scores: dict,
    existing=(),
    fetch=fetch_page,
    delay: float = 0.0,
    sleep=time.sleep,
    cache_dir: Path = CACHE_DIR,
    instructors: bool = False,
    programs: bool = False,
    limit: int | None = None,
    log=None,
    retired=(),
    program_index: dict | None = None,
    projects: frozenset[str] = frozenset(),
) -> tuple[dict[str, list[str]], list[str]]:
    """Work out which courses to add, and why.

    Returns `{key: [parents that linked it]}` plus printable report lines. Nothing
    here writes to `sources.json`; `main` does, only under `--write`. `log`, when
    given, receives each line as it happens (with progress), so a long run does
    not look frozen.
    """
    known = {normalize_source(source) for source in existing}
    found: dict[str, list[str]] = {}
    lines: list[str] = []
    budget = limit
    started = time.monotonic()

    def report(line: str, live: str | None = None) -> None:
        lines.append(line)
        if log:
            log(live or line)

    def progress(index: int, total: int, line: str) -> str:
        elapsed = time.monotonic() - started
        return f"[{index}/{total} {elapsed:5.1f}s] {line.strip()}"

    if instructors:
        people = indexed_instructors(scores)
        candidates = publisher_candidates(scores, read_publishers())
        if candidates:
            report(f"instructors: {len(candidates)} possible publisher account(s) to review:")
            for slug, name in candidates[:10]:
                report(f"  ? {name} ({slug})")
        report(f"instructors: {len(people)} indexed")
        visited = 0
        for index, (slug, person) in enumerate(people.items(), 1):
            if budget is not None and budget <= 0:
                report("  (budget reached)")
                break
            if budget is not None:
                budget -= 1
            html = _page(
                f"instructor/{slug}",
                INSTRUCTOR_URL.format(slug=slug),
                fetch,
                delay,
                sleep,
                cache_dir,
            )
            if not html:
                line = f"  miss   {person.get('name', slug)}"
                report(line, progress(index, len(people), line))
                continue
            visited += 1
            courses = extract_instructor_courses(html)
            for course in courses:
                found.setdefault(
                    canonical_source(f"learn/{course}", projects), []
                ).append(f"instructor:{slug}")
            line = f"  ok     {(person.get('name') or slug)[:52]:54} {len(courses)} courses"
            report(line, progress(index, len(people), line))
        report(f"  read {visited}/{len(people)} profiles")

    if programs:
        index = program_index if program_index is not None else read_index()
        links = 0
        for key, group in index.items():
            for course in group.get("courses") or []:
                links += 1
                found.setdefault(
                    canonical_source(course, projects), []
                ).append(f"program:{key}")
        report(f"programs: {len(index)} programs, {links} course links")

    new = {key: parents for key, parents in found.items() if key not in known}
    # A retired course must not come back through a profile that still lists it.
    gone = {key for key in new if key in retired}
    new = {key: parents for key, parents in new.items() if key not in gone}
    report("")
    report(
        f"linked {len(found)} courses | already listed "
        f"{len(found) - len(new) - len(gone)} | retired {len(gone)} | new {len(new)}"
    )
    if delay:
        requests = len(new) * 2  # reviews page + landing page, per D18
        # Jittered pauses average delay * (1 + JITTER/2), not the raw delay.
        average = delay * (1 + JITTER / 2)
        report(
            f"estimated crawl: {requests} requests, about {requests * average / 60:.1f} min "
            f"at {delay:g}s + jitter between requests"
        )
    return new, lines


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m starisk.expand",
        description="Grow data/sources.json from instructors and programs.",
    )
    parser.add_argument("--write", action="store_true", help="extend data/sources.json")
    parser.add_argument(
        "--instructors",
        action="store_true",
        help="use only the instructor lever",
    )
    parser.add_argument(
        "--programs",
        action="store_true",
        help="use only the program lever (no requests: reads groupings.json)",
    )
    parser.add_argument("--limit", type=int, help="visit at most this many parent pages")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    options = parse_args(argv)

    scores = (
        json.loads(SCORES_PATH.read_text(encoding="utf-8")) if SCORES_PATH.exists() else {}
    )
    sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8")) if SOURCES_PATH.exists() else []

    # No lever flag means both levers.
    chosen = options.instructors or options.programs

    new, _lines = plan(
        scores,
        existing=sources,
        delay=DELAY,
        instructors=options.instructors or not chosen,
        programs=options.programs or not chosen,
        limit=options.limit,
        log=lambda line: print(line, flush=True),
        retired=load_retired(),
        projects=project_slug_set(),
    )

    if not options.write:
        print("\nreport only. re-run with --write to add them to data/sources.json.")
        return 0

    merged = list(dict.fromkeys([*sources, *sorted(new)]))
    write_atomic(SOURCES_PATH, merged)
    print(f"\nwrote {len(merged)} sources to {SOURCES_PATH} ({len(new)} new)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
