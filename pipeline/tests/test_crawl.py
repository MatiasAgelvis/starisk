import io
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from starisk.cache import load_page, path_for, store_page
from starisk.crawl import (
    _top_review,
    apply_budget,
    build_stats,
    canonical_source,
    crawl,
    excerpt,
    is_fresh,
    key_from_url,
    normalize_source,
    order_by_staleness,
    parse_args,
    prioritize_new,
    progress_line,
    renamed_keys,
    replace_source,
    resolve_instructors,
    reviews_url,
    score_page,
    summarize,
    unique_sources,
)
from starisk.fetch import RateLimited, Retired

GOOD_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "review_cards.html"
STAMP = datetime(2026, 1, 1, tzinfo=timezone.utc)

def run_crawl(*args, **kwargs):
    """`crawl()` with a throwaway page cache.

    Without it the tests fall back to `data/.cache`, leaving `learn/a` and
    friends in the real cache — where `cache verify` reports them as unparsed.
    """
    with TemporaryDirectory() as tmp:
        return crawl(*args, cache_dir=Path(tmp), **kwargs)


EMPTY_HTML = (
    '<p data-testid="reviews-table-empty">No reviews found</p>'
    '<script type="application/ld+json">'
    '{"@type":"Course","name":"Empty Course","provider":{"name":"Test University"},'
    '"aggregateRating":{"ratingCount":2}}'
    "</script>"
)


class BudgetTest(unittest.TestCase):
    def test_courses_and_projects_take_separate_quotas(self):
        work = ["learn/a", "learn/b", "projects/x", "learn/c", "projects/y"]

        self.assertEqual(apply_budget(work, 2, 1), ["learn/a", "learn/b", "projects/x"])

    def test_no_project_quota_keeps_one_slice_of_the_staleness_order(self):
        work = ["learn/a", "projects/x", "learn/b"]

        self.assertEqual(apply_budget(work, 2), ["learn/a", "projects/x"])

    def test_an_uncapped_course_budget_still_caps_projects(self):
        work = ["learn/a", "learn/b", "projects/x", "projects/y"]

        self.assertEqual(apply_budget(work, None, 1), ["learn/a", "learn/b", "projects/x"])

    def test_a_zero_project_quota_leaves_them_out_entirely(self):
        # 0 is not "no quota": it is what the nightly passes to pause projects, so
        # they must not ride along in the course budget.
        work = ["learn/a", "projects/x", "learn/b"]

        self.assertEqual(apply_budget(work, None, 0), ["learn/a", "learn/b"])


class PrioritizeNewTest(unittest.TestCase):
    def test_caps_never_read_courses_and_defers_the_surplus(self):
        work = ["learn/new1", "learn/new2", "learn/new3", "learn/old1"]
        scores = {"learn/old1": {"scrapedAt": "2026-01-01T00:00:00+00:00"}}

        self.assertEqual(
            prioritize_new(work, scores, 2),
            ["learn/new1", "learn/new2", "learn/old1", "learn/new3"],
        )

    def test_never_read_projects_do_not_spend_the_course_cap(self):
        work = ["learn/new1", "projects/p1", "learn/new2"]

        # The project keeps its place and `learn/new2` is deferred behind it, so a
        # project queue cannot shrink the course intake.
        self.assertEqual(
            prioritize_new(work, {}, 1),
            ["learn/new1", "projects/p1", "learn/new2"],
        )

    def test_no_cap_leaves_the_order_alone(self):
        self.assertEqual(prioritize_new(["a", "b"], {}, None), ["a", "b"])


class PrioritizeNewBudgetTest(unittest.TestCase):
    def test_the_split_survives_apply_budget(self):
        work = ["learn/new1", "learn/new2", "learn/new3", "learn/old1", "learn/old2"]
        scores = {
            "learn/old1": {"scrapedAt": "2026-01-01T00:00:00+00:00"},
            "learn/old2": {"scrapedAt": "2026-01-01T00:00:00+00:00"},
        }

        ordered = prioritize_new(work, scores, 2)

        self.assertEqual(apply_budget(ordered, 4, 0), ["learn/new1", "learn/new2", "learn/old1", "learn/old2"])


class ScorePageTest(unittest.TestCase):
    def test_scores_a_good_page(self):
        result = score_page(GOOD_FIXTURE.read_text(encoding="utf-8"))

        self.assertIsNotNone(result)
        self.assertEqual(result["reviews"], 3)
        self.assertEqual(result["model"], "sqrt-likes")
        self.assertEqual(result["title"], "Sample Course")
        self.assertEqual(result["provider"], "Test University")
        self.assertEqual(result["starisk"], 2.2)
        self.assertAlmostEqual(result["coursera"], 4.9)
        self.assertEqual(result["top_review"]["likes"], 80)
        self.assertEqual(result["top_review"]["stars"], 1.0)
        self.assertIn("rushed", result["top_review"]["text"])

    def test_returns_none_when_there_are_no_reviews(self):
        self.assertIsNone(score_page("<html><body>nothing</body></html>"))

    def test_records_an_explicit_empty_reviews_state(self):
        result = score_page(EMPTY_HTML)

        self.assertIsNotNone(result)
        self.assertTrue(result["no_reviews"])
        self.assertEqual(result["reviews"], 0)
        self.assertEqual(result["title"], "Empty Course")
        self.assertEqual(result["provider"], "Test University")
        self.assertEqual(result["ratings_total"], 2)
        self.assertNotIn("starisk", result)
        self.assertNotIn("error", result)

    def test_tags_the_language_of_the_listing(self):
        # Tagged where the record is built, so a hand-run `pipeline:crawl` produces
        # what the nightly's language pass would have written anyway.
        html = (
            '<p data-testid="reviews-table-empty">No reviews found</p>'
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Aprendiendo a aprender",'
            '"description":"En este curso los estudiantes podrán aprender. '
            'Aprenderás sobre cómo funciona y para qué sirve.",'
            '"provider":{"name":"Test University"},"aggregateRating":{"ratingCount":2}}'
            "</script>"
        )

        self.assertEqual(score_page(html)["language"], "es")

    def test_records_the_population_and_the_spread(self):
        result = score_page(GOOD_FIXTURE.read_text(encoding="utf-8"))

        self.assertEqual(result["reviews_total"], 6214)
        self.assertNotIn("ratings_total", result)  # the fixture has no ratingCount
        self.assertIsInstance(result["spread"], float)
        self.assertGreaterEqual(result["spread"], 0.0)
        self.assertIsInstance(result["spread_weighted"], float)
        self.assertEqual(sum(result["review_counts"].values()), result["reviews"])
        self.assertNotIn("level", result)
        self.assertNotIn("enrollment", result)


