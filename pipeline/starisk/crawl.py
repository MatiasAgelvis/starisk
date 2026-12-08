"""Crawl Coursera courses and write `data/scores.json`.

    cd pipeline
    python3 -m starisk.crawl                     # uses data/sources.json
    python3 -m starisk.crawl --force             # ignore freshness, refetch all
    python3 -m starisk.crawl --max-age 7         # refetch anything older than 7 days
    python3 -m starisk.crawl --limit 10          # budget: at most 10 fetches
    python3 -m starisk.crawl --offline           # re-score from cached pages, no requests
    python3 -m starisk.crawl --delay 3           # politer
    python3 -m starisk.crawl learn/machine-learning   # one-off source

Design notes:
- Two requests per course: the reviews page, then the landing page (D18). The
  reviews page is sorted "Most Helpful", which is the signal the model cares
  about; the landing page carries the teaching team and subjects.
- Fail-safe: a page that parses to zero reviews never overwrites a good record.
- Idempotent: sources are normalised and deduped, and records younger than
  `--max-age` are skipped without a request. So re-running is cheap.
- Ordered by staleness (never-scraped first, then oldest), so `--limit` makes
  progress across runs instead of re-doing the top of the list. `--new-limit`
  caps the never-read share, so a growth push still re-reads the oldest records.
- Retired courses (404/410) are recorded in `data/retired.json` and skipped from
  then on. A dead slug left in the queue is what makes a run spend its budget on
  the same missing courses forever; a course we already scored keeps its record,
  because the score was true on the day it was measured.
- Every fetched page is cached (gzipped), so an adapter fix can be re-scored with
  `--offline` instead of re-fetching the list.
- Atomic write: the file is replaced only once fully written.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .adapter import (
    REVIEW_CARD,
    extract_aggregate,
    extract_details,
    extract_landing,
    extract_reviews,
    identity_key,
    is_empty_reviews_page,
)
from .cache import CACHE_DIR, load_page, store_page
from .engine import CALIBRATED, course_score, peer_spread, review_spread
from .fetch import RateLimited, Retired, fetch_page, jitter
from .language import detect
from .naming import IMAGE_PREFIX, stem
from .paths import DATA_DIR
from .sitemap import project_slug_set

SOURCES_PATH = DATA_DIR / "sources.json"
SCORES_PATH = DATA_DIR / "scores.json"
RETIRED_PATH = DATA_DIR / "retired.json"
STATS_PATH = DATA_DIR / "stats.json"

DEFAULT_DELAY = 1.5

# Reviews move slowly; a month-old score is still honest. `--force` ignores this.
DEFAULT_MAX_AGE_DAYS = 30

# Below this, a score is a coin flip dressed as a number. The site says so.
LOW_SAMPLE = 15

# Long enough to hold most reviews whole; still an excerpt, not a repost.
TOP_REVIEW_LIMIT = 1200

# The families the crawler can score from a reviews page. The key prefix is the
# URL segment; the value is what records and the dataset call the family. A
# missing `type` on an older record means `course` (the only thing that existed).
SCORED_TYPES = {"learn": "course", "projects": "project"}


def type_of(key: str) -> str:
    return SCORED_TYPES.get(key.split("/", 1)[0], "course")


_SOURCE_PATTERN = re.compile(r"coursera\.org/([^/?#]+)/([^/?#]+)")


def normalize_source(source: str) -> str:
    """Accept a bare slug, a path, or a full Coursera URL.

    "learn/x", "/learn/x/", "https://www.coursera.org/learn/x" and
    ".../learn/x/reviews" all become "learn/x". A bare "x" is assumed to be a
    course (v1 is courses-only, D17), so it cannot silently produce a URL with
    no type segment.
    """
    match = _SOURCE_PATTERN.search(source)
    if match:
        return f"{match.group(1)}/{match.group(2)}"

    key = source.strip().strip("/")
    if key and "/" not in key:
        return f"learn/{key}"
    return key


def reviews_url(source: str) -> str:
    return f"https://www.coursera.org/{normalize_source(source)}/reviews"


def details_url(source: str) -> str:
    return f"https://www.coursera.org/{normalize_source(source)}"


def unique_sources(
    sources: list[str], projects: frozenset[str] | None = None
) -> list[str]:
    """Normalise and dedupe: a full URL, a bare slug and `/learn/x` are one course.

    Canonicalising first is what makes the dedupe complete: `/learn/x` and
    `/projects/x` are the same product, so they collapse to one key.
    """
    return list(dict.fromkeys(canonical_source(source, projects) for source in sources))


def canonical_source(source: str, projects: frozenset[str] | None = None) -> str:
    """The key a source must have: the family comes from the sitemap, not the link.

    Coursera serves a Guided Project at `/projects/<slug>` and at `/learn/<slug>`
    (which redirects), and bundle pages link project members under `/learn/`. So
    the path a slug arrived on is not evidence of what it points at; membership in
    the projects sitemap is. The two sitemaps do not overlap, so there is no
    ambiguous case to resolve.

    `projects` lets a caller pass the set once instead of reading it per source.
    """
    key = normalize_source(source)
    kind, _, slug = key.partition("/")
    if kind != "learn":
        return key
    known = project_slug_set() if projects is None else projects
    return f"projects/{slug}" if slug in known else key


def key_from_url(url: object) -> str | None:
    """`https://www.coursera.org/projects/x` -> `projects/x`; None otherwise."""
    if not isinstance(url, str):
        return None
    match = _SOURCE_PATTERN.search(url)
    if not match or match.group(1) not in SCORED_TYPES:
        return None
    return f"{match.group(1)}/{match.group(2)}"


def replace_source(sources: list[str], old: str, new: str) -> None:
    """Rename a queued key in place, keeping its position.

    Position is the staleness tiebreak and the "newest" index, so a re-key must
    not append. If the canonical key is already queued, the old entry is the
    duplicate and is dropped.
    """
    try:
        index = sources.index(old)
    except ValueError:
        return
    if new in sources:
        sources.pop(index)
    else:
        sources[index] = new


def migrate_family(
    scores: dict, projects: frozenset[str], blocked: frozenset[str] = frozenset()
) -> tuple[dict, list[tuple[str, str]]]:
    """Move records whose key names the wrong family, keeping arrival order.

    The queue can be canonicalised before a fetch, but a record already stored
    under the alias would then read as a new product: the crawl would fetch it
    again and leave two rows for one thing. So the scores move with the sources.

    A product that somehow has both keys is merged into the first position, and
    the fresher parse wins — two crawls of one product are a later look, not a
    disagreement. `blocked` is for a caller that has decided not to move a key.
    """
    out: dict = {}
    moved: list[tuple[str, str]] = []

    for key, record in scores.items():
        target = key if key in blocked else canonical_source(key, projects)
        if target != key:
            # The record names its key twice: the front trusts `type` over the
            # prefix, and every page links `slug`.
            record = {**record, "type": type_of(target), "slug": target}
            moved.append((key, target))

        existing = out.get(target)
        fresher = existing is None or str(record.get("scrapedAt") or "") > str(
            existing.get("scrapedAt") or ""
        )
        if fresher:
            out[target] = record

    return out, moved


def is_fresh(record: dict | None, now: datetime, max_age_days: float) -> bool:
    """Was this record scraped recently enough to skip?

    Failed records never count. A `no_reviews` record does: Coursera telling us
    a course has no written reviews is an observation about the course, not a
    failed parse, and it should age out of the queue like any other.
    """
    if not record or ("starisk" not in record and not record.get("no_reviews")):
        return False
    raw = record.get("scrapedAt")
    if not raw:
        return False
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (now - when) < timedelta(days=max_age_days)


def order_by_staleness(keys: list[str], scores: dict) -> list[str]:
    """Never-scraped first, then oldest first.

    Ordering matters once `--limit` is in play: a partial run should always make
    progress instead of re-fetching the head of the list every time.
    """

    def rank(key: str):
        raw = (scores.get(key) or {}).get("scrapedAt")
        return (0, "") if not raw else (1, raw)

    return sorted(keys, key=rank)


def prioritize_new(
    work: list[str],
    scores: dict,
    new_limit: int | None,
) -> list[str]:
    """Keep at most `new_limit` never-read courses at the head of the order.

    Growth and freshness compete for one budget: a deep queue of never-read keys
    otherwise wins every slot and no score is ever re-read. The cap makes the
    split a dial instead of a side effect of how much discovery happened to find.

    Projects are left where they are — they have their own quota, and counting
    them here would let the project queue shrink the course intake.
    """
    if new_limit is None:
        return work

    new, rest = [], []
    for key in work:
        never_read = not key.startswith("projects/") and not (scores.get(key) or {}).get(
            "scrapedAt"
        )
        (new if never_read else rest).append(key)
    return new[:new_limit] + rest + new[new_limit:]


def apply_budget(
    work: list[str],
    limit: int | None,
    project_limit: int | None = None,
) -> list[str]:
    """Take the budget, keeping Guided Projects on their own quota.

    The sitemap sampler and `expand` together queue more courses than the budget
    reads, so a single shared budget would never reach a project: every slot would
    go to a course. With `project_limit=None` the old behaviour is unchanged — one
    slice of the staleness order, whatever the family.
    """
    if project_limit is None:
        return work if limit is None else work[:limit]

    courses = [key for key in work if key.split("/", 1)[0] != "projects"]
    projects = [key for key in work if key.split("/", 1)[0] == "projects"]
    if limit is not None:
        courses = courses[:limit]
    return courses + projects[:project_limit]


def excerpt(text: str, limit: int = TOP_REVIEW_LIMIT) -> str:
    """Trim to `limit` characters without ending mid-word or mid-sentence.

    The dissent is the centrepiece of a course page; a review that stops at
    "…fee was pa" reads as broken. Prefer a sentence end in the second half of
    the window, else the last whole word, and mark the cut.
    """
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned

    window = cleaned[:limit]
    sentence = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if sentence >= limit * 0.5:
        return window[: sentence + 1].rstrip() + " …"

    space = window.rfind(" ")
    return (window[:space] if space > 0 else window).rstrip(" ,;:-—") + "…"


def _top_review(reviews: list[dict]) -> dict | None:
    """The most-upvoted critical review with a body, else the most-upvoted one.

    `kind` matters: when every critical review on the page is rating-only, the
    fallback is *praise*, and presenting that as the dissent is a lie. Five of
    the first 34 courses hit this.
    """
    if not reviews:
        return None

    with_text = [review for review in reviews if (review.get("text") or "").strip()]
    critical = [review for review in with_text if review["stars"] <= 3]

    if critical:
        top, kind = max(critical, key=lambda review: review["likes"]), "dissent"
    elif with_text:
        top, kind = max(with_text, key=lambda review: review["likes"]), "consensus"
    else:
        return None

    return {
        "kind": kind,
        "text": excerpt(top["text"]) or None,
        "stars": top["stars"],
        "likes": top["likes"],
    }


def score_page(html: str) -> dict | None:
    """Score one reviews page. Returns None when there is nothing to score.

    A page Coursera explicitly marks as having no written reviews is not a parse
    failure: it returns a metadata-only record with `no_reviews: True`, so the
    crawl can stop re-fetching it and the site can say why it has no score.
    """
    reviews = extract_reviews(html)
    details = extract_details(html)
    aggregate = extract_aggregate(html)
    coursera = aggregate["rating"] if aggregate["rating"] is not None else float("nan")

    record = {
        "title": details["title"],
        "provider": details["provider"],
        "description": details["description"],
        "image": details["image"],
        "coursera": None if coursera != coursera else round(coursera, 1),  # NaN -> None
    }

    # Tagged where the record is made, so a crawl invoked on its own produces the
    # same record the nightly's language pass would. That pass still runs, because
    # it also re-tags the back catalogue when the detector improves.
    language = detect(record["title"], record["description"])
    if language:
        record["language"] = language

    # Present on most course pages, missing on some. Omit rather than emit null.
    extras = {
        field: value
        for field, value in (
            ("reviews_total", aggregate["reviews_total"]),
            ("ratings_total", aggregate["ratings_total"]),
            ("rating_counts", aggregate["counts"]),
            ("level", details["level"]),
            ("enrollment", details["enrollment"]),
        )
        if value is not None
    }

    if not reviews:
        if not is_empty_reviews_page(html):
            return None
        record.update(extras)
        record["reviews"] = 0
        record["no_reviews"] = True
        return record

    record.update(
        {
            "starisk": round(
                course_score({"reviews": reviews, "coursera": coursera}, CALIBRATED), 1
            ),
            "spread": round(review_spread(reviews), 2),
            "spread_weighted": round(peer_spread(reviews, CALIBRATED), 2),
            "reviews": len(reviews),
            # The sample's own rating distribution, so a page can say "3 of 20 rated
            # it 3★ or lower, but none of them wrote a comment" instead of guessing.
            "review_counts": {
                str(star): count
                for star, count in sorted(Counter(r["stars"] for r in reviews).items())
            },
            "top_review": _top_review(reviews),
            "model": "sqrt-likes",
        }
    )
    record.update(extras)

    # JSON-LD reviews carry no like counts, so every weight collapses to 1.
    if REVIEW_CARD not in html:
        record["source"] = "jsonld"
    if len(reviews) < LOW_SAMPLE:
        record["low_sample"] = True

    return record


def landing_html(key: str, fetch, cache_dir: Path) -> str | None:
    """Instructors and subjects are nice to have; never fatal.

    Waits for the caller to throttle: the crawl sleeps before calling this.
    """
    try:
        landing = fetch(details_url(key))
    except RateLimited:
        raise
    except Exception:  # noqa: BLE001 - a missing landing page must not fail the course
        return None
    store_page(f"{key}.landing", landing, cache_dir)
    return landing


def load_retired(path: Path = RETIRED_PATH) -> dict:
    """Courses Coursera no longer serves, as observed by earlier runs.

    `{key: {"at", "reason", "had_score"}}`. Written by the crawl, never by hand —
    but deleting an entry is how you ask for a course to be tried again.
    """
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_retired(retired: dict, path: Path = RETIRED_PATH) -> None:
    write_atomic(path, dict(sorted(retired.items())))


def crawl(
    sources: list[str],
    fetch=fetch_page,
    existing: dict | None = None,
    delay: float = 0.0,
    now: datetime | None = None,
    sleep=time.sleep,
    max_age_days: float | None = None,
    limit: int | None = None,
    project_limit: int | None = None,
    new_limit: int | None = None,
    offline: bool = False,
    cache_dir: Path = CACHE_DIR,
    progress=None,
    retired: dict | None = None,
    problems: list[str] | None = None,
    projects: frozenset[str] | None = None,
) -> dict:
    """Fetch, score and merge. Returns the updated scores dict.

    `progress(done, total, key)` is called before each course, so a caller can
    draw a counter or a bar. `retired` is updated in place with the courses that
    turned out to be gone; `problems` collects one line per failure, because the
    journal is the only place a failed run can be diagnosed after the fact. The
    library prints nothing on its own.
    """
    scores = dict(existing or {})
    retired = {} if retired is None else retired
    moment = now or datetime.now(timezone.utc)
    stamp = moment.isoformat()

    def note(line: str) -> None:
        if problems is not None:
            problems.append(line)

    # Canonicalise the caller's list too, not just the work list: a project filed
    # under `/learn/` must leave `sources.json` under the key it is stored with.
    # The records move with it, or a fresh alias record would look like a new
    # product and be fetched a second time.
    known = project_slug_set() if projects is None else projects
    scores, _ = migrate_family(scores, known)
    sources[:] = unique_sources(sources, known)
    work = order_by_staleness(sources, scores)
    # Program pages have no written reviews of their own — Coursera renders the
    # widget of whichever course is selected — so fetching one as a course would
    # store that course's reviews under the program's key. Only the scored families
    # (courses, Guided Projects) are allowed through.
    skipped = [key for key in work if key.split("/", 1)[0] not in SCORED_TYPES]
    if skipped:
        work = [key for key in work if key.split("/", 1)[0] in SCORED_TYPES]
        note(
            f"skipped {len(skipped)} non-scorable source(s), e.g. {skipped[0]} "
            "(programs are not crawled as courses)"
        )
    # A retired course is gone for good, so it must not take a slot in the budget.
    if retired:
        work = [key for key in work if key not in retired]
    # Drop fresh records before taking the budget, so `total` is the work actually
    # about to happen rather than "the list". Staleness ordering already puts them
    # last, so this does not change which courses a `--limit` run picks.
    if max_age_days is not None:
        work = [key for key in work if not is_fresh(scores.get(key), moment, max_age_days)]
    work = prioritize_new(work, scores, new_limit)
    work = apply_budget(work, limit, project_limit)

    total = len(work)
    for index, key in enumerate(work, start=1):
        if progress:
            progress(index, total, key)

        url = reviews_url(key)

        landing = None
        rate_limited = None
        if offline:
            html = load_page(key, cache_dir)
            landing = load_page(f"{key}.landing", cache_dir)
            if html is None:
                # Offline is a re-parse mode, not a crawl. A page we never fetched
                # says nothing about the course, so leave the record alone instead
                # of writing an error stub for every queued source.
                continue
        else:
            try:
                html = fetch(url)
            except Retired as error:
                # The course is gone, not broken. Remember that and move on: asking
                # again every night is what pins the queue to the same dead slugs.
                retired[key] = {
                    "at": stamp,
                    "reason": str(error),
                    "had_score": "starisk" in (scores.get(key) or {}),
                }
                note(f"retired {key}: {error}")
                continue
            except RateLimited as error:
                # Stop the run. The next one starts with this course, because it is
                # the stalest one left.
                record = scores.get(key) or {}
                record["type"] = type_of(key)
                record["error"] = f"rate limited: {error}"
                scores[key] = record
                note(f"rate limited at {key}: {error}")
                break
            except Exception as error:  # noqa: BLE001 - one bad course must not stop the crawl
                record = scores.get(key) or {}
                record["type"] = type_of(key)
                record["error"] = f"fetch: {error}"
                scores[key] = record
                note(f"error {key}: fetch: {error}")
                continue
            store_page(key, html, cache_dir)
            if delay:
                sleep(jitter(delay))  # breathe between the reviews page and the landing page
            try:
                landing = landing_html(key, fetch, cache_dir)
            except RateLimited as error:
                # The reviews page is already cached and scoreable. Keep it, stop
                # the run, and let the next pass pick up the landing page.
                rate_limited = error

        # The family is a fact about the product, not about the link that led here:
        # a Guided Project is also served at `/learn/<slug>`, and bundle pages link
        # it that way. The landing page names the canonical path, so a disagreement
        # with the key's prefix moves the record to where it belongs. The slug must
        # match: only the family is corrected, so a stray JSON-LD node can never
        # rename a record to a different product.
        details = extract_details(landing) if landing else {}
        target = key
        canonical = key_from_url(details.get("url"))
        if canonical:
            kind, _, slug = canonical.partition("/")
            key_kind, _, key_slug = key.partition("/")
            if kind != key_kind and slug == key_slug:
                target = canonical

        result = score_page(html)
        if rate_limited and result is not None:
            result["landing_error"] = f"rate limited: {rate_limited}"
        previous = scores.get(target) or scores.get(key) or {}
        if result is None:
            # Never overwrite a good record with a failed parse.
            previous["type"] = type_of(target)
            previous["error"] = "no reviews parsed (markup changed?)"
            scores[target] = previous
            note(f"error {key}: no reviews parsed (markup changed?)")
        elif result.get("no_reviews") and "starisk" in previous:
            # Fail safe: a course that once had readable reviews should not lose
            # its score because Coursera is showing the empty state today.
            previous["type"] = type_of(target)
            previous["scrapedAt"] = previous.get("scrapedAt", stamp) if offline else stamp
            scores[target] = previous
        else:
            if landing:
                landing_data = extract_landing(landing)
                # The landing page is the description page: title, provider,
                # image and level live there. The reviews page sometimes carries
                # the site's boilerplate instead (seen on every specialization),
                # so the landing wins whenever it has something to say.
                for field in ("instructors", "categories"):
                    if landing_data.get(field):
                        result[field] = landing_data[field]
                for field in ("title", "provider", "image", "description", "level", "enrollment"):
                    if not details.get(field):
                        continue
                    if field == "description" and len(details[field]) <= len(result.get(field) or ""):
                        # Coursera caps the landing page's JSON-LD description at 500
                        # characters, cut mid-word, while the reviews page carries the
                        # full text. Whichever is longer wins.
                        continue
                    result[field] = details[field]

            # The reviews page carries neither the teaching team nor the subjects,
            # and its metadata can be missing or boilerplate. If the landing page
            # was unavailable (offline, or a transient failure), keep what the
            # last good parse found instead of erasing it.
            for field in (
                "title",
                "provider",
                "description",
                "image",
                "level",
                "enrollment",
                "instructors",
                "categories",
            ):
                if not result.get(field) and previous.get(field):
                    result[field] = previous[field]

            # Re-parsing a cached page is not a fresh scrape: keep the old stamp.
            keep_local_image(result, previous)
            stamped = previous.get("scrapedAt", stamp) if offline else stamp
            scores[target] = {
                **result,
                "type": type_of(target),
                "slug": target,
                "scrapedAt": stamped,
            }

        if target != key:
            # One product, one key: drop the alias and remember the move. The pages
            # are re-stored under the canonical key so the next run does not pay
            # two requests to re-learn the same fact.
            scores.pop(key, None)
            replace_source(sources, key, target)
            store_page(target, html, cache_dir)
            if landing:
                store_page(f"{target}.landing", landing, cache_dir)
            note(f"rekey {key} -> {target} (the landing page's canonical path)")

        if rate_limited:
            break
        # Offline is a re-parse: no requests, so there is nothing to be polite about.
        if delay and not offline:
            sleep(jitter(delay))

    return resolve_instructors(scores)


def resolve_instructors(scores: dict) -> dict:
    """Give a name-only instructor the identity of the same person elsewhere.

    Coursera links only some of a course's instructors, so the same teacher can
    arrive once with a profile and once without. Taking the known identity keeps
    one person on one page instead of splitting them in two.
    """
    known = {}
    for record in scores.values():
        for instructor in record.get("instructors") or []:
            if instructor.get("slug"):
                known.setdefault(identity_key(instructor["name"]), instructor)

    for record in scores.values():
        for instructor in record.get("instructors") or []:
            if instructor.get("slug"):
                continue
            match = known.get(identity_key(instructor["name"]))
            if match:
                instructor["slug"] = match["slug"]
                instructor["url"] = match["url"]
                instructor["page"] = match["page"]
    return scores


def keep_local_image(result: dict, previous: dict) -> None:
    """A re-parse must not undo `logos.py`.

    Pages only ever carry a remote image URL, so without this every crawl resets
    `image` and drops the self-hosted logo. Keep the local path while it still names
    the same provider; a provider change falls through, so the logo is fetched
    again instead of the page quietly showing someone else's mark.
    """
    local = previous.get("image")
    if not isinstance(local, str) or not local.startswith(IMAGE_PREFIX):
        return
    if stem({**previous, **result}) == Path(local).stem:
        result["image"] = local


def write_atomic(path: Path, data: dict | list) -> None:
    """Write JSON in one atomic replace, so a crash cannot truncate the file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def renamed_keys(before: dict, after: dict) -> list[tuple[str, str]]:
    """Keys that changed family during this run: a project filed as a course.

    Only a move between scored families counts. A key that was never a record
    before (a queued source that finally got crawled) is new, not renamed.
    """
    moved = []
    for key in before:
        if key in after or "/" not in key:
            continue
        kind, _, slug = key.partition("/")
        if kind not in SCORED_TYPES:
            continue
        for other in SCORED_TYPES:
            if other != kind and f"{other}/{slug}" in after:
                moved.append((key, f"{other}/{slug}"))
                break
    return moved


