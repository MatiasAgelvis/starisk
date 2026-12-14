# Ideas

Not commitments. A registry of threads that are worth keeping, with the reasoning
attached so future-me doesn't have to re-derive it. Shipped and rejected threads
move to [`ARCHIVE.md`](ARCHIVE.md) once the work is done.

**Status key**

- **accepted** — I want this; it's a matter of when.
- **parked** — deliberately not now. The reason is written down; revisit if the
  reason stops being true.
- **partial** — shipped in part; what is left is named.
- **shipped** — done. Full reasoning lives in `ARCHIVE.md`; only the registry row
  stays here.
- **rejected** — no. Kept so it doesn't get re-proposed.

The thing that makes all of this interesting is **corpus size**: 6,065 courses and
919 Guided Projects indexed, 4,385 scored, 1,539 programs, 1,644 instructors
(2026-12-09 — the nightly moves these; `pipeline/data/stats.json` has the current
counts). Quadrants, per-instructor signal and per-subject posts only earn their space
at this scale; at six courses they were a demo.

## Registry

| # | Idea | Status | Note |
|---|------|--------|------|
| I1 | Bookmarklet badge | shipped | [archived](ARCHIVE.md#i1--the-bookmarklet-badge--shipped); batch asks capped at 24/h |
| I2 | Polarization + quadrants | shipped | [archived](ARCHIVE.md#i2--polarization-and-the-honest-tierlist--shipped); folded into `/findings` and the table filters |
| I3 | Grievance vs. quality split | parked | the honest escape hatch |
| I4 | The scatter | shipped | [archived](ARCHIVE.md#i4--the-scatter--shipped); `/findings` |
| I5 | Transcript + calibration corpus | partial | `/background` ships, labels stuck at 29 |
| I6 | Publish the dataset | shipped | [archived](ARCHIVE.md#i6--publish-the-dataset--shipped); JSON + CSV + citation |
| I7 | SQLite as the pipeline store | parked | JSON is correct until it isn't |
| I8 | Embeddable SVG badges | accepted | one file, no JS |
| I9 | Compare two courses | accepted | client-side over scores.json |
| I10 | Rot index | parked | needs I7 |
| I11 | Request queue | shipped | [archived](ARCHIVE.md#i11--the-request-queue--shipped) |
| I12 | Course thumbnails | rejected | [archived](ARCHIVE.md#i12--real-course-thumbnails--rejected) |
| I13 | Score evolution over crawls | parked | per-crawl snapshots; upvotes cannot be dated |

---

## A. Making the score honest

### I3 — Grievance vs. quality split — **parked**

Two numbers per course: the course, and the platform (access, pricing,
certificates, refunds). It would answer "your score measures complaints about the
paywall, not the teaching" — the strongest critique of this project.

**Why parked:** a lexicon, a validation set, a second column and a second story.
Revisit the moment the premise gets challenged in public, or if calibration comes
out weak. It's the honest escape hatch, not the next feature.

**Concrete use case, measured:** 5 of the first 34 courses had no critical review
*with text* — every 1–3★ review was a bare rating — so the page fell back to a 5★
review (`kind: consensus`). Some of those contain real criticism after a "but".
Finding that sentence inside praise is exactly what this would buy.

---

## B. The corpus and the story

### I5 — My courses as the corpus, `/background`, and calibration — **partial**

**Shipped:** `/background` lists the credentials (74 entries, 59 Coursera) and
`about` links to it. The corpus exists.

**Data:** `calibration/courses.json` holds 74 credentials, **29 mapped and all 29
labelled**; only **2 are low-sample**. The shrinkage weight `w = 1 - e^(-n/k)`
with `k = 5` still can't be judged from two low-sample points, and the certificate
set cannot fix it: resolving the 30 unmapped Coursera credentials (2026-12) found
only famous high-sample courses or slugs absent from the corpus. More labels would
have to come from courses taken outside the certificates.

**Why it still matters:** it solves corpus *and* narrative in one move — the
leaderboard stops being a generic Coursera list and becomes a personal dataset
nobody else has — and the same crawl feeds the Spearman verdict on the premise.

**Measured (2026-10), still the most useful lesson here:** the specialization
lever was smaller than expected — 6 of 7 specializations resolved and only 8 of
their 25 constituent courses were new. The lever that grew the corpus was the
**teacher graph**: instructor profiles linked courses that the umbrellas didn't.
People cluster courses; parent products don't, because Coursera recycles them.

---

## C. The data asset

### I7 — SQLite as the pipeline store — **parked (long-term)**

`sqlite3` is stdlib, so this costs no dependency: courses, reviews, crawl runs,
score history. Turso later, if it ever needs to be remote — which it now partly is
(the request inbox).

**Why parked:** JSON plus git is correct until it isn't. The corpus is ~6,700
records and the diffs are still readable.

**Constraint that must not drift:** SQLite stays a **pipeline-internal store**;
`scores.json` remains the published artifact and the seam. The front never reads a
database — the build reads the exported JSON. If SQLite leaks into the site build,
the static property goes with it.

**Payoff when it's worth it:** score history becomes rows instead of git
archaeology, and "courses that moved most" becomes one query (see I10).

**The migration also pays for the one field `scores.json` never stored.** Arrival
time is already in git: the file is append-only, so the first commit in which a key
appears *is* its arrival date.

- Walk `git log --format=%H -- pipeline/data/scores.json` **oldest → newest**, parse
  each blob with `git show <sha>:pipeline/data/scores.json`, and assign a date only
  when the key is still unset. First appearance wins, and the walk can stop as soon
  as every key is assigned. (Newest → oldest, overwriting while the key is present,
  gives the same answer with more writes.)
- Cost: ~50–100 commits × a few MB parses. Seconds, once.
- **Call it `added_at`, meaning "indexed at".** Nothing exists before the first
  commit, so the earliest cohort all share that date. Nothing may claim to be a
  crawl date.
- **Abort on a rewrite.** A commit whose key count is unchanged but whose keys
  changed is a reordering, not an append — every date would collapse onto it.
- **Prefer the request rows where they overlap:** `data/requests.json` already
  carries a real `added_at` from the moment a request was validated.
- The same pass yields `last_seen` per key, which is I10's other column.

### I8 — Embeddable SVG badges — **accepted**

`/badge/learn/machine-learning.svg`, generated at build: a course's score, one
file, no JS. Distinct from the bookmarklet's JSON lookup — this is for other
people's pages.

### I9 — Compare two courses — **accepted**

Pick two, see scores and dissents side by side. Do not load `scores.json` (16–19 MB)
for it: use a slim per-course index like `badge.json`, or resolve the two keys at
build time. No build explosion, no new data.

### I10 — Rot index — **parked**

Courses that vanished or stopped updating. `error` records hint at it, and "most
of my 2020 courses didn't survive" is a real observation from a crawl. Needs I7 to
be a trend rather than a snapshot — the same git walk that backfills `added_at`
yields `last_seen` per key, which is the other column this needs. A falling score is
not rot by itself: likes accumulate and the sample turns over (I13).

### I13 — Time: score evolution, not review-year buckets — **parked**

The tempting version is a per-year aggregate of the reviews we read, since
`adapter.py` already parses each date (`age_days`, actually days since the Unix
epoch):

```json
"review_years": { "2024": { "n": 6, "mean": 4.3 }, "2023": { "n": 9, "mean": 3.9 } }
```

It is muddied. **We cannot date the upvotes.** A review written in 2019 carrying 80
likes today may have had two in 2020, and the snapshot sees only the final number.
So "mean by review year" mixes *when a review was written* with *how much
endorsement it had accumulated by the crawl* — and the top-20 sample itself turns
over. It measures which old reviews survived into today's most-helpful page, not how
learners felt in 2019.

**The honest signal is the score across crawls.** Every re-read recomputes the likes
and the sample; keep each result instead of overwriting:

```
snapshots: [{ at, starisk, reviews, ... }]   // one per re-read, append-only
```

"The score moved from 4.2 to 3.6 since we first read it" is then a fact about our
measurement and a strong blog hook — but say what it means: it is movement in the
*endorsed-review sample* (new reviews, new votes on old ones, turnover), not proof
the course got worse.

**The baseline is arbitrary, and the series is sparse.** The first crawl is when we
started looking, not when the course launched; its stars and likes were already old.
Label it "since Starisk first read this on <date>", never "since launch". And a
snapshot exists only when the crawler re-reads the course (a 60-day staleness
schedule), so the timeline is irregular.

**Cost:** one row per course per re-read. Git holds a coarse version in `scores.json`
history; a real history wants the store (I7). Per-review vote tracking would need a
stable review identity plus likes per snapshot, and the sample membership shifts, so
it is not worth it.

**Why parked:** it needs the store (I7) and a surface, and the dataset comes first.

---

## D. Design notes worth keeping

### Chart identity

Keep the slate/gold series, standardize the language: thin axes, mono labels, no
default chart chrome, annotate "the gap" on the scatter. `/findings` is the
reference implementation — the rest of the site should look like it was drawn by
the same hand. `mise run web:export-findings` carries that identity off-site: it
writes standalone SVGs with styles inlined as attributes and fonts embedded as
base64, so the charts open outside the site and convert to PNG.

---

**LLM Q&A over the reviews — parked.** A small local model answering "why did this
course get 5 stars" or "what do people complain about" without exposing excerpts.
The dataset (I6) now ships, so the blocker is no longer order of work but the model
dependency and the excerpt risk.

---

## Order of work

1. **I8, I9** — the cheap surfaces, whenever.
2. **Low-sample labels** — **blocked** on the certificate set: it has 2 low-sample,
   both labelled. Needs ~10 low-sample courses taken outside it before `k` stops
   being a guess.
3. **I3** — only if the premise gets challenged in public, or calibration comes out
   weak.
4. **I7**, then **I10** — history and rot, once JSON stops being enough.

Program coverage and the corpus edges are day-to-day work, not ideas; they live in
[`TODO.md`](TODO.md).

---

## Blog

- Short posts about groups of courses on one subject: "best R courses on
  Coursera", "Python for data science".
- Where I took the course, compare my experience with the official rating —
  "what I learned vs. what the stars say".
- Highlight the most contested courses (high spread, low score) and analyse why.
- Profile instructors off `/instructors`: who consistently teaches well?
- Discuss the limits of upvote-weighted reviews and how to read them.
- Feature the popular-and-well-rated courses and say what makes them stand out.
- Posts built on score evolution: which courses moved, and since when (needs I13).
