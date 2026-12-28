# Starisk — Spec

> Formerly Stellaid (the 2021 browser extension). The name is new; the thesis is
> the same.

> A living document. The north star, the goals, and the decisions — so future-me
> remembers *why*, not just *what*.

## 1. Mission

**Give Coursera courses an honest rating.** Paste a course link, see Coursera's
advertised score next to what students actually think — the signal hiding under
the inflated number.

One line: *"The true signal, under the rating."*

## 2. Context / origin

This revives a 2021 browser extension (Manifest v2) that never found users. The
extension is dead (MV2, and it scraped a DOM that has since rotted), but its
**thesis survives** and is still true:

> Official ratings are inflated — mass default-5★ reviews hide the honest,
> critical minority that other students upvoted. The "helpful" votes are the
> signal.

The new form is **not** an extension. It's a website + a data pipeline, and the
by-product (rating history over time) is a data asset nobody else has.

## 3. Goals

- **G1 — An honest score.** Compute a course score from its reviews, with a
  documented, defensible model.
- **G2 — The website.** Paste a Coursera link → get the score. This is the
  deliverable.
- **G3 — A leaderboard / tierlist.** Browse and sort popular courses.
- **G4 — Portfolio quality.** Presentation matters; it should look deliberate.
- **G5 — A renewable pipeline.** Local, on-demand crawl that can accumulate
  `scores.json` history over time.

## 4. Non-goals (explicitly out of scope)

- ❌ A browser extension.
- ❌ A commercial product / accounts / monetization. This is a portfolio piece.
- ❌ Real-time live scoring in v1 (server deferred).
- ❌ Scraping all of Coursera. Curated list first.
- ❌ Other platforms (Amazon, Reddit, Udemy…) for now. **Coursera only.**
- ❌ The homelab / any always-on server. Decided out of scope — the box ate
  5h and still isn't set up, and it is **not** a prerequisite for this project.

## 5. Architecture

Front and back are **separate**, joined by one file: `scores.json`.

```
   [ Python pipeline ]                    [ static site ]
   fetch → parse → score    ──scores.json──▶   Astro + Svelte islands
   (run locally, on demand)      (the seam)     (deploy to a static host)
```

- **Read path** = static. The site reads `scores.json`; no server, no DB.
- **No server, at all.** Not a homelab, not a monolith — v1 is pure static files.
  The crawler runs on my laptop, on demand; that is the only "server" involved.
- **Write path** ("request this course") is **deferred**. A static site can't
  write to a DB without *some* server-side trust anchor, so when this becomes
  real the options are: a GitHub-issue / mailto link (v1, zero infra), a
  **scoped Turso token used from the browser** (later), or a small serverless
  function. Seen from the crawler's side it is simply **a queue**: a row is a
  job, and the local pipeline drains it. That is the one genuinely tricky later
  decision; don't solve it now. (Design sketch: `ARCHIVE.md` I11.)

## 6. Decisions (the log)