def build_stats(
    before: dict,
    after: dict,
    sources: list[str],
    retired: dict,
    moment: datetime,
    offline: bool = False,
) -> dict:
    """What this run did, in one small file.

    `scores.json` cannot say which records are new and which were re-read: both sit
    in arrival order. The run itself knows, so it says so here — and the site's
    crawl dashboard reads this file instead of the whole corpus and the crawl list.
    """
    counts = summarize(after)
    moved = renamed_keys(before, after)
    targets = {new for _, new in moved}
    return {
        "at": moment.isoformat(),
        "mode": "offline" if offline else "live",
        # A re-keyed product is not new; it was already in the corpus under a
        # wrong key. Counting it as added would inflate every run that repairs one
        # — and in a merge both keys were present, so the naive count is zero.
        "added": sum(1 for key in after if key not in before and key not in targets),
        "rekeyed": len(moved),
        "rescored": sum(
            1 for key in after if key in before and after[key] != before[key]
        ),
        "records": counts["records"],
        "scored": counts["scored"],
        "noReviews": counts["no_reviews"],
        "errors": counts["errors"],
        "listed": len(sources),
        # Courses in the list that have never produced a record. Tombstones are
        # not queue work: Coursera will not serve them again.
        "queued": sum(1 for key in sources if key not in after and key not in retired),
        "retired": len(retired),
    }


