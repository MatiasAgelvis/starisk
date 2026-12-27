import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from starisk.cache import load_page, store_page
from starisk.fetch import Retired
from starisk.groupings import (
    build_groupings,
    discover_candidates,
    extract_grouping,
    fetch_missing,
    grouping_key,
    interleave,
    load_seed_keys,
    main,
    read_index,
    read_seeds,
    refuse_reason,
    spread,
)
from starisk.sitemap import procert_slugs

PAGE = (
    '<meta property="og:title" content="Algorithms">'
    '<a href="/learn/algorithms-part1?specialization=algorithms" '
    'data-e2e="sdp-course-list-link">A</a>'
    '<a href="/learn/algorithms-part2?specialization=algorithms" '
    'data-e2e="sdp-course-list-link">B</a>'
    '<a href="/learn/algorithms-part1" data-e2e="sdp-course-list-link">A again</a>'
)

# A program page has no written reviews, only Coursera's pooled rating.
RATED_PAGE = (
    '<meta property="og:title" content="Algorithms">'
    '<script type="application/ld+json">'
    '{"@type":"Product","name":"Algorithms",'
    '"description":"Offered by Test U. Learn algorithms.",'
    '"aggregateRating":{"@type":"AggregateRating","ratingValue":"4.7","ratingCount":3408}}'
    "</script>"
    '<a href="/learn/algorithms-part1" data-e2e="sdp-course-list-link">A</a>'
)


class ProjectMemberTest(unittest.TestCase):
    def test_a_project_member_is_not_keyed_as_a_course(self):
        grouping = extract_grouping(
            PAGE, "specializations/algorithms", frozenset({"algorithms-part1"})
        )

        self.assertEqual(
            grouping["courses"], ["projects/algorithms-part1", "learn/algorithms-part2"]
        )

    def test_without_the_index_every_member_stays_a_course(self):
        grouping = extract_grouping(PAGE, "specializations/algorithms")

        self.assertEqual(grouping["courses"], ["learn/algorithms-part1", "learn/algorithms-part2"])


class GroupingKeyTest(unittest.TestCase):
    def test_specialization_and_professional_certificate_pages(self):
        self.assertEqual(
            grouping_key(Path("specializations__algorithms.html.gz")),
            "specializations/algorithms",
        )
        self.assertEqual(
            grouping_key(Path("professional-certificates__google-data-analytics.html.gz")),
            "professional-certificates/google-data-analytics",
        )

    def test_course_and_landing_pages_are_ignored(self):
        self.assertIsNone(grouping_key(Path("learn__algorithms-part1.html.gz")))
        self.assertIsNone(grouping_key(Path("learn__algorithms-part1.landing.html.gz")))
        self.assertEqual(
            grouping_key(Path("specializations__algorithms.landing.html.gz")),
            "specializations/algorithms",
        )
        self.assertIsNone(grouping_key(Path("specializations__algorithms.txt")))