class CrawlTest(unittest.TestCase):
    def setUp(self):
        self.good_html = GOOD_FIXTURE.read_text(encoding="utf-8")

    def test_builds_the_reviews_url(self):
        self.assertEqual(
            reviews_url("learn/machine-learning"),
            "https://www.coursera.org/learn/machine-learning/reviews",
        )
        self.assertEqual(
            reviews_url("/learn/machine-learning/"),
            "https://www.coursera.org/learn/machine-learning/reviews",
        )

    def test_normalizes_full_coursera_urls(self):
        expected = "learn/machine-learning"
        self.assertEqual(normalize_source("learn/machine-learning"), expected)
        self.assertEqual(normalize_source("/learn/machine-learning/"), expected)
        self.assertEqual(
            normalize_source("https://www.coursera.org/learn/machine-learning"), expected
        )
        self.assertEqual(
            normalize_source("https://www.coursera.org/learn/machine-learning/reviews?page=2"),
            expected,
        )

    def test_a_guided_project_is_scored_with_its_own_type(self):
        scores = run_crawl(
            ["projects/getting-started", "learn/good"],
            fetch=lambda url: self.good_html,
            delay=0,
            now=STAMP,
            sleep=lambda _: None,
        )

        self.assertEqual(scores["projects/getting-started"]["type"], "project")
        self.assertEqual(scores["learn/good"]["type"], "course")

    def test_scores_successes_and_records_errors(self):
        def fake_fetch(url):
            if "good" in url:
                return self.good_html
            if "broken" in url:
                raise RuntimeError("boom")
            return "<html></html>"  # fetched, but no reviews

        scores = run_crawl(
            ["learn/good", "learn/broken", "learn/empty"],
            fetch=fake_fetch,
            delay=0,
            now=STAMP,
            sleep=lambda _: None,
        )

        self.assertIn("starisk", scores["learn/good"])
        self.assertEqual(scores["learn/good"]["scrapedAt"], STAMP.isoformat())
        self.assertIn("error", scores["learn/broken"])
        self.assertIn("error", scores["learn/empty"])

    def test_failed_parse_does_not_overwrite_a_good_record(self):
        existing = {
            "learn/good": {"starisk": 4.2, "reviews": 10, "scrapedAt": "old"}
        }

        scores = run_crawl(
            ["learn/good"],
            fetch=lambda url: "<html></html>",
            existing=existing,
            now=STAMP,
            sleep=lambda _: None,
        )

        self.assertEqual(scores["learn/good"]["starisk"], 4.2)
        self.assertEqual(scores["learn/good"]["scrapedAt"], "old")
        self.assertIn("error", scores["learn/good"])

    def test_an_empty_page_is_recorded_as_an_observation(self):
        scores = run_crawl(["learn/empty"], fetch=lambda url: EMPTY_HTML, now=STAMP)
        record = scores["learn/empty"]

        self.assertTrue(record["no_reviews"])
        self.assertEqual(record["reviews"], 0)
        self.assertEqual(record["scrapedAt"], STAMP.isoformat())
        self.assertNotIn("error", record)

    def test_throttles_between_requests(self):
        slept = []

        run_crawl(
            ["learn/a", "learn/b", "learn/c"],
            fetch=lambda url: self.good_html,
            delay=1.5,
            now=STAMP,
            sleep=slept.append,
        )

        self.assertEqual(len(slept), 6)  # two requests per course, each throttled
        # The delay is a floor; jitter adds up to half again so the requests do not
        # arrive on a metronome.
        for pause in slept:
            self.assertGreaterEqual(pause, 1.5)
            self.assertLessEqual(pause, 1.5 * 1.5)