def summarize(scores: dict) -> dict:
    """The counts a run is judged by.

    `nightly.py` reads this back from the file the crawl just wrote, so the gate
    and the log line cannot disagree about what counts as an error.
    """
    return {
        "records": len(scores),
        "scored": sum(1 for record in scores.values() if "starisk" in record),
        "no_reviews": sum(1 for record in scores.values() if record.get("no_reviews")),
        "errors": sum(
            1 for record in scores.values() if record.get("error") or record.get("landing_error")
        ),
        "rate_limited": any(
            str(record.get("error", "")).startswith("rate limited")
            or str(record.get("landing_error", "")).startswith("rate limited")
            for record in scores.values()
        ),
    }


def parse_args(argv: list[str]) -> dict:
    parser = argparse.ArgumentParser(
        prog="python -m starisk.crawl",
        description="Fetch, score and merge Coursera course reviews.",
    )
    parser.add_argument(
        "sources",
        nargs="*",
        help="course slugs or URLs (default: data/sources.json)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY,
        help="minimum seconds between requests (jitter adds up to 50%%)",
    )
    parser.add_argument(
        "--max-age",
        type=float,
        default=float(DEFAULT_MAX_AGE_DAYS),
        dest="max_age",
        help="skip records younger than this many days",
    )
    parser.add_argument("--limit", type=int, help="fetch at most this many courses")
    parser.add_argument(
        "--project-limit",
        type=int,
        dest="project_limit",
        help="fetch at most this many Guided Projects, on top of --limit",
    )
    parser.add_argument(
        "--new-limit",
        type=int,
        dest="new_limit",
        help=(
            "read at most this many never-read courses; the rest of --limit "
            "refreshes the oldest records"
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="ignore freshness and refetch everything",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="re-score cached pages without making requests",
    )
    options = parser.parse_args(argv)

    return {
        "delay": options.delay,
        "max_age": 0.0 if options.force else options.max_age,
        "limit": options.limit,
        "project_limit": options.project_limit,
        "new_limit": options.new_limit,
        "offline": options.offline,
        "sources": options.sources or None,
    }


def progress_line(done: int, total: int, key: str, elapsed: float, width: int = 22) -> str:
    """One line of crawl progress: bar, position, ETA and the course in flight.

    Fixed-width on purpose: it is redrawn with `\r`, so every line must paint over
    the previous one without leaving debris.
    """
    filled = round(width * done / total) if total else width
    bar = "#" * filled + "-" * (width - filled)
    remaining = (elapsed / done) * (total - done) if done else 0.0
    return f"[{bar}] {done:>3}/{total}  {remaining:>5.0f}s left  {key[:44]:<44}"


def main(argv: list[str]) -> int:
    options = parse_args(argv)

    if options["sources"]:
        sources = options["sources"]
    elif SOURCES_PATH.exists():
        sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    else:
        sources = []

    listed = list(sources)
    known = project_slug_set()
    sources = unique_sources(sources, known)
    if not sources:
        print(f"no sources. add course slugs to {SOURCES_PATH}")
        return 1

    existing = (
        json.loads(SCORES_PATH.read_text(encoding="utf-8"))
        if SCORES_PATH.exists()
        else {}
    )

    moment = datetime.now(timezone.utc)
    # Offline means "re-parse what we already have": freshness is irrelevant.
    max_age = 0.0 if options["offline"] else options["max_age"]
    # The queue is canonicalised above, so freshness has to be read from the same
    # keys: a product whose record is stored under its alias is not new work.
    # `existing` stays untouched so the stats can report the move.
    migrated, _ = migrate_family(existing, known)
    fresh = (
        {key for key in sources if is_fresh(migrated.get(key), moment, max_age)}
        if max_age
        else set()
    )

    state = {"drawn": False, "done": 0, "problems": []}
    started = time.monotonic()
    interactive = sys.stdout.isatty()

    project_limit = options["project_limit"]
    if project_limit is None:
        planned = len(sources) - len(fresh)
        if options["limit"] is not None:
            planned = min(planned, options["limit"])
        subjects = f"{planned} course(s)"
    else:
        # Same split `apply_budget` makes, so the message is the work.
        projects = sum(1 for key in sources if key.startswith("projects/") and key not in fresh)
        courses = len(sources) - len(fresh) - projects
        if options["limit"] is not None:
            courses = min(courses, options["limit"])
        projects = min(projects, project_limit)
        planned = courses + projects
        subjects = f"{courses} course(s) + {projects} project(s)"
    if planned:
        verb = "re-parsing" if options["offline"] else "crawling"
        pause = (
            f", {options['delay']:g}s + jitter between requests"
            if options["delay"] and not options["offline"]
            else ""
        )
        print(f"{verb} {subjects} of {len(sources)} listed{pause}")

    def report(done, total, key):
        state["drawn"] = True
        state["done"] = done
        line = progress_line(done, total, key, time.monotonic() - started)
        if interactive:
            sys.stdout.write("\r" + line)
            sys.stdout.flush()
        else:
            # Redirected to a file or a CI log: one line per course, no carriage returns.
            print(line)

    retired = load_retired()
    known_retired = len(retired)

    scores = crawl(
        sources,
        existing=existing,
        delay=options["delay"],
        now=moment,
        max_age_days=max_age,
        limit=options["limit"],
        project_limit=options["project_limit"],
        new_limit=options["new_limit"],
        offline=options["offline"],
        progress=report,
        retired=retired,
        problems=state["problems"],
    )
    if state["drawn"] and interactive:
        sys.stdout.write("\n")
    write_atomic(SCORES_PATH, scores)
    if sources != listed:
        # Canonicalising is a data fix, not a side effect: a product filed under
        # `/learn/` must leave the queue under the same key it is stored with, or
        # the next run fetches the alias and re-learns the same fact forever.
        write_atomic(SOURCES_PATH, sources)
    if len(retired) > known_retired:
        write_retired(retired)
    # A run that read nothing (everything fresh, or rate-limited before the first
    # course) leaves the file alone: a stats-only commit every night would make
    # "did anything change?" unanswerable, the same reason demand keeps its stamp.
    if state["done"]:
        write_atomic(
            STATS_PATH,
            build_stats(
                existing,
                scores,
                sources,
                retired,
                moment,
                offline=options["offline"],
            ),
        )

    stats = summarize(scores)
    verb = "reparsed" if options["offline"] else "fetched"
    elapsed = time.monotonic() - started
    spent = f"{elapsed:.0f}s" if elapsed < 60 else f"{elapsed / 60:.1f} min"
    print(
        f"listed {len(sources)} | skipped fresh {len(fresh)} | {verb} {state['done']} "
        f"| records {stats['records']} | scored {stats['scored']} "
        f"| no reviews {stats['no_reviews']} | errors {stats['errors']} | {spent}"
    )
    for line in state["problems"]:
        print(line)
    if len(retired) > known_retired:
        print(
            f"retired {len(retired) - known_retired} course(s) Coursera no longer serves "
            f"-> {RETIRED_PATH}"
        )
    if stats["rate_limited"]:
        print(
            "stopped early: the host rate-limited us. Re-run later — it resumes at the "
            "stalest course, so nothing is repeated."
        )
    print(f"wrote {SCORES_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