class ExtractGroupingTest(unittest.TestCase):
    def test_reads_title_type_url_and_unique_courses(self):
        grouping = extract_grouping(PAGE, "specializations/algorithms")

        self.assertEqual(grouping["key"], "specializations/algorithms")
        self.assertEqual(grouping["type"], "specialization")
        self.assertEqual(grouping["title"], "Algorithms")
        self.assertEqual(
            grouping["url"], "https://www.coursera.org/specializations/algorithms"
        )
        self.assertEqual(
            grouping["courses"],
            ["learn/algorithms-part1", "learn/algorithms-part2"],
        )

    def test_professional_certificates_have_their_own_type(self):
        grouping = extract_grouping(PAGE, "professional-certificates/google-data-analytics")

        self.assertEqual(grouping["type"], "professional-certificate")

    def test_reads_the_bundle_rating_and_never_scores_the_program(self):
        grouping = extract_grouping(RATED_PAGE, "specializations/algorithms")

        self.assertEqual(grouping["coursera"], 4.7)
        self.assertEqual(grouping["ratings_total"], 3408)
        self.assertEqual(grouping["description"], "Offered by Test U. Learn algorithms.")
        # The page's review widget belongs to one of its courses, so nothing that
        # looks like a score may come out of here.
        self.assertNotIn("starisk", grouping)
        self.assertNotIn("reviews", grouping)
        self.assertNotIn("top_review", grouping)

    def test_a_page_without_courses_is_not_a_program(self):
        self.assertIsNone(extract_grouping("<html></html>", "specializations/empty"))

    def test_a_page_without_a_description_omits_the_field(self):
        grouping = extract_grouping(PAGE, "specializations/algorithms")

        self.assertNotIn("description", grouping)

    def test_prefers_the_full_apollo_description_over_the_truncated_json_ld(self):
        page = (
            '<meta property="og:title" content="Algorithms">'
            '<script type="application/ld+json">'
            '{"@type":"Product","name":"Algorithms",'
            '"description":"Offered by Test U. Learn ... Enroll for free."}'
            "</script>"
            '<script>window.__APOLLO_STATE__ = {"DescriptionPage_SpecializationPage:x":'
            '{"cmlDescription":{"__typename":"CmlContent",'
            '"cmlValue":"<co-content><text>Full description.</text>'
            '<list><li><text>First item</text></li></list>'
            '</co-content>"}}}</script>'
            '<a href="/learn/algorithms-part1" data-e2e="sdp-course-list-link">A</a>'
        )

        grouping = extract_grouping(page, "specializations/algorithms")

        self.assertEqual(grouping["description"], "Full description.\n\n• First item")

    def test_boilerplate_titles_are_not_programs(self):
        html = (
            '<meta property="og:title" '
            'content="Coursera | Online Courses From Top Universities. Join for Free">'
            '<a href="/learn/a" data-e2e="sdp-course-list-link">A</a>'
        )

        self.assertIsNone(extract_grouping(html, "specializations/boilerplate"))


