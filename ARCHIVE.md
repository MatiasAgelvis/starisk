# Archive

Threads and design notes from [`IDEAS.md`](IDEAS.md) whose work is done, or that
were rejected. Kept because the reasoning is reusable; **nothing here is a to-do**.

Anchors are stable, so older notes that link to an idea still resolve.

---

## I1 — The bookmarklet badge — **shipped**

A draggable `javascript:` link. On a Coursera page, clicking it reads
`location.pathname`, fetches the compact lookup, and injects a badge next to
Coursera's headline rating.

**Why it was the right first product:** no store, no manifest, no permissions
prompt, no publish cycle. A bookmarklet is the only distribution channel that
requires zero trust from a stranger, and it survives the MV3 tax entirely.

**What shipped:** `/data/badge.json` — five fields per course instead of the whole
record, against 3.45 MB (800 KB gzipped) for `scores.json`, which stays the dataset
download. `/request` is the same-origin write path (the edge function only answers
its own origin, and a JSON body from another site needs a preflight it doesn't
implement), and `/bookmarklet` keeps its source in `lib/` percent-encoded into the
drag target, exercised by `scripts/bookmarklet.test.mjs` against a stubbed DOM.

**Why it was viable at all:** Coursera sends `content-security-policy:
frame-ancestors 'self'` and nothing else — no `script-src`, no `connect-src`, no meta
CSP — so neither the `javascript:` URL nor a cross-origin fetch is restricted, and
both of our data endpoints answer `access-control-allow-origin: *`.

**Settled since**

- **Batch asks.** `PER_HOUR` was raised from 6 to 24 per visitor: Coursera's results
  page appends cards as you scroll, so one page can legitimately ask for a couple of
  dozen. The site-wide daily cap is the real ceiling on abuse.
- **Discovery.** It lives in the footer as *"The score, on Coursera's own pages."*
  Deliberately quiet: the site's tone is academic, and anything louder reads as
  SaaS. Revisit only if someone says they couldn't find it.

---

## I2 — Polarization, and the honest tierlist — **shipped**

`spread` and `spread_weighted` ship in every record; `/findings` plots the two star
distributions and the same scale side by side, and carries the quadrant view (score
on x, spread on y, four named cells at fixed 3.5 / 1.2 splits, with courses under 15
readable reviews left unlabelled). The leaderboard filters by the same cells, and
each course page says where it lands.

**Why:** it turns the model's worst weakness (one upvoted review owning a score)
into a measured quantity instead of a hidden failure. The "contested" cell is
precisely the phenomenon that started all of this.

**Caveats, measured**

- Noisy at 20 reviews. Label it a vibe, not a statistic.
- **The weighted spread is a trap.** Weighting by likes drags the mean onto the
  dominant review, so weighted std-dev *shrinks* when one review owns the score
  (measured: 1.63 → 0.44 sd after giving a 1★ review 100 likes). A bitterly
  contested course would look unanimous. Use the **unweighted** `spread` as the
  contention axis; keep `spread_weighted` as a curiosity.
- **The population confirms the thesis.** Every course page carries
  `rating_counts` (all ratings ever). Financial Markets: 32,334 ratings, of which
  **1.2%** are 1–2★, while the 20 reviews we read scatter with 1.84 sd. The
  upvoted minority really is ~1% of the population.

**Settled since**

- **The cells are colour-coded by meaning:** Consensus Good → success, Consensus
  Poor → error, Contested → warning, Divisive → info. A bad course is an error, not
  a warning; a contested one is a warning, not a settled failure. The order matches
  the quadrant grid (spread high on top, score low on the left).
- **The course-page badge shows the cell, not the number.** A std-dev is not
  something most readers can place, so the badge is just the label in its colour,
  with a quiet "What this means" link to `/findings#contested`.
- **The charts export.** `mise run web:export-findings` writes standalone SVGs with
  styles inlined as attributes and fonts embedded as base64, so they open outside
  the site and convert to PNG.

---

## I4 — The scatter — **shipped**

`/findings` is the finding: the histogram of both distributions on one axis
(with the empty low-rated zone boxed, and the share Starisk disagrees on), then
every course plotted on the same scale. That replaced a table of numbers with an
argument, which was the point.

The quadrant view was folded in rather than shipped as its own page: score on x,
spread on y, four named cells, courses under 15 readable reviews left unlabelled,
and the leaderboard filters on the same cells.

---

## I6 — Publish the dataset — **shipped**