| # | Decision | Why |
|---|----------|-----|
| D1 | Backend/pipeline in **Python** | The pipeline is a *data* job (fetch → parse → analyze); Python is the data language, and it's what I'm fluent in. Fluency × correctness point the same way. |
| D2 | Frontend in **Astro + Svelte islands + Tailwind 4 + daisyUI 5** | Content-first: static pages ship **zero JS**; only islands ship any. Component reuse for presentation. Svelte for the interactive bits. |
| D3 | **No Deno** | Announced Oct 2026: team → Cloudflare, ~1 year of support then development ends; Deploy shuts down in 6 months. Betting a new project on it would repeat the MV2 mistake. |
| D4 | **Static site**, not a monolith server (v1) | Read path needs no server; static is cheapest, most durable, best distribution. |
| D5 | Two toolchains in one repo is fine | Python for the pipeline, Node to build the site. Prior art: the docx→cards project already does Python + SvelteKit. |
| D6 | Crawl **locally, on demand** | Residential IP dodges Cloudflare's bot-challenge for free. Not nightly CI (datacenter IP risk). |
| D7 | `scores.json` is **the seam** | Keeps pipeline and site decoupled in code even though they ship together. `web/src/data/scores.json` is a committed build-time copy refreshed by `scripts/sync-data.mjs`; `pipeline/data/scores.json` remains the source. |
| D8 | Reads from **static JSON**; writes (user data) to a **DB later** (Turso) | Keep user writes off the read path. |
| D9 | **Fail-safe crawl** | Atomic write; never overwrite good data with a broken parse; distinguish an explicit no-review page from a parse failure; report both counts in the run summary. Alerting on N consecutive parse failures is still TODO. |
| D10 | Port the scoring **faithfully**; the 16 JS tests (tag `legacy-mv2-extension`) are the port spec | Don't silently change behavior. Keep the original model for reference; `SIMPLE` (`1 + likes`) as the default candidate. |
| D11 | Simplify the model where it doesn't earn its keep | Drop the inert time term; keep one real knob. Decide final model by *calibration*, not taste. |
| D12 | Parse Coursera's **semantic hooks** (`data-e2e`, `data-testid`, `aria-label`) + **JSON-LD fallback** | Verified on 8 live snapshots: server-rendered review cards carry **stars, likes and dates**; JSON-LD carries stars/dates but **no likes**. No DOM library needed; a repair is a selector change. |
| D16 | **DOM cards first, JSON-LD fallback** | Likes exist only in the review cards; some pages publish reviews only as JSON-LD. The fallback keeps them usable, at the cost of no likes (every weight collapses to 1). |
| D17 | **Single courses are the v1 unit** | Professional Certificate / specialization pages are inconsistent (some have no JSON-LD, some no reviews). Digging into their constituent courses is a later feature. |
| D18 | **Two requests per course**: the reviews page, then the landing page | Verified: `?page=2` and `?page=3` return **identical HTML** to page 1 — the param is ignored server-side, and paging is client-side. So the reviews page is the only one available without the internal API or a browser; it is sorted "Most Helpful" and the model weights by likes, so it *is* the signal. The landing page is the only place with `instructor` and `domains` (category); it is cached separately and throttled like everything else. |
| D13 | Calibrate against my own labeled courses (Spearman) | ~74 credentials parsed locally (`calibration/courses.json`); my gut ranking is the ground truth. |
| D14 | Deployment is **static-only**; no always-on server | Homelab detour cost 5h and still isn't up. Static is cheaper, more durable, and has no uptime/security/DDNS burden. The pipeline runs locally on demand. |
| D19 | **Root has no build system.** Node lives only in `web/`, Python only in `pipeline/`; mise coordinates tasks, `build.sh` is the deploy entry point | One lockfile, one toolchain per side, no root `package.json` to rot. mise is a convenience for humans, so a CI runner or static host needs only node + python. The 2021 extension toolchain (Parcel, jest, puppeteer, `xo`, 454 MB of `node_modules`) was archived at tag `legacy-mv2-extension` and deleted. |
| D20 | Provider logos are **self-hosted**: the pipeline downloads one file per provider into `web/public/logos/`, **no transcoding** | Hotlinking Coursera's image proxy leaks every visitor's IP to them, breaks all logos at once if the URL changes, and gives us no cache control. Measured: 4 unique logos for 6 courses, 33 KB total, ~160×60 PNGs shown at 56×32. Re-encoding buys nothing and would drag a non-stdlib encoder into a stdlib-only pipeline. Fail-safe: a logo that cannot be fetched keeps its remote URL. Since the square marks exist at 2-3× in the page header, `logo_hires.py` keeps `tile/` (dpr=1, tables) and `full/` (dpr=2, course page) per provider and `logos.py --prune` removes the lockup once both exist. |
| D21 | Crawls are **incremental and polite**: sources normalised and deduped, records younger than `--max-age` (30 days) skipped without a request, work ordered stalest-first, `--limit` as a per-run budget | A growing list must not mean re-fetching everything, and the residential IP is the asset the project depends on. 403/429 raises `RateLimited` and **stops the run** instead of retrying; the next run resumes at the stalest course, so nothing is repeated and nothing is skipped. 404 is never retried — a retired course stays retired. |
| D15 | Write path **deferred** until there are real users | A static site can't write to a DB without a trust anchor; don't build an API for a feature nobody has used yet. Start with a mailto/GitHub-issue link if needed. |
| D22 | **Instructors are a derived surface, not a crawl unit.** `/instructors` + `/instructors/<slug>`, built from the course records | The landing page's data blob already carries the complete teaching team for every course — name, id, `shortName`, role, department, photo, learners reached — so the whole surface costs **zero extra requests**. The hero links only the first instructor; the blob has everyone, which is why "unlinked" never meant "no profile". |
| D23 | Instructor pages are keyed by **Coursera's id**, linked by its slug, and **URL'd by a readable slug** | The id is the only stable identity (names collide, slugs get assigned later). But 12 of 30 have no vanity slug, and `/instructors/~219741545` is a bad URL, so the page slug falls back to the name (`kara-pritchard`). The outbound link always goes to Coursera's profile. |
| D24 | Instructor photos are **remote and `loading="lazy"`**, like course thumbnails — not self-hosted like provider logos | Deliberate exception to D20: there are 30 faces, they change, and only the rows a visitor scrolls to fetch anything. Logos were 4 files that must never flicker; photos are a directory you browse. Initials render behind each photo and take over if it 404s. |
| D25 | The crawl list grows along **edges that already exist**: certificate specializations → their constituent courses, and indexed teachers → their other courses. Not by sampling the sitemap | A random sample of 23k slugs produces a leaderboard nobody cares about. Expanding along the two graphs the corpus already has is coherent (each new course belongs next to one already scored) and costs one cached request per parent page. Measured on the first run: 74 new courses from 30 teacher profiles, 8 from 7 certificates. |
| D26 | **Programs are a derived surface, not a crawl unit.** `/programs` + `/programs/...`, built from `groupings.json` | A specialization or Professional Certificate is a many-to-many relationship. `groupings.json` is generated from cached program pages and its `courses` are foreign keys into `scores.json`, so a program does not need its own scored record. The course average is review-weighted like the teacher directory; the program's own rating is shown when we have it. The directory defaults to fully read sets (every member read, scored or confirmed to have no written reviews); the gap badge needs every member scored. |