class BuildGroupingsTest(unittest.TestCase):
    def test_reads_only_program_pages_from_the_cache(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page("specializations/algorithms", PAGE, directory)
            store_page("learn/algorithms-part1", PAGE, directory)

            groupings = build_groupings(directory)

        self.assertEqual(list(groupings), ["specializations/algorithms"])
        self.assertEqual(len(groupings["specializations/algorithms"]["courses"]), 2)

    def test_falls_back_to_the_landing_copy(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            # A specialization that is also a crawl source can have a boilerplate
            # base page and the real course list in its `.landing` copy.
            store_page("specializations/algorithms", "<html></html>", directory)
            store_page("specializations/algorithms.landing", PAGE, directory)

            groupings = build_groupings(directory)

        self.assertIn("specializations/algorithms", groupings)
        self.assertEqual(len(groupings["specializations/algorithms"]["courses"]), 2)

    def test_a_published_program_survives_a_missing_page(self):
        published = {
            "specializations/algorithms": {
                "key": "specializations/algorithms",
                "courses": ["learn/algorithms-part1"],
            }
        }

        with TemporaryDirectory() as tmp:
            groupings = build_groupings(Path(tmp), previous=published)

        # A capped fetch leaves the entry stale, not gone — and not a refusal.
        self.assertEqual(groupings, published)
        self.assertIsNone(refuse_reason(groupings, published))

    def test_a_cached_page_replaces_the_carried_entry(self):
        published = {
            "specializations/algorithms": {
                "key": "specializations/algorithms",
                "courses": ["learn/old"],
            }
        }

        with TemporaryDirectory() as tmp:
            store_page("specializations/algorithms", PAGE, Path(tmp))
            groupings = build_groupings(Path(tmp), previous=published)

        self.assertEqual(len(groupings["specializations/algorithms"]["courses"]), 2)

    def test_a_tombstoned_program_is_not_carried(self):
        published = {"specializations/algorithms": {"key": "specializations/algorithms"}}

        with TemporaryDirectory() as tmp:
            groupings = build_groupings(
                Path(tmp),
                previous=published,
                retired={"specializations/algorithms": {}},
            )

        self.assertEqual(groupings, {})


class SeedTest(unittest.TestCase):
    def test_load_seed_keys_filters_and_dedupes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "programs.json"
            path.write_text(
                json.dumps(
                    [
                        "professional-certificates/ibm-data-science",
                        "learn/not-a-program",
                        "specializations/algorithms",
                        "specializations/algorithms",
                        "bad",
                    ]
                ),
                encoding="utf-8",
            )

            keys = load_seed_keys(path, index_path=Path(tmp) / "missing.json")

        self.assertEqual(
            keys,
            ["professional-certificates/ibm-data-science", "specializations/algorithms"],
        )

    def test_published_programs_are_seeds_too(self):
        """A fresh clone has no cache: the index says which pages to fetch back."""
        with TemporaryDirectory() as tmp:
            seeds = Path(tmp) / "programs.json"
            seeds.write_text(json.dumps(["professional-certificates/ibm-data-science"]), encoding="utf-8")
            index = Path(tmp) / "groupings.json"
            index.write_text(
                json.dumps({"specializations/algorithms": {"key": "specializations/algorithms"}}),
                encoding="utf-8",
            )

            keys = load_seed_keys(seeds, index_path=index)

        self.assertEqual(
            keys,
            # Published first: a cold cache must not lose them to a fetch budget.
            ["specializations/algorithms", "professional-certificates/ibm-data-science"],
        )

    def test_a_missing_seed_is_fetched_once(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return PAGE

        def failing(url):
            raise AssertionError("should not fetch a cached page")

        key = "professional-certificates/ibm-data-science"
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            first = fetch_missing([key], fetch=fetch, cache_dir=directory)
            second = fetch_missing([key], fetch=failing, cache_dir=directory)

            self.assertEqual(first, 1)
            self.assertEqual(second, 0)
            self.assertEqual(load_page(key, directory), PAGE)

        self.assertEqual(calls, [f"https://www.coursera.org/{key}"])

    def test_fetches_no_more_than_the_budget(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return PAGE

        with TemporaryDirectory() as tmp:
            fetched = fetch_missing(
                [
                    "specializations/a",
                    "specializations/b",
                    "specializations/c",
                ],
                fetch=fetch,
                cache_dir=Path(tmp),
                limit=2,
            )

        self.assertEqual(fetched, 2)
        self.assertEqual(len(calls), 2)

    def test_a_landing_copy_counts_as_cached(self):
        key = "professional-certificates/ibm-data-science"

        def failing(url):
            raise AssertionError("should not fetch a cached page")

        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            store_page(f"{key}.landing", PAGE, directory)

            self.assertEqual(fetch_missing([key], fetch=failing, cache_dir=directory), 0)

    def test_an_alias_page_is_cached_under_its_canonical_key_too(self):
        page = (
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Google Data Analytics",'
            '"url":"https://www.coursera.org/professional-certificates/'
            'google-data-analytics"}'
            "</script>"
        )
        alias = "professional-certificates/analitik-data-google"
        canonical = "professional-certificates/google-data-analytics"

        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            fetch_missing([alias], fetch=lambda url: page, cache_dir=directory)

            self.assertEqual(load_page(alias, directory), page)
            self.assertEqual(load_page(canonical, directory), page)


class RefuseReasonTest(unittest.TestCase):
    def test_an_empty_rebuild_over_a_full_index_is_refused(self):
        reason = refuse_reason({}, {"specializations/a": {}, "specializations/b": {}})

        self.assertIn("page cache", reason)
        self.assertIn("over 2", reason)

    def test_a_partial_rebuild_is_refused_too(self):
        reason = refuse_reason(
            {"specializations/a": {}},
            {"specializations/a": {}, "specializations/b": {}},
        )

        self.assertIsNotNone(reason)

    def test_the_same_index_is_written(self):
        index = {"specializations/a": {}}

        self.assertIsNone(refuse_reason(index, index))

    def test_growth_is_written(self):
        self.assertIsNone(refuse_reason({"a": {}, "b": {}}, {"a": {}}))

    def test_force_overrides(self):
        self.assertIsNone(refuse_reason({}, {"a": {}}, force=True))

    def test_one_program_can_lose_ratings(self):
        # Coursera recounts a bundle; that is news, not corruption.
        self.assertIsNone(
            refuse_reason(
                {"specializations/a": {"ratings_total": 900}},
                {"specializations/a": {"ratings_total": 1000}},
            )
        )

    def test_a_program_that_gained_ratings_is_written(self):
        self.assertIsNone(
            refuse_reason(
                {"specializations/a": {"ratings_total": 1000}},
                {"specializations/a": {"ratings_total": 900}},
            )
        )

    def test_one_bundle_rating_can_move(self):
        self.assertIsNone(
            refuse_reason(
                {"specializations/a": {"coursera": 3.1}},
                {"specializations/a": {"coursera": 3.4}},
            )
        )

    def test_one_course_list_can_change(self):
        self.assertIsNone(
            refuse_reason(
                {"specializations/a": {"courses": ["learn/x"]}},
                {"specializations/a": {"courses": ["learn/x", "learn/y"]}},
            )
        )

    def test_widespread_movement_is_refused(self):
        # The actual stale-cache signature: a batch of programs all dropping at
        # once, not one bundle Coursera recounted.
        previous = {f"specializations/p{index}": {"ratings_total": 100} for index in range(10)}
        new = {
            key: {"ratings_total": 90 if index < 6 else 100}
            for index, key in enumerate(previous)
        }

        reason = refuse_reason(new, previous)

        self.assertIn("6 of 10", reason)
        self.assertIn("stale cache", reason)

    def test_a_small_index_tolerates_a_few_moves(self):
        previous = {f"specializations/p{index}": {"ratings_total": 100} for index in range(3)}
        new = {
            key: {"ratings_total": 90 if index < 2 else 100}
            for index, key in enumerate(previous)
        }

        self.assertIsNone(refuse_reason(new, previous))

    def test_a_dropped_program_is_refused_even_when_the_count_matches(self):
        reason = refuse_reason(
            {"specializations/b": {}, "specializations/c": {}},
            {"specializations/a": {}, "specializations/b": {}},
        )

        self.assertIn("specializations/a", reason)

    def test_force_publishes_a_regression(self):
        self.assertIsNone(
            refuse_reason(
                {"specializations/a": {"ratings_total": 900}},
                {"specializations/a": {"ratings_total": 1000}},
                force=True,
            )
        )


class SpreadTest(unittest.TestCase):
    def test_is_a_permutation_and_ignores_the_input_order(self):
        slugs = [f"course-{index:03d}" for index in range(50)]

        spread_slugs = spread(slugs)

        self.assertEqual(sorted(spread_slugs), sorted(slugs))
        self.assertEqual(spread_slugs, spread(list(reversed(slugs))))

    def test_is_not_the_alphabetical_head(self):
        slugs = [f"course-{index:04d}" for index in range(1000)]

        first = spread(slugs)[:20]

        self.assertNotEqual(first, slugs[:20])
        # The first batch reaches well past the start of the alphabet.
        self.assertTrue(any(slugs.index(slug) >= 500 for slug in first))

    def test_a_new_slug_does_not_reorder_the_existing_ones(self):
        slugs = [f"course-{index:03d}" for index in range(100)]

        before = spread(slugs)
        after = spread([*slugs, "course-new"])

        self.assertEqual([slug for slug in after if slug in set(slugs)], before)


class DiscoverTest(unittest.TestCase):
    def test_walks_the_sitemap_and_skips_what_is_known(self):
        candidates = discover_candidates(
            {"specializations/known": {}},
            ["specializations/seeded"],
            {"specializations/dead": {}},
            ["known", "seeded", "dead", "fresh-a", "fresh-b"],
            limit=1,
        )

        self.assertEqual(candidates, ["specializations/fresh-a"])

    def test_an_exhausted_sitemap_yields_nothing(self):
        self.assertEqual(
            discover_candidates({"specializations/done": {}}, [], {}, ["done"], limit=5),
            [],
        )

    def test_a_cached_page_that_never_parsed_is_not_a_candidate(self):
        # Fetched, but with no course list to publish: not in the index, not a
        # seed, not retired. It must not sit at the head of the walk forever.
        candidates = discover_candidates(
            {},
            [],
            {},
            ["silent", "fresh"],
            limit=5,
            cached=["specializations/silent"],
        )

        self.assertEqual(candidates, ["specializations/fresh"])

    def test_the_kind_prefixes_the_candidate(self):
        candidates = discover_candidates(
            {},
            [],
            {},
            ["google-data-analytics"],
            limit=5,
            kind="professional-certificates",
        )

        self.assertEqual(
            candidates, ["professional-certificates/google-data-analytics"]
        )


class InterleaveTest(unittest.TestCase):
    def test_round_robins_and_respects_the_shared_budget(self):
        pools = [
            ["specializations/a", "specializations/b"],
            ["professional-certificates/p"],
        ]

        self.assertEqual(
            interleave(pools, 3),
            ["specializations/a", "professional-certificates/p", "specializations/b"],
        )

    def test_an_exhausted_source_does_not_block_the_other(self):
        pools = [[], ["professional-certificates/p", "professional-certificates/q"]]

        self.assertEqual(
            interleave(pools, 2),
            ["professional-certificates/p", "professional-certificates/q"],
        )


class ProcertSlugsTest(unittest.TestCase):
    def test_keeps_professional_certificates_and_drops_marketing_pages(self):
        xml = (
            "<url><loc>https://www.coursera.org/professional-certificates/google-data-analytics</loc></url>"
            "<url><loc>https://www.coursera.org/certificates/advance-your-career</loc></url>"
        )

        with TemporaryDirectory() as tmp:
            slugs = procert_slugs(fetch=lambda url: xml, cache_path=Path(tmp) / "procert.txt")

        self.assertEqual(slugs, ["google-data-analytics"])

    def test_reads_the_seed_list(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "programs.json"
            path.write_text('["specializations/a", " ", "professional-certificates/b"]')

            self.assertEqual(
                read_seeds(path),
                ["specializations/a", "professional-certificates/b"],
            )

    def test_a_missing_seed_file_is_empty_not_a_crash(self):
        self.assertEqual(read_seeds(Path("/nonexistent/programs.json")), [])


class FetchMissingTest(unittest.TestCase):
    def test_a_dead_program_page_is_tombstoned_once(self):
        calls = []
        retired = {}

        def fetch(url):
            calls.append(url)
            raise Retired(f"HTTP 404 for {url}")

        with TemporaryDirectory() as tmp:
            fetched = fetch_missing(
                ["specializations/dead", "specializations/dead"],
                fetch=fetch,
                cache_dir=Path(tmp) / "pages",
                retired=retired,
            )

        self.assertEqual(fetched, 0)
        self.assertIn("specializations/dead", retired)
        self.assertEqual(len(calls), 1)


class LoadSlugsTest(unittest.TestCase):
    def test_a_missing_file_is_an_empty_index(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(read_index(Path(tmp) / "groupings.json"), {})

    def test_a_broken_file_is_an_empty_index(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "groupings.json"
            path.write_text("{not json", encoding="utf-8")

            self.assertEqual(read_index(path), {})


class RefusalReportTest(unittest.TestCase):
    def test_main_hands_the_refusal_reason_to_its_caller(self):
        reasons = []

        with (
            mock.patch("starisk.groupings.build_groupings", return_value={}),
            mock.patch("starisk.groupings.cached_grouping_keys", return_value=[]),
            mock.patch(
                "starisk.groupings.read_index",
                return_value={"specializations/a": {}},
            ),
        ):
            code = main(["--write"], on_refusal=reasons.append)

        self.assertEqual(code, 1)
        self.assertEqual(len(reasons), 1)
        self.assertIn("page cache", reasons[0])


class CanonicalAliasTest(unittest.TestCase):
    def test_a_localized_alias_does_not_become_a_second_program(self):
        page = (
            '<meta property="og:title" content="Google Data Analytics">'
            '<script type="application/ld+json">'
            '{"@type":"Course","name":"Google Data Analytics",'
            '"url":"https://www.coursera.org/professional-certificates/'
            'google-data-analytics"}'
            "</script>"
            '<a href="/learn/course-a" data-e2e="sdp-course-list-link">A</a>'
        )

        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            store_page("professional-certificates/google-data-analytics", page, tmp)
            store_page(
                "professional-certificates/analytique-des-donnees-google", page, tmp
            )

            groupings = build_groupings(directory=tmp)

        self.assertEqual(
            list(groupings), ["professional-certificates/google-data-analytics"]
        )


class SitemapRefreshTest(unittest.TestCase):
    def _discover(self, argv):
        with (
            mock.patch("starisk.groupings.program_slugs", return_value=[]) as spec,
            mock.patch("starisk.groupings.procert_slugs", return_value=[]) as cert,
            mock.patch("starisk.groupings.read_index", return_value={}),
            mock.patch("starisk.groupings.read_seeds", return_value=[]),
            mock.patch("starisk.groupings.cached_grouping_keys", return_value=[]),
            mock.patch("starisk.groupings.build_groupings", return_value={}),
        ):
            main(argv)
        return spec, cert

    def test_discovery_reuses_the_cached_sitemaps_by_default(self):
        spec, cert = self._discover(["--discover"])
        spec.assert_called_once_with(refresh=False)
        cert.assert_called_once_with(refresh=False)

    def test_discovery_can_refresh_the_sitemaps(self):
        spec, cert = self._discover(["--discover", "--refresh"])
        spec.assert_called_once_with(refresh=True)
        cert.assert_called_once_with(refresh=True)


if __name__ == "__main__":
    unittest.main()