`/data`, `/data/dataset.json`, and the flat companions `/data/courses.csv` and
`/data/programs.csv`, plus a copy-paste "cite this" line carrying the schema
version and the crawl date (`citation` in the JSON).

**Why:** nobody else has upvote-weighted Coursera review data. This is the one
thing here that outlives the website.

**Constraint:** **excerpts only** for review text. Other people's words, and the
risk/benefit is bad. Aggregates and the single most-upvoted critical excerpt are
enough. The dataset excludes review prose, descriptions, marks and photos.

**Shape, as built**

- JSON is the complete, nested form; CSV is the flat one. Courses and projects
  share one file (`type` distinguishes them); programs get their own, because they
  have members and a pooled rating rather than a course's shape.
- Star distributions expand to `rating1..5` / `review1..5` so a spreadsheet can read
  them without a parser. A missing field is empty, never zero.
- `/data/*` keeps CORS open and a five-minute cache; the CSV carries a UTF-8 BOM so
  Excel reads non-Latin titles.

---

## I8 — Embeddable SVG badges — **shipped**

`/badge/learn/machine-learning.svg`, one prerendered SVG per scored record
(`/badge/projects/<slug>.svg` too), built at deploy: the `pill` — ink label with the
favicon asterisk, score on the verdict colour. No JS, system fonts only (an SVG
inside `<img>` cannot fetch external assets).

**Why:** the bookmarklet only works on Coursera's pages. An SVG badge is a file
other people put on their own README, blog or site, and it links back.

**Shape, as built**

- Stable per-course URL, so it follows the score on every deploy; 6,226 files at
  ~1 KB each, cached under `/badge/*` (`max-age=3600`).
- Three renderer variants were prototyped: `pill`, `small` (name removed), `tiny`
  (mark + number). The endpoint ships `pill` only; the other two stay in
  `lib/badge-svg.js` for a finite score/verdict grid if the file count ever bites.
  A grid is possible because their pixels depend only on score and verdict — the
  course title lives in `<title>`, not the visual.
- Course pages carry a collapsed "Embed this score" snippet (badge + link back).
- The `<title>` names the course and both numbers; the embed's `<img alt>` repeats
  the score for assistive tech.

---

## I11 — The request queue — **shipped**

A visitor asks for a course that isn't indexed; the row is a job; the nightly
drain resolves it. Nothing scrapes from a server, ever.

**Shape, as built:** Turso holds only the inbox, and the pipeline never writes back
to it. `pipeline:demand` reads pending rows, verifies each link against Coursera,
resolves instructors to their course lists and programs to their members, appends
new keys to `sources.json` / `programs.json`, and merges the ask into
`data/requests.json` with `added_at`. `/wanted` and `/feed.xml` derive state by
joining that list against `scores.json` / `groupings.json`: a score means
fulfilled, no score means waiting. No status machine, no `crawled_at`.

**Decisions worth keeping**

- **No email.** Collecting an address means a legal basis, a privacy notice, a
  deletion path and a processor. `/wanted` plus a feed needs none of that.
- **No moderation, so no realtime.** The queue is a nightly batch for exactly this
  reason.
- **The ask list lives in the repo, not the database.** A couple of rows today; if
  it outgrows git, that's I7's problem.

**Settled since**

- **The public Wanted page and its feed are gone** (2026-12). With the catalogue
  read, the page only listed asks from the fill-out phase; the intake stays, so a
  missed course still reaches the crawl, and the bookmarklet still marks what was
  already asked.

---

## I12 — Real course thumbnails — **rejected**

Coursera's JSON-LD `image` is the *provider* logo, `og:image` is a generic
placeholder, and the real thumbnails are stock photography with text legible only
at full size. The provider marks (`tile` for tables, `full` for course pages)
carry the identity better, are self-hosted, and cost one download per provider.
For descriptions, we take what `syllabus-description-content` shows before its
"read more".

---

## Design notes — **shipped**

### The dissent as a pull quote

The course page renders the most-upvoted review as a pull quote, not a plain
`blockquote`: a hanging gold quotation mark, the review set larger than body copy,
and the stars, score, vote count and Coursera link under a thin rule. The upgrade
was typographic, not structural — it is unique to Starisk in a way a theme colour
cannot be.

The surrounding copy was cut to one line — "The most-upvoted review." or "The
most-upvoted critical review." — so the page says what the quote is, not how the
model works. The method pointer lives on `/method`; the defensive sentence about
unvoted reviews was removed.
