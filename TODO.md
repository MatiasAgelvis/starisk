# TODO

Small, near-term work. The bigger threads — calibration, the dataset, the corpus
story — live in [`IDEAS.md`](IDEAS.md) with their reasoning and an order of work.
Shipped and rejected threads live in [`ARCHIVE.md`](ARCHIVE.md).

Current shape (2026-12-09): **6,724 records — 5,865 courses and 859 Guided
Projects — 4,233 scored, 2,491 with no written reviews, 0 errors, 1,442 programs,
9,307 sources listed, 2,573 queued, 10 retired.** The nightly moves these;
`pipeline/data/stats.json` has the counts it wrote.

## Blocked

- **Low-sample shrinkage is parked on a data gap, not code.** `w = 1 - e^(-n/k)`
  with `k = 5` moves only low-sample courses, but calibration can't judge it: 29
  labelled courses, 2 low-sample. The certificate set is exhausted — all 29 mapped
  credentials are labelled, and the 30 unmapped Coursera ones resolve to famous
  high-sample courses or to slugs absent from the corpus (checked 2026-12). Unblock
  by naming ~10 low-sample courses you took/audited outside the certificates, or
  accept n=2 and ship with the caveat.

## Front end

- **Teacher photos** are remote and lazy. If hotlinking becomes a privacy or
  breakage problem, localize them the way provider logos are: one file per person,
  downloaded during the crawl.
- **Guided Projects are past the "is that all?" threshold.** 859 are indexed and 586
  scored, against the dozen rows that kept them off the nav. They keep their own page,
  one line under the home leaderboard and a footer link; a nav slot (and maybe a
  teaser card) is now a layout question, not a data one.
- **Search** is the newest surface and the least settled: partial matching shows top
  results as you type, but the ranking is plain substring plus sort order. Worth a
  pass once there's evidence people use it.
- **The home page ships the whole course table.** `ScoreTable` paginates 25 rows at a
  time, but the island is serialized with every scored course: the Dec 8 build is
  5.2 MB of HTML (~590 KB gzipped) at ~5.3k courses, growing linearly toward 17k.
  Fine today; when it hurts, the fix is a slim row payload or server-side pages, not
  more client-side paging.
- **Dataset page leftovers.** `/data` now shows a "Data as of <date>" line (newest
  review read; also `asOf` in the JSON) with a link to request a re-read. What's
  left is a CSV dump and a copy-paste "cite this" line (version + date). An hour,
  per `IDEAS.md` I6.

## Pipeline

- **Alert on repeated `error` records.** Zero today; a run that produces several in
  a row means the markup moved. The nightly already notifies on failure, so this is
  a threshold inside the existing gate, not a new channel.
- **Optional pagination** (`?page=N`) if we ever want more than the first reviews
  page.
- **Score history over time** — git commits of `scores.json` already form a timeline.
  A query, once I7 exists.

## Coverage

Growth is paced by flags, not by whatever discovery happens to find: `add --courses`
samples the course sitemap, and the nightly reads `--new-courses` (80) new, the rest
of `--limit` (100) as refreshes, and `--project-limit` (60) projects. `expand` still
queues program members as a side effect of discovery. The course sitemap cache
re-downloads itself weekly (one request); `--refresh` forces it sooner. 9,307
sources listed against 6,724 records — the gap is courses listed but not read yet,
plus the 2,491 with no written reviews at all.

- **Program memberships drift slowly, and no program page is ever re-read.**
  Coursera usually replaces a course or ships a new program (which discovery finds),
  so real additions are rare. But neither `groupings --fetch` (it only fills *missing*
  pages) nor `expand --programs` re-reads an existing page, so once a bundle is
  fetched its membership is frozen. A full yearly refresh needs either a `--refetch`
  flag on `groupings` (re-download published program pages, with the movement guard
  still refusing widespread change) or clearing `cache/pages/specializations/*` and
  re-running `pipeline:seed-programs` (one night of requests).

- **Program coverage: 1,442 of 3,914 (1,168 specializations, 274 Professional
  Certificates).** Discovery samples both sitemaps at `DISCOVER_PER_RUN` — 100 a
  night since the surge — from one shared budget taken round-robin (when the smaller
  certificate list runs dry its share passes to specializations), in stable hash
  order so it spreads across each catalogue instead of stopping at `advanced-*`.
  It skips pages already in the cache, so the budget never goes to pages that
  fetched but never yielded a course list. Localized alias slugs
  (`.../analytique-des-donnees-google`) redirect to the canonical page; its JSON-LD
  `url` lets the build drop the duplicate. About 2,470 programs left: ~25 nights at
  100 a night, ~12 at `--discover-limit 200` (raise `--fetch-limit` to match). A bulk
  run belongs **where the cache lives** (the crawl server), not on a laptop:
  groupings is derived, and a rebuild from a partial cache diverges from the
  server's in hunks git cannot merge.