## 7. The scoring model

Weights are the whole idea: **likes = evidence of engagement**, so a review the
crowd upvoted counts for more.

- **Faithful (original 2021):** `weight = (2 + likes)² · ageDays^0.3`,
  `score = 0.8·peer + 0.2·coursera`.
- **Simplified:** `weight = 1 + likes`,
  `score = Σ(stars·weight) / Σ(weight)`.
  *"Everyone is one voice; every upvote is one more voice."*
- **Calibrated (2026-10, the default):** `weight = √(1 + likes)`, same sum.
  Upvotes still matter — 80 likes counts about 5× a review with 2 — but one
  review can no longer own a course.

**Why sqrt:** on 29 courses I rated myself, Spearman against my gut was
**0.62** for `1 + likes`, **0.57** for the 2021 model, and **0.68–0.70** for
anything that compresses likes (sqrt, log, cap-at-10, or even ignoring votes).
Bootstrap: sqrt beats linear in 79% of resamples with overlapping CIs —
*suggestive, not proven*. The decision rests on the failure mode it removes
(one 663-like review owning a score), not on the point estimate.

On the sample fixture (`review.html`): Coursera **4.0** → original **1.9** /
simple **1.7**. The most-liked review is a 1★ takedown (`This is helpful (102)`).

Open: the final model may use size-aware shrinkage / effective sample size
(a course with 3,000 reviews isn't 3,000 independent opinions). **Decide by
calibration against my labels, not aesthetics.**

## 8. Data contract

`pipeline/data/sources.json` — the crawl list:
```json
["learn/machine-learning", "learn/deep-learning-specialization"]
```
Sources are courses only. A program key (`specializations/…`, `professional-certificates/…`)
is a configuration error: Coursera renders a program page's reviews from
whichever of its courses is selected, so crawling one as a course stores that
course's reviews under the program's name. The crawl skips them and says so.

`pipeline/data/retired.json` — courses Coursera no longer serves, keyed like
`sources.json` and recorded when a fetch answers 404/410:
```json
{"learn/ultimate-seo-course": {"at": "2026-11-24", "reason": "HTTP 404", "had_score": false}}
```
The crawl skips them so a dead slug cannot keep taking a slot in the nightly
budget, the gate does not count them as errors, and `expand` will not re-add them
from a profile that still lists them. Deleting an entry asks for a retry. A course
that was already scored keeps its record: the score was true when it was measured.

`pipeline/data/stats.json` — what the last run did, written by the crawl itself:
```json
{"at": "2026-11-24T11:21:56Z", "mode": "live", "added": 120, "rescored": 0,
 "records": 1469, "scored": 1146, "noReviews": 323, "errors": 0,
 "listed": 1556, "queued": 84, "retired": 3}
```
It exists because `scores.json` cannot tell a new record from a re-read one after
the fact — both sit in arrival order. The site's crawl dashboard reads this file
instead of the corpus and the crawl list. A run that reads nothing leaves it
alone, so a quiet night is not a commit.

`scores.json` — the built artifact the site serves, keyed by `type/slug`.
Every key starts with `learn/`: this file is the course corpus and nothing else.
```json
{
  "learn/machine-learning": {
    "slug": "learn/machine-learning",
    "title": "Supervised Machine Learning: Regression and Classification",
    "provider": "DeepLearning.AI",
    "coursera": 4.9,
    "starisk": 3.1,
    "spread": 1.63,
    "spread_weighted": 1.75,
    "reviews": 19,
    "reviews_total": 6214,
    "ratings_total": 32982,
    "rating_counts": { "1": 122, "2": 56, "3": 226, "4": 2391, "5": 30187 },
    "model": "sqrt-likes",
    "scrapedAt": "2026-10-20T03:00:00Z"
  }
}
```

`groupings.json` — the derived program index (the `programs` table plus the
`program_courses` join):
```json
{
  "specializations/algorithms": {
    "key": "specializations/algorithms",
    "type": "specialization",
    "title": "Algorithms",
    "provider": "Stanford Online",
    "url": "https://www.coursera.org/specializations/algorithms",
    "courses": ["learn/algorithms-part1", "learn/algorithms-part2"],
    "coursera": 4.7,
    "ratings_total": 3408,
    "rating_counts": { "1": 37, "2": 31, "3": 102, "4": 517, "5": 2721 }
  }
}
```

- `courses` are foreign keys into `scores.json`; a course can appear in several
  programs.
- **A program has no score of its own.** Its page has no written reviews — the
  review widget belongs to whichever course is selected — so `coursera` /
  `ratings_total` are Coursera's *pooled* rating for the bundle, and the program's
  Starisk score is the review-weighted average of its courses, computed at build
  time. Nothing from a program page's review widget is ever stored.
- Generated from cached program pages by `python -m starisk.groupings --write`.
  It is a derived index, not a second source of truth.
- `type` is `specialization` or `professional-certificate`; the parser supports
  both because they use the same course-list hook.
- `pipeline/data/programs.json` is the seed list for programs that are not in the
  calibration file (currently the Professional Certificates). `python -m
  starisk.groupings --fetch --write` fetches any missing seed pages first.
- The Programs directory defaults to **fully read sets** — every member was
  read, whether it scored or Coursera shows no written reviews for it. The gap
  badge needs **every member scored**: one or two scored courses are not
  comparable to the bundle's whole rating population.

- `description` — JSON-LD `description`. Coursera caps the landing page's copy at
  500 characters, cut mid-word, while the reviews page carries the full text, so
  the longer of the two wins.
- `reviews` — cards we actually read (one page, ~20).
- `reviews_total` / `ratings_total` — the population, so the sampling is explicit.
- `instructors` — the complete teaching team, one object per person. Identity is
  Coursera's numeric id; `slug` is `shortName` when it exists, `~id` otherwise;
  `page` is our human-readable URL segment (D23). `role`, `department`, `photo`,
  `learners`, `courses_taught` are Coursera's own profile fields, carried for free
  by the same blob (D22).
- `rating_counts` — Coursera's full star distribution, from the embedded page data.
- `review_counts` — the same for the ~20 sampled reviews only.
- `spread` — unweighted std-dev of the sampled stars (contention).
- `spread_weighted` — the same with like weights; it *collapses* when one review
  dominates, which is informative but not a contention measure.
- `language` — inferred from `title` + `description` by `starisk.language` (script,
  then stopwords with a margin), not read from Coursera: course pages do not carry
  the language of instruction. Absent means unknown, never English. The site hides
  a row only when the tag is present and not `en`, and the table says how many.
- Optional: `level`, `enrollment`, `low_sample`, `source: "jsonld"`, `no_reviews`, `error`, `landing_error`.

## 9. Repo layout (target)

```
starisk/
  SPEC.md                     # this file
  pipeline/                   # Python — the back
    pyproject.toml
    starisk/
      __init__.py
      engine.py               # scoring (ported; DEFAULTS + SIMPLE)
      adapter.py              # HTML → reviews (2022 regex; BS4 in Phase 2)
      rank.py                 # Spearman
      calibration.py          # parse Certificates.md → labels; correlate
      fetch.py                # (Phase 2) http + throttle + retries
      crawl.py                # (Phase 2) sources.json → scores.json
    tests/                    # unittest, zero installs
    data/
      sources.json
      scores.json             # ← the seam
  calibration/
    courses.json              # 74 credentials; `label` = my gut score
  web/                        # Astro + Svelte + daisyUI — the front
    src/pages/
    src/components/
    src/layouts/
    public/data/scores.json   # scores.json copied here at build
    package.json
```

## 10. Roadmap

- **Phase 0 — Spec.** (this file)
- **Phase 1 — Port the core to Python.** ✅ Done: engine + adapter + rank +
  calibration; 16 tests green (`unittest`, zero installs); same numbers as the
  JS reference (4.0 → 1.9 original / 1.7 simple).
- **Phase 2 — Local crawl.** ✅ Adapter rewritten against live markup, plus
  `fetch.py` (stdlib HTTP, retries) and `crawl.py` (throttled, fail-safe merge,
  atomic write). 24 tests green.
- **Phase 3 — The site.** Astro: static leaderboard (build-time data) + lookup
  island (Svelte) + daisyUI presentation.
- **Phase 4 — Deploy.** Static host (Cloudflare Pages or GitHub Pages).
- **Phase 5 — Later.** "Request a course": a **mailto / form link** first (the
  audience isn't developers, and a GitHub issue link 404s on an archived repo —
  `web/src/lib/config.js` holds the one setting); a Turso request queue (browser
  with a scoped token, or through a small Cloudflare Worker) once someone other
  than me asks. Score history / trends.
- **Phase 6 — Optional.** Python notebooks over the history (the data asset).

## 11. Open questions

- Final model: `SIMPLE` vs shrinkage — decide by calibration.
- Static host: Cloudflare Pages vs GitHub Pages.
- Write path (deferred): none vs Turso-from-browser (scoped token) vs a small
  serverless function.
- **Live lookup: a Worker cannot scrape.** Its datacenter IP is exactly what D6
  avoids. If wanted, a Worker enqueues the slug and the local crawler picks it up
  on its next run — queued lookup, not live lookup.
- Professional Certificates / specializations: score their constituent courses
  and aggregate? (Landing pages expose `data-e2e="sdp-course-list-link"`.)
- Where course **slugs** come from (my certificates are credential URLs, not
  course URLs — the crawl list needs real slugs).
- Size and source of the initial crawl list.

## 12. Risks

- **Coursera markup fragility.** The adapter matches one DOM; it *will* break.
  Isolate it, test it, alert on breakage, verify against a live page early.
- **Bot-blocking.** Mitigated by residential IP + throttling.
- **ToS / copyright.** Portfolio/educational use; don't hammer; identify the UA.
- **Distribution** — the recurring bottleneck. The site + the story *are* the
  distribution. Plan the launch/writeup as part of the build, not after.

## 13. Principles (the north)

1. **Don't build on things that rot.** MV2. Deno. Prefer durable, simple
   foundations.
2. **Distribution is the bottleneck, not capability.** Choose paths where the
   artifact distributes itself.
3. **Finish small.** A working artifact beats a grand unfinished one.
4. **One source of truth.** Never implement the scoring in two languages.
5. **Keep the seam.** `scores.json` is the boundary; keep it clean, and the two
   halves can evolve or split later.
6. **Don't overthink the framework.** It isn't where the value is.