class RetiredCrawlTest(unittest.TestCase):
    def setUp(self):
        self.good_html = GOOD_FIXTURE.read_text(encoding="utf-8")

    def test_a_retired_course_is_recorded_instead_of_scored(self):
        retired = {}
        problems = []

        def fetch(url):
            if "gone" in url:
                raise Retired("HTTP 404 for https://www.coursera.org/learn/gone/reviews")
            return self.good_html

        scores = run_crawl(
            ["learn/gone", "learn/alive"],
            fetch=fetch,
            now=STAMP,
            retired=retired,
            problems=problems,
        )

        self.assertNotIn("learn/gone", scores)
        self.assertFalse(retired["learn/gone"]["had_score"])
        self.assertIn("learn/alive", scores)
        self.assertEqual(problems, [f"retired learn/gone: {retired['learn/gone']['reason']}"])

    def test_a_retired_course_is_never_fetched_again(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return self.good_html

        run_crawl(
            ["learn/gone", "learn/alive"],
            fetch=fetch,
            now=STAMP,
            retired={"learn/gone": {"at": "2026-01-01"}},
        )

        self.assertFalse(any("gone" in url for url in calls))
        self.assertTrue(any("alive" in url for url in calls))

    def test_a_scored_course_that_retires_keeps_its_score(self):
        existing = {"learn/old": {"starisk": 4.2, "reviews": 10, "scrapedAt": "old"}}
        retired = {}

        def fetch(url):
            raise Retired("HTTP 410 for https://www.coursera.org/learn/old/reviews")

        scores = run_crawl(
            ["learn/old"], fetch=fetch, existing=existing, now=STAMP, retired=retired
        )

        self.assertEqual(scores["learn/old"]["starisk"], 4.2)
        self.assertEqual(scores["learn/old"]["scrapedAt"], "old")
        self.assertNotIn("error", scores["learn/old"])
        self.assertTrue(retired["learn/old"]["had_score"])

    def test_a_program_is_not_crawled_as_a_course(self):
        # Coursera renders a program page's reviews from whichever course is
        # selected, so a program key in the source list would store that course's
        # reviews under the program's name.
        calls = []
        problems = []

        def fetch(url):
            calls.append(url)
            return self.good_html

        scores = run_crawl(
            ["specializations/ai-healthcare", "learn/good"],
            fetch=fetch,
            now=STAMP,
            problems=problems,
        )

        self.assertEqual(list(scores), ["learn/good"])
        self.assertFalse(any("specializations" in url for url in calls))
        self.assertTrue(any("non-scorable" in line for line in problems))

    def test_a_retired_course_does_not_consume_the_budget(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return self.good_html

        scores = run_crawl(
            ["learn/gone", "learn/alive"],
            fetch=fetch,
            now=STAMP,
            limit=1,
            retired={"learn/gone": {"at": "2026-01-01"}},
        )

        self.assertEqual(list(scores), ["learn/alive"])
        self.assertFalse(any("gone" in url for url in calls))


class StatsTest(unittest.TestCase):
    def test_counts_what_the_run_did(self):
        before = {"learn/a": {"starisk": 4.0}, "learn/dropped": {"error": "x"}}
        after = {"learn/a": {"starisk": 4.2}, "learn/new": {"starisk": 3.0}}

        stats = build_stats(
            before,
            after,
            ["learn/a", "learn/new", "learn/unread", "learn/dead"],
            {"learn/dead": {"at": "2026-11-24"}},
            STAMP,
        )

        self.assertEqual(stats["at"], STAMP.isoformat())
        self.assertEqual(stats["mode"], "live")
        self.assertEqual(stats["added"], 1)
        self.assertEqual(stats["rescored"], 1)
        self.assertEqual(stats["records"], 2)
        self.assertEqual(stats["scored"], 2)
        # A tombstone is not queue work; a source with no record is.
        self.assertEqual(stats["queued"], 1)
        self.assertEqual(stats["listed"], 4)
        self.assertEqual(stats["retired"], 1)

    def test_an_offline_reparse_says_so(self):
        stats = build_stats({}, {}, [], {}, STAMP, offline=True)

        self.assertEqual(stats["mode"], "offline")
        self.assertEqual(stats["added"], 0)


class SourceListTest(unittest.TestCase):
    def test_variants_collapse_to_one_course(self):
        sources = [
            "learn/machine-learning",
            "https://www.coursera.org/learn/machine-learning",
            "/learn/machine-learning/",
            "machine-learning",
        ]
        self.assertEqual(unique_sources(sources), ["learn/machine-learning"])

    def test_bare_slug_gets_a_type(self):
        self.assertEqual(normalize_source("machine-learning"), "learn/machine-learning")

    def test_stalest_first_never_scraped_before_old(self):
        scores = {
            "learn/a": {"starisk": 1.0, "scrapedAt": "2026-03-01T00:00:00+00:00"},
            "learn/b": {"starisk": 1.0, "scrapedAt": "2025-01-01T00:00:00+00:00"},
        }
        self.assertEqual(
            order_by_staleness(["learn/a", "learn/c", "learn/b"], scores),
            ["learn/c", "learn/b", "learn/a"],
        )


class FreshnessTest(unittest.TestCase):
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)

    def test_recent_is_fresh(self):
        record = {"starisk": 3.0, "scrapedAt": "2026-05-20T00:00:00+00:00"}
        self.assertTrue(is_fresh(record, self.now, 30))

    def test_old_is_stale(self):
        record = {"starisk": 3.0, "scrapedAt": "2026-01-01T00:00:00+00:00"}
        self.assertFalse(is_fresh(record, self.now, 30))

    def test_failures_are_never_fresh(self):
        self.assertFalse(is_fresh({"error": "fetch: HTTP 404"}, self.now, 30))
        self.assertFalse(is_fresh({"starisk": 3.0}, self.now, 30))
        self.assertFalse(is_fresh(None, self.now, 30))

    def test_an_empty_course_is_a_real_observation(self):
        record = {"no_reviews": True, "scrapedAt": "2026-05-20T00:00:00+00:00"}
        self.assertTrue(is_fresh(record, self.now, 30))

    def test_zero_max_age_is_always_stale(self):
        record = {"starisk": 3.0, "scrapedAt": self.now.isoformat()}
        self.assertFalse(is_fresh(record, self.now, 0))


class IncrementalCrawlTest(unittest.TestCase):
    def setUp(self):
        self.html = GOOD_FIXTURE.read_text(encoding="utf-8")

    def test_fresh_records_are_not_fetched(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return self.html

        existing = {"learn/fresh": {"starisk": 3.0, "scrapedAt": STAMP.isoformat()}}
        now = datetime(2026, 1, 2, tzinfo=timezone.utc)

        run_crawl(["learn/fresh", "learn/new"], fetch=fetch, existing=existing, now=now, max_age_days=30)

        self.assertEqual([u for u in calls if u.endswith("/reviews")], [reviews_url("learn/new")])

    def test_limit_only_fetches_what_it_was_allowed(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return self.html

        run_crawl(["learn/a", "learn/b", "learn/c"], fetch=fetch, now=STAMP, limit=2)

        self.assertEqual(
            [u for u in calls if u.endswith("/reviews")],
            [reviews_url("learn/a"), reviews_url("learn/b")],
        )

    def test_rate_limit_stops_the_run_and_keeps_progress(self):
        calls = []

        def fetch(url):
            calls.append(url)
            if url == reviews_url("learn/b"):
                raise RateLimited("HTTP 429")
            return self.html

        scores = run_crawl(["learn/a", "learn/b", "learn/c"], fetch=fetch, now=STAMP)

        self.assertIn("learn/a", scores)
        self.assertTrue(str(scores["learn/b"]["error"]).startswith("rate limited"))
        self.assertNotIn("learn/c", scores)
        self.assertFalse(any("learn/c" in url for url in calls))

    def test_a_landing_rate_limit_keeps_the_scored_reviews_page(self):
        calls = []

        def fetch(url):
            calls.append(url)
            if url.endswith("/reviews"):
                return self.html
            raise RateLimited("HTTP 429")

        scores = run_crawl(["learn/a", "learn/b"], fetch=fetch, now=STAMP)

        self.assertIn("starisk", scores["learn/a"])
        self.assertTrue(scores["learn/a"]["landing_error"].startswith("rate limited"))
        self.assertNotIn("learn/b", scores)
        self.assertFalse(any("learn/b" in url for url in calls))

    def test_empty_records_age_out_of_the_queue(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return self.html

        existing = {"learn/empty": {"no_reviews": True, "scrapedAt": STAMP.isoformat()}}
        now = datetime(2026, 1, 2, tzinfo=timezone.utc)

        run_crawl(
            ["learn/empty", "learn/new"],
            fetch=fetch,
            existing=existing,
            now=now,
            max_age_days=30,
        )

        self.assertEqual(
            [u for u in calls if u.endswith("/reviews")], [reviews_url("learn/new")]
        )


class ArgsTest(unittest.TestCase):
    def test_defaults(self):
        options = parse_args([])

        self.assertEqual(options["max_age"], 30.0)
        self.assertIsNone(options["limit"])
        self.assertIsNone(options["sources"])

    def test_flags(self):
        options = parse_args(["--delay", "3", "--max-age", "7", "--limit", "10", "learn/x"])

        self.assertEqual(options["delay"], 3.0)
        self.assertEqual(options["max_age"], 7.0)
        self.assertEqual(options["limit"], 10)
        self.assertEqual(options["sources"], ["learn/x"])

    def test_force_means_everything_is_stale(self):
        self.assertEqual(parse_args(["--force"])["max_age"], 0.0)

    def test_unknown_flags_are_rejected(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args(["--nope"])

    def test_missing_values_are_rejected(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args(["--limit"])


    def test_a_truncated_landing_description_does_not_replace_the_full_one(self):
        # Coursera caps the landing page's JSON-LD description at 500 characters,
        # cut mid-word. The reviews page carries the whole thing; it must win.
        full = "A full sentence about the course. " * 60
        reviews = GOOD_FIXTURE.read_text(encoding="utf-8").replace(
            "A sample course used to test the parser.", full
        )
        landing = (
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Sample Course","description":"'
            + full[:500]
            + '"}'
            "</script>"
        )

        def fetch(url):
            return landing if url.endswith("/learn/a") else reviews

        with TemporaryDirectory() as tmp:
            scores = crawl(["learn/a"], fetch=fetch, now=STAMP, cache_dir=Path(tmp))

        self.assertEqual(scores["learn/a"]["description"], full.strip())

    def test_a_richer_landing_description_still_wins(self):
        # The rule is "longer", not "ignore the landing page": some reviews pages
        # ship boilerplate, and the landing page is then the only real description.
        reviews = GOOD_FIXTURE.read_text(encoding="utf-8").replace(
            "A sample course used to test the parser.", "Short."
        )
        landing = (
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Sample Course",'
            '"description":"A much richer description of the course."}'
            "</script>"
        )

        def fetch(url):
            return landing if url.endswith("/learn/a") else reviews

        with TemporaryDirectory() as tmp:
            scores = crawl(["learn/a"], fetch=fetch, now=STAMP, cache_dir=Path(tmp))

        self.assertEqual(scores["learn/a"]["description"], "A much richer description of the course.")

    def test_landing_page_adds_instructors_and_categories(self):
        reviews = GOOD_FIXTURE.read_text(encoding="utf-8")
        landing = (
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Sample",'
            '"instructor":{"name":"Andrew Ng"}}'
            "</script>"
            '"domains":[{"domainName":"Data Science","subdomainId":"ml",'
            '"subdomainName":"Machine Learning"}]'
        )

        def fetch(url):
            return landing if url.endswith("/learn/a") else reviews

        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            scores = crawl(["learn/a"], fetch=fetch, now=STAMP, cache_dir=directory)

            self.assertEqual(scores["learn/a"]["instructors"][0]["name"], "Andrew Ng")
            self.assertEqual(scores["learn/a"]["categories"], ["Data Science"])
            self.assertTrue(path_for("learn/a.landing", directory).exists())

    def test_the_landing_page_supplies_the_real_metadata(self):
        # Some specialization review pages ship the site's boilerplate as their
        # title and nothing else. The landing page knows the course; it must win.
        reviews = (
            '<meta property="og:title" '
            'content="Coursera | Online Courses From Top Universities. Join for Free"/>'
            'data-e2e="review-table-card"'
            '<div aria-label="Rated 4.0 out of 5 stars"></div>'
            '<div aria-label="This was helpful (3)"></div>'
            "Nov 14, 2022"
            '<div data-testid="cml-viewer"><p>'
            "A review body long enough for the adapter to treat it as the text."
            "</p></div>"
        )
        landing = (
            '<meta property="og:title" content="Medical Billing and Coding Fundamentals"/>'
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Medical Billing and Coding Fundamentals",'
            '"brand":{"name":"MedCerts"},"image":"https://example.com/x.png"}'
            "</script>"
        )

        def fetch(url):
            return landing if url.endswith("/learn/a") else reviews

        with TemporaryDirectory() as tmp:
            scores = crawl(["learn/a"], fetch=fetch, now=STAMP, cache_dir=Path(tmp))

        record = scores["learn/a"]
        self.assertEqual(record["title"], "Medical Billing and Coding Fundamentals")
        self.assertEqual(record["provider"], "MedCerts")
        self.assertEqual(record["image"], "https://example.com/x.png")
        self.assertEqual(record["reviews"], 1)

    def test_a_failed_landing_page_does_not_fail_the_course(self):
        reviews = GOOD_FIXTURE.read_text(encoding="utf-8")

        def fetch(url):
            if url.endswith("/learn/a"):
                raise RuntimeError("HTTP 404")
            return reviews

        with TemporaryDirectory() as tmp:
            scores = crawl(["learn/a"], fetch=fetch, now=STAMP, cache_dir=Path(tmp))

        self.assertEqual(scores["learn/a"]["starisk"], 2.2)
        self.assertNotIn("instructors", scores["learn/a"])


class InstructorIdentityTest(unittest.TestCase):
    def test_a_name_only_instructor_adopts_the_known_profile(self):
        scores = {
            "learn/a": {
                "instructors": [
                    {"name": "Prof. Peter J Stuckey", "slug": "peter-stuckey",
                     "url": "https://www.coursera.org/instructor/peter-stuckey",
                     "page": "peter-stuckey"}
                ]
            },
            "learn/b": {
                "instructors": [
                    {"name": "Prof. Peter J Stuckey", "slug": None,
                     "url": None, "page": "peter-j-stuckey"}
                ]
            },
        }

        resolve_instructors(scores)
        self.assertEqual(scores["learn/b"]["instructors"][0]["page"], "peter-stuckey")
        self.assertEqual(
            scores["learn/b"]["instructors"][0]["slug"], "peter-stuckey"
        )

    def test_two_different_people_keep_their_own_pages(self):
        scores = {
            "learn/a": {
                "instructors": [
                    {"name": "Martha White", "slug": "martha-white",
                     "url": "u", "page": "martha-white"}
                ]
            },
            "learn/b": {
                "instructors": [
                    {"name": "Adam White", "slug": None, "url": None, "page": "adam-white"}
                ]
            },
        }

        resolve_instructors(scores)
        self.assertEqual(scores["learn/b"]["instructors"][0]["page"], "adam-white")


class ProgressTest(unittest.TestCase):
    def test_the_line_is_fixed_width(self):
        line = progress_line(3, 10, "learn/some-course", 6.0)
        self.assertIn("  3/10", line)
        self.assertIn("learn/some-course", line)
        self.assertEqual(line.count("#"), 7)  # round(22 * 3 / 10)
        self.assertEqual(len(line), len(progress_line(1, 10, "learn/x", 6.0)))

    def test_it_reports_once_per_course_with_a_real_total(self):
        reviews = GOOD_FIXTURE.read_text(encoding="utf-8")
        calls = []

        def fetch(url):
            return reviews

        with TemporaryDirectory() as tmp:
            crawl(
                ["learn/a", "learn/b"],
                fetch=fetch,
                now=STAMP,
                cache_dir=Path(tmp),
                progress=lambda done, total, key: calls.append((done, total, key)),
            )

        self.assertEqual([call[0] for call in calls], [1, 2])
        self.assertEqual([call[1] for call in calls], [2, 2])
        self.assertEqual({call[2] for call in calls}, {"learn/a", "learn/b"})

    def test_fresh_records_are_not_counted_as_work(self):
        reviews = GOOD_FIXTURE.read_text(encoding="utf-8")
        existing = {
            "learn/a": {"starisk": 4.0, "scrapedAt": STAMP.isoformat()},
        }
        calls = []

        with TemporaryDirectory() as tmp:
            crawl(
                ["learn/a", "learn/b"],
                fetch=lambda url: reviews,
                existing=existing,
                now=STAMP,
                max_age_days=30,
                cache_dir=Path(tmp),
                progress=lambda done, total, key: calls.append((done, total, key)),
            )

        self.assertEqual(calls, [(1, 1, "learn/b")])


class CacheTest(unittest.TestCase):
    def test_roundtrip(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", "<html>hello</html>", directory)

            self.assertEqual(load_page("learn/a", directory), "<html>hello</html>")
            self.assertTrue(path_for("learn/a", directory).name.startswith("learn__a"))

    def test_store_leaves_no_temporary_file(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", "<html>hello</html>", directory)

            self.assertEqual(list(directory.glob("*.tmp")), [])

    def test_a_corrupt_cache_file_is_a_miss(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            path = path_for("learn/a", directory)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"not a gzip stream")

            self.assertIsNone(load_page("learn/a", directory))

    def test_missing_page_is_none(self):
        with TemporaryDirectory() as tmp:
            self.assertIsNone(load_page("learn/gone", Path(tmp)))

    def test_crawl_stores_what_it_fetches(self):
        html = GOOD_FIXTURE.read_text(encoding="utf-8")
        with TemporaryDirectory() as tmp:
            crawl(["learn/a"], fetch=lambda _: html, now=STAMP, cache_dir=Path(tmp))
            self.assertEqual(load_page("learn/a", Path(tmp)), html)

    def test_offline_crawl_makes_no_requests(self):
        html = GOOD_FIXTURE.read_text(encoding="utf-8")
        calls = []

        def fetch(url):
            calls.append(url)
            return html

        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", html, directory)

            scores = crawl(["learn/a"], fetch=fetch, now=STAMP, offline=True, cache_dir=directory)

        self.assertEqual(calls, [])
        self.assertEqual(scores["learn/a"]["starisk"], 2.2)

    def test_offline_crawl_does_not_throttle(self):
        # Calling `sleep` here would make a re-parse of a few hundred cached pages
        # take a quarter of an hour for no benefit: no request is being made.
        html = GOOD_FIXTURE.read_text(encoding="utf-8")
        slept = []
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", html, directory)

            crawl(
                ["learn/a"],
                fetch=lambda _: html,
                delay=1.5,
                now=STAMP,
                offline=True,
                cache_dir=directory,
                sleep=slept.append,
            )

        self.assertEqual(slept, [])

    def test_a_reparse_keeps_the_local_logo_path(self):
        # Pages only carry a remote URL, so a re-parse would otherwise undo
        # `logos.py` and every record would point back at Coursera.
        html = GOOD_FIXTURE.read_text(encoding="utf-8")
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", html, directory)
            store_page("learn/a.landing", html, directory)
            existing = {
                "learn/a": {
                    "starisk": 2.2,
                    "provider": "Test University",
                    "image": "/logos/test-university.png",
                }
            }

            scores = crawl(
                ["learn/a"], existing=existing, now=STAMP, offline=True, cache_dir=directory
            )

        self.assertEqual(scores["learn/a"]["image"], "/logos/test-university.png")

    def test_a_new_provider_drops_the_local_logo_path(self):
        # Keeping the old file here would show the previous provider's mark.
        html = GOOD_FIXTURE.read_text(encoding="utf-8")
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", html, directory)
            store_page("learn/a.landing", html, directory)
            existing = {
                "learn/a": {
                    "starisk": 2.2,
                    "provider": "Old University",
                    "image": "/logos/old-university.png",
                }
            }

            scores = crawl(
                ["learn/a"], existing=existing, now=STAMP, offline=True, cache_dir=directory
            )

        self.assertTrue(scores["learn/a"]["image"].startswith("https://"))

    def test_offline_keeps_the_original_stamp(self):
        html = GOOD_FIXTURE.read_text(encoding="utf-8")
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", html, directory)
            existing = {"learn/a": {"starisk": 9.9, "scrapedAt": "2026-01-01T00:00:00+00:00"}}

            scores = crawl(
                ["learn/a"], existing=existing, now=STAMP, offline=True, cache_dir=directory
            )

        # Re-parsed, but not re-scraped: the date must survive.
        self.assertEqual(scores["learn/a"]["starisk"], 2.2)
        self.assertEqual(scores["learn/a"]["scrapedAt"], "2026-01-01T00:00:00+00:00")

    def test_an_empty_page_does_not_erase_a_scored_record(self):
        existing = {
            "learn/a": {"starisk": 4.2, "reviews": 10, "scrapedAt": "old"}
        }

        scores = run_crawl(
            ["learn/a"],
            fetch=lambda url: EMPTY_HTML,
            existing=existing,
            now=STAMP,
        )

        self.assertEqual(scores["learn/a"]["starisk"], 4.2)
        self.assertEqual(scores["learn/a"]["scrapedAt"], STAMP.isoformat())

    def test_a_missing_landing_page_keeps_the_previous_metadata(self):
        reviews = GOOD_FIXTURE.read_text(encoding="utf-8")
        existing = {
            "learn/a": {
                "starisk": 2.2,
                "scrapedAt": "2026-01-01T00:00:00+00:00",
                "instructors": [{"name": "Ada Lovelace", "page": "ada-lovelace"}],
                "categories": ["Computer Science"],
            }
        }

        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("learn/a", reviews, directory)
            scores = crawl(
                ["learn/a"],
                existing=existing,
                now=STAMP,
                offline=True,
                cache_dir=directory,
            )

        self.assertEqual(scores["learn/a"]["instructors"], existing["learn/a"]["instructors"])
        self.assertEqual(scores["learn/a"]["categories"], ["Computer Science"])

    def test_offline_missing_cache_leaves_a_good_record_alone(self):
        with TemporaryDirectory() as tmp:
            existing = {"learn/a": {"starisk": 3.3, "scrapedAt": "2026-01-01T00:00:00+00:00"}}

            scores = crawl(
                ["learn/a"], existing=existing, now=STAMP, offline=True, cache_dir=Path(tmp)
            )

        self.assertEqual(scores["learn/a"]["starisk"], 3.3)
        self.assertNotIn("error", scores["learn/a"])

    def test_offline_without_a_cached_page_writes_nothing(self):
        # Reparsing cannot invent data. A queued source that was never fetched is
        # not an error about the course, so it must not land in scores.json.
        with TemporaryDirectory() as tmp:
            scores = crawl(["learn/a"], now=STAMP, offline=True, cache_dir=Path(tmp))

        self.assertEqual(scores, {})


class ExcerptTest(unittest.TestCase):
    def test_short_text_is_untouched(self):
        self.assertEqual(excerpt("A short review."), "A short review.")

    def test_prefers_a_sentence_end(self):
        text = "A" * 120 + ". " + "B" * 200
        result = excerpt(text, limit=200)

        self.assertTrue(result.endswith(". …"))
        self.assertLessEqual(len(result), 125)

    def test_never_ends_mid_word(self):
        text = "word " * 200
        result = excerpt(text.strip(), limit=100)

        self.assertTrue(result.endswith("word…"))
        self.assertNotIn("wor …", result)

    def test_collapses_whitespace(self):
        self.assertEqual(excerpt("a\n\nb   c"), "a b c")

    def test_empty(self):
        self.assertEqual(excerpt(""), "")
        self.assertEqual(excerpt(None), "")


class TopReviewTest(unittest.TestCase):
    @staticmethod
    def review(stars, likes=0, text=None):
        return {"stars": stars, "likes": likes, "text": text, "age_days": 1}

    def test_critical_with_text_wins(self):
        top = _top_review([self.review(5.0, 50, "great"), self.review(2.0, 5, "meh")])

        self.assertEqual(top["kind"], "dissent")
        self.assertEqual(top["text"], "meh")

    def test_rating_only_criticals_fall_back_to_consensus(self):
        # Every 1-3 star review is a bare rating, so there is no dissent to quote.
        top = _top_review([self.review(5.0, 8, "great"), self.review(1.0, 9, None)])

        self.assertEqual(top["kind"], "consensus")
        self.assertEqual(top["stars"], 5.0)

    def test_nothing_with_text_is_none(self):
        self.assertIsNone(_top_review([self.review(1.0, 3, None)]))


class SummarizeTest(unittest.TestCase):
    def test_counts_what_the_gate_reads(self):
        stats = summarize(
            {
                "learn/a": {"starisk": 4.2, "reviews": 20},
                "learn/b": {"no_reviews": True},
                "learn/c": {"starisk": 3.0, "error": "fetch: timeout"},
            }
        )

        self.assertEqual(stats["records"], 3)
        self.assertEqual(stats["scored"], 2)
        self.assertEqual(stats["no_reviews"], 1)
        self.assertEqual(stats["errors"], 1)
        self.assertFalse(stats["rate_limited"])

    def test_a_rate_limited_landing_page_is_still_partial(self):
        stats = summarize(
            {"learn/a": {"starisk": 4.2, "landing_error": "rate limited: 429"}}
        )

        self.assertTrue(stats["rate_limited"])
        self.assertEqual(stats["scored"], 1)


class FamilyTest(unittest.TestCase):
    """A product's family comes from the sitemap, not from the path it arrived on."""

    PROJECTS = frozenset({"chatgpt-for-beginners", "create-a-timeline"})

    def test_a_project_linked_as_a_course_is_keyed_as_a_project(self):
        expected = "projects/chatgpt-for-beginners"
        self.assertEqual(canonical_source("learn/chatgpt-for-beginners", self.PROJECTS), expected)
        self.assertEqual(canonical_source("chatgpt-for-beginners", self.PROJECTS), expected)
        self.assertEqual(
            canonical_source(
                "https://www.coursera.org/learn/chatgpt-for-beginners/reviews",
                self.PROJECTS,
            ),
            expected,
        )

    def test_a_course_is_left_alone(self):
        self.assertEqual(
            canonical_source("learn/algorithms", self.PROJECTS), "learn/algorithms"
        )
        self.assertEqual(
            canonical_source("specializations/algorithms", self.PROJECTS),
            "specializations/algorithms",
        )

    def test_an_explicit_project_key_is_trusted(self):
        self.assertEqual(canonical_source("projects/not-in-the-list", self.PROJECTS), "projects/not-in-the-list")

    def test_variants_of_one_product_collapse_to_one_key(self):
        sources = [
            "learn/chatgpt-for-beginners",
            "projects/chatgpt-for-beginners",
            "https://www.coursera.org/projects/chatgpt-for-beginners",
        ]

        self.assertEqual(
            unique_sources(sources, self.PROJECTS), ["projects/chatgpt-for-beginners"]
        )

    def test_a_canonical_url_names_the_family(self):
        self.assertEqual(key_from_url("https://www.coursera.org/projects/x"), "projects/x")
        self.assertEqual(key_from_url("https://www.coursera.org/learn/x"), "learn/x")
        self.assertIsNone(key_from_url(None))
        self.assertIsNone(key_from_url("https://example.com/projects/x"))
        self.assertIsNone(key_from_url("https://www.coursera.org/specializations/x"))

    def test_replacing_a_source_keeps_its_position(self):
        sources = ["learn/a", "learn/chatgpt", "learn/b"]

        replace_source(sources, "learn/chatgpt", "projects/chatgpt")

        self.assertEqual(sources, ["learn/a", "projects/chatgpt", "learn/b"])

    def test_replacing_into_an_existing_key_drops_the_duplicate(self):
        sources = ["learn/a", "learn/chatgpt", "projects/chatgpt"]

        replace_source(sources, "learn/chatgpt", "projects/chatgpt")

        self.assertEqual(sources, ["learn/a", "projects/chatgpt"])


class RekeyTest(unittest.TestCase):
    """The landing page's canonical path corrects a key the sitemap could not."""

    def setUp(self):
        self.reviews = GOOD_FIXTURE.read_text(encoding="utf-8")

    def landing(self, url):
        return (
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Sample Course",'
            f'"url":"{url}","provider":{{"name":"Test University"}}'
            "}</script>"
        )

    def crawl_with_landing(self, url, sources, **kwargs):
        def fetch(address):
            if address.endswith("/reviews"):
                return self.reviews
            return self.landing(url)

        return run_crawl(
            sources,
            fetch=fetch,
            delay=0,
            now=STAMP,
            sleep=lambda _: None,
            projects=frozenset(),
            **kwargs,
        )

    def test_a_project_under_a_learn_key_moves_to_its_canonical_key(self):
        sources = ["learn/chatgpt-for-beginners"]
        problems = []

        scores = self.crawl_with_landing(
            "https://www.coursera.org/projects/chatgpt-for-beginners",
            sources,
            problems=problems,
        )

        self.assertNotIn("learn/chatgpt-for-beginners", scores)
        self.assertIn("projects/chatgpt-for-beginners", scores)
        self.assertEqual(scores["projects/chatgpt-for-beginners"]["type"], "project")
        self.assertEqual(
            scores["projects/chatgpt-for-beginners"]["slug"],
            "projects/chatgpt-for-beginners",
        )
        self.assertEqual(sources, ["projects/chatgpt-for-beginners"])
        self.assertTrue(any("rekey" in line for line in problems))

    def test_a_duplicate_target_is_merged_into_one_record(self):
        existing = {
            "projects/chatgpt-for-beginners": {
                "starisk": 4.9,
                "reviews": 3,
                "scrapedAt": "2020-01-01T00:00:00+00:00",
            }
        }

        scores = self.crawl_with_landing(
            "https://www.coursera.org/projects/chatgpt-for-beginners",
            ["learn/chatgpt-for-beginners"],
            existing=existing,
        )

        self.assertNotIn("learn/chatgpt-for-beginners", scores)
        self.assertEqual(list(scores), ["projects/chatgpt-for-beginners"])

    def test_a_different_slug_in_the_same_family_is_not_a_rekey(self):
        # Localized aliases are a different problem: only the family is compared,
        # so a course is never renamed out from under its own URL.
        scores = self.crawl_with_landing(
            "https://www.coursera.org/learn/some-other-slug", ["learn/alias"]
        )

        self.assertIn("learn/alias", scores)
        self.assertNotIn("learn/some-other-slug", scores)

    def test_a_different_product_is_never_renamed_onto(self):
        # A stray JSON-LD node must not turn one record into another product.
        scores = self.crawl_with_landing(
            "https://www.coursera.org/projects/unrelated-project", ["learn/alias"]
        )

        self.assertIn("learn/alias", scores)
        self.assertNotIn("projects/unrelated-project", scores)

    def test_a_landing_page_without_a_url_changes_nothing(self):
        scores = run_crawl(
            ["learn/alias"],
            fetch=lambda address: self.reviews
            if address.endswith("/reviews")
            else "<html><body>no json-ld</body></html>",
            delay=0,
            now=STAMP,
            sleep=lambda _: None,
            projects=frozenset(),
        )

        self.assertIn("learn/alias", scores)


class FamilyMigrationTest(unittest.TestCase):
    """A canonical source must not create a second record for a scored product."""

    def test_a_fresh_alias_record_moves_instead_of_being_fetched(self):
        calls = []
        existing = {
            "learn/chatgpt": {
                "starisk": 4.7,
                "reviews": 20,
                "scrapedAt": STAMP.isoformat(),
                "type": "course",
                "slug": "learn/chatgpt",
            }
        }
        sources = ["learn/chatgpt"]

        scores = run_crawl(
            sources,
            existing=existing,
            fetch=lambda url: calls.append(url) or GOOD_FIXTURE.read_text(encoding="utf-8"),
            now=STAMP,
            max_age_days=30,
            projects=frozenset({"chatgpt"}),
            delay=0,
            sleep=lambda _: None,
        )

        self.assertEqual(calls, [])
        self.assertEqual(list(scores), ["projects/chatgpt"])
        self.assertEqual(scores["projects/chatgpt"]["type"], "project")
        self.assertEqual(scores["projects/chatgpt"]["slug"], "projects/chatgpt")
        self.assertEqual(sources, ["projects/chatgpt"])

    def test_two_keys_for_one_product_merge_keeping_the_fresher(self):
        existing = {
            "learn/chatgpt": {"starisk": 4.0, "scrapedAt": "2026-01-01T00:00:00+00:00"},
            "projects/chatgpt": {
                "starisk": 4.9,
                "scrapedAt": "2026-02-01T00:00:00+00:00",
            },
        }

        scores = run_crawl([], existing=existing, projects=frozenset({"chatgpt"}))

        self.assertEqual(list(scores), ["projects/chatgpt"])
        self.assertEqual(scores["projects/chatgpt"]["starisk"], 4.9)


class RekeyStatsTest(unittest.TestCase):
    def test_a_rename_is_not_an_addition(self):
        stats = build_stats(
            {"learn/chatgpt": {"starisk": 4.0}},
            {"projects/chatgpt": {"starisk": 4.0}},
            [],
            {},
            STAMP,
        )

        self.assertEqual(stats["rekeyed"], 1)
        self.assertEqual(stats["added"], 0)

    def test_an_ordinary_addition_still_counts(self):
        stats = build_stats({}, {"learn/x": {"starisk": 4.0}}, [], {}, STAMP)

        self.assertEqual(stats["rekeyed"], 0)
        self.assertEqual(stats["added"], 1)

    def test_a_merge_of_two_existing_keys_is_not_a_negative_addition(self):
        stats = build_stats(
            {"learn/chatgpt": {"starisk": 4.0}, "projects/chatgpt": {"starisk": 4.0}},
            {"projects/chatgpt": {"starisk": 4.0}},
            [],
            {},
            STAMP,
        )

        self.assertEqual(stats["rekeyed"], 1)
        self.assertEqual(stats["added"], 0)

    def test_renamed_keys_ignores_unrelated_changes(self):
        self.assertEqual(
            renamed_keys({"learn/a": {}, "learn/b": {}}, {"learn/a": {}, "learn/c": {}}),
            [],
        )


if __name__ == "__main__":
    unittest.main()
