"""Move products filed under the wrong family to their canonical key.

Coursera serves a Guided Project at both `/projects/<slug>` and `/learn/<slug>`
(the second redirects), and bundle pages link project members under `/learn/`.
Before the family test existed, those members were crawled and stored as courses,
so the same product could end up with two keys and a wrong `type`.

This is the one-off repair for data that is already on disk:

    cd pipeline
    python3 -m starisk.rekey              # report only
    python3 -m starisk.rekey --check      # confirm each alias redirects first
    python3 -m starisk.rekey --write      # rewrite sources, scores and groupings

Nothing is re-crawled: a moved record keeps its `scrapedAt`. Where both keys
exist, the fresher record wins and the other is dropped, so one product ends up
with one row. `groupings.json` members are rewritten too, because they are
foreign keys into `scores.json` and a stale member would read as unread.

Run it where the data lives (the crawl server). The next `groupings` rebuild
should produce the same member keys; if it does, the repair is done.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .crawl import SCORES_PATH, SOURCES_PATH, canonical_source, type_of, write_atomic
from .fetch import HEADERS, jitter
from .groupings import GROUPINGS_PATH
from .sitemap import (
    PROJECT_SITEMAP_CACHE,
    PROJECT_SLUGS_MAX_AGE_DAYS,
    project_slug_set,
    project_slugs,
)

COURSERA = "https://www.coursera.org"


@dataclass(frozen=True)
class Move:
    """One key that belongs to the other family."""

    old: str
    new: str
    merged: bool  # the target key already had a record


def _fresher(first: dict, second: dict) -> dict:
    """Whichever record was scraped later. ISO stamps compare as strings."""
    return (
        second
        if str(second.get("scrapedAt") or "") > str(first.get("scrapedAt") or "")
        else first
    )


def _target(key: str, projects: frozenset[str], blocked: frozenset[str]) -> str:
    return key if key in blocked else canonical_source(key, projects)


def rekey_scores(
    scores: dict, projects: frozenset[str], blocked: frozenset[str] = frozenset()
) -> tuple[dict, list[Move]]:
    """Rewrite score keys, merging duplicates at the earliest position.

    Position is arrival order (the "newest" sort), so a moved record keeps the
    slot of the first key it had. A merge keeps the fresher parse: two crawls of
    one product are not a disagreement, just a later look.
    """
    best: dict[str, dict] = {}
    order: list[str] = []
    moves: list[Move] = []

    for key, record in scores.items():
        target = _target(key, projects, blocked)
        if target != key:
            # The record carries its own key twice: the front trusts `type` over the
            # prefix, and every page links `slug`. A rename that leaves them behind
            # is a record that still calls itself a course.
            record = {**record, "type": type_of(target), "slug": target}
        if target not in best:
            order.append(target)
            best[target] = record
        else:
            best[target] = _fresher(best[target], record)
        if target != key:
            moves.append(Move(key, target, merged=target in scores))

    return {target: best[target] for target in order}, moves


def rekey_sources(
    sources: list[str], projects: frozenset[str], blocked: frozenset[str] = frozenset()
) -> list[str]:
    """Rewrite the queue, dropping an alias when its target is already listed."""
    return list(dict.fromkeys(_target(source, projects, blocked) for source in sources))


def rekey_groupings(
    groupings: dict, projects: frozenset[str], blocked: frozenset[str] = frozenset()
) -> dict:
    """Rewrite program members. A member is a foreign key, so it must match scores."""
    out = {}
    for key, group in groupings.items():
        courses = list(
            dict.fromkeys(
                _target(member, projects, blocked) for member in group.get("courses") or []
            )
        )
        out[key] = {**group, "courses": courses}
    return out


def migrate(
    sources: list[str],
    scores: dict,
    groupings: dict,
    projects: frozenset[str],
    blocked: frozenset[str] = frozenset(),
) -> tuple[list[str], dict, dict, list[Move]]:
    """The whole repair, pure: report what moved without touching a file."""
    new_sources = rekey_sources(sources, projects, blocked)
    new_scores, moves = rekey_scores(scores, projects, blocked)
    new_groupings = rekey_groupings(groupings, projects, blocked)
    return new_sources, new_scores, new_groupings, moves


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Keep the 3xx instead of following it: the Location header is the answer."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def redirects_to_project(slug: str, opener=None, timeout: float = 25) -> bool:
    """Does `/learn/<slug>` still redirect to `/projects/<slug>`?

    The sitemap is the evidence; this is the confirmation that Coursera still
    aliases the slug today, so a migration is a rename and not a guess. One
    request per moved key.
    """
    opener = opener or urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(f"{COURSERA}/learn/{slug}", headers=HEADERS)
    try:
        opener.open(request, timeout=timeout)
        return False
    except urllib.error.HTTPError as error:
        if error.code not in (301, 302, 303, 307, 308):
            return False
        location = (error.headers.get("Location") or "").strip()
        return location.rstrip("/").endswith(f"/projects/{slug}")
    except Exception:  # noqa: BLE001 - an unverifiable key is not migrated
        return False


def _read(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m starisk.rekey",
        description="Move Guided Projects filed under learn/ to projects/.",
    )
    parser.add_argument("--write", action="store_true", help="rewrite the data files")
    parser.add_argument(
        "--check",
        action="store_true",
        help="confirm each /learn/ alias redirects to /projects/ (one request each)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.5,
        help="seconds between --check requests (default 1.5, plus jitter)",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    options = parse_args(argv)
    projects = project_slug_set()
    if not projects:
        # A person ran this command, so one request is fair; the crawl never
        # downloads the index on its own. This is also what makes the repair
        # usable on a laptop, where the cache lives somewhere else entirely.
        print(f"no projects sitemap cached at {PROJECT_SITEMAP_CACHE}; downloading it ...", flush=True)
        try:
            projects = frozenset(
                project_slugs(max_age_days=PROJECT_SLUGS_MAX_AGE_DAYS)
            )
        except Exception as error:  # noqa: BLE001 - report it, do not traceback
            print(f"could not read the projects sitemap: {error}", flush=True)
            return 1
        if not projects:
            print("the projects sitemap is empty; nothing to compare against.", flush=True)
            return 1
        print(f"  {len(projects):,} project slug(s) read", flush=True)

    sources = _read(SOURCES_PATH, [])
    scores = _read(SCORES_PATH, {})
    groupings = _read(GROUPINGS_PATH, {})

    _, _, _, moves = migrate(sources, scores, groupings, projects)

    if not moves:
        print("nothing to rekey: every key already names its family.")
        return 0

    blocked: set[str] = set()
    if options.check:
        # One request per alias, paced like the crawl. The loop is the long part
        # of this command, so it says where it is instead of looking hung.
        total = len(moves)
        print(
            f"checking {total} alias(es), {options.delay:g}s + jitter apart "
            f"(~{total * options.delay * 1.25:.0f}s) ...",
            flush=True,
        )
        for index, move in enumerate(moves, 1):
            slug = move.old.split("/", 1)[1]
            ok = redirects_to_project(slug)
            if not ok:
                blocked.add(move.old)
            print(
                f"  check  {index}/{total}  {move.old}  "
                f"{'ok' if ok else 'no redirect'}",
                flush=True,
            )
            if options.delay:
                time.sleep(jitter(options.delay))

    new_sources, new_scores, new_groupings, moves = migrate(
        sources, scores, groupings, projects, frozenset(blocked)
    )

    for move in moves:
        note = " (merged)" if move.merged else ""
        print(f"  move   {move.old} -> {move.new}{note}", flush=True)
    for key in sorted(blocked):
        print(f"  keep   {key}  (Coursera no longer redirects it)", flush=True)

    print(
        f"\n{len(moves)} key(s) to move, {len(blocked)} unverified, "
        f"{len(scores)} records, {len(sources)} sources.",
        flush=True,
    )

    if not moves:
        print("nothing to move: every candidate was unverified.", flush=True)
        return 0

    if not options.write:
        print("report only. re-run with --write to repair the data files.", flush=True)
        return 0

    write_atomic(SCORES_PATH, new_scores)
    write_atomic(SOURCES_PATH, new_sources)
    write_atomic(GROUPINGS_PATH, new_groupings)
    print(f"wrote {SCORES_PATH}, {SOURCES_PATH} and {GROUPINGS_PATH}")
    print("next: let the next groupings rebuild confirm the member keys.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