- **Teacher pages are only as good as the corpus.** 883 of 1,602 teachers have
  exactly one scored course and 502 have three or more, where the surface gets
  interesting. Growing that is a crawl problem, not a code one.
- Program aggregate *scoring* is done (groupings + the gap mark); what's missing is
  nothing at this level — see `IDEAS.md` I5 for what a program-level claim would
  need to be defensible.

## Product types

Coursera's sitemap index names every product family. What the corpus reads today,
and the gap to "all of them":

| Type | Path | Total | Status |
|---|---|---|---|
| Courses | `learn/*` | 22,767 | **in** — 5,865 read (3,647 scored) |
| Specializations | `specializations/*` | 3,606 | **in** — 1,168 discovered, expanded to members |
| Professional Certificates | `professional-certificates/*` | 308 | **in** — 274 read, aliases deduped |
| Guided Projects | `projects/*` | 2,188 | **in** — 859 read (586 scored), 60/night |
| MasterTrack | `mastertrack/*` | 30 | **out** — no course-list hook |
| Degrees | `degrees/*` | 63 | **out** — no course list or reviews |

Not products: `collections/*` (editorial groupings, ~412), `browse` / `explore` /
`eqp` (catalog and query pages), `about` / `articles` / `partners` / `instructors` /
`resources` / `enterprise` (site information).

- **Guided Projects are the biggest scoreable gap: 859 of 2,188 read.** Single,
  short products rather than bundles, but `/projects/<slug>/reviews` renders the same
  `review-table-card` hooks as a course, so they are scoreable. The pipeline reads 60
  a night (`--project-limit`); what remains is volume, not plumbing.
- **MasterTrack and Degrees are a different model.** No course list to expand and no
  written reviews to score, so they would need their own fields (institution,
  tuition, format) rather than the course pipeline.

### Implementation plan (open)

Order: Guided Projects first (scoreable today), then the two directory families.

**Guided Projects — a new crawl type, never mixed with courses.**

They are 1–2 hour products, not courses; a mixed leaderboard would rank
incomparable things. Leaning: separate type, separate listing.

1. **Crawler:** accept `projects/{slug}` in `normalize_source` / `_TYPES` /
   `reviews_url`, with `/projects/{slug}/reviews` (same `review-table-card` hooks —
   verified 20 cards on `getting-started-in-google-analytics`). **Done.**
2. **Discovery:** `project_slugs()` reads `guided-projects.xml`; `add --projects N`
   appends the next N in spread order, and the nightly runs it before the crawl.
   **Done**, at 60 a night (`--project-limit`). They get their own crawl quota
   instead of sharing `--limit`, because `expand` refills the course queue at
   roughly the crawl's own rate: a shared budget would never reach a project.
3. **Data:** `scores.json` gains `projects/*` records with the same score model.
   **Done** — 859 read, 586 scored.
4. **Site:** detail pages render via `[type]/[slug]`; the listing is `/projects`
   (`ScoreTable` with `noun="project"`), linked from one line under the home table
   and the footer. Still no top-nav tab; the list is now in the hundreds, so promotion
   is a layout decision. `findings`, `contested` and `buildFindings` are pinned to
   courses. **Done.**

Open: do project reviews join the calibration sample, or stay a separate
population? They are short and may rate differently.

**MasterTrack — separate from programs.**

No course list on the page and no written reviews; it is a graduate bundle.
Options: (a) rate from member courses if the page ever exposes them — it does not
today; (b) show only Coursera's pooled bundle rating; (c) directory entry, no
score. Needs its own type, not `groupings.json` programs.

Open: (a)/(b)/(c). Leaning (b) if the pooled rating is readable, else (c).

**Degrees — a different model.**

Institution, tuition, format, admissions; no reviews and no course list. At most a
directory entry with its own fields, not part of the scored corpus.

Open: include them at all? If yes, define the fields before coding.

**Settled**

- Every record carries an optional `type` (`course` by default, `project` for Guided
  Projects), read through `web/src/lib/family.js` — the front no longer infers the
  family from the key prefix.
- Separate pages, not a filter: `/programs`, `/projects`, and the course table.
- Coverage is a table in the nightly PR (`completeness.build()`), not a page: the
  `/coverage` route is gone, so `listed` vs `scored` per family is decided in
  `nightly.coverage_lines()`.

## V2 / later

- **Classify reviews** (quality vs policy vs praise) — **parked**, `IDEAS.md` I3.
- **SQLite as the pipeline store** — **parked**, `IDEAS.md` I7; the rot index
  (I10) waits on it.
- **SVG badges**, **compare two courses** — accepted, `IDEAS.md` I8, I9.
