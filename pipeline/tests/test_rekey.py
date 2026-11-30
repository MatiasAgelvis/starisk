import json
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from starisk import rekey
from starisk.rekey import (
    Move,
    migrate,
    redirects_to_project,
    rekey_groupings,
    rekey_scores,
    rekey_sources,
)

PROJECTS = frozenset({"chatgpt-for-beginners"})

SCORES = {
    "learn/chatgpt-for-beginners": {
        "starisk": 4.7,
        "scrapedAt": "2026-11-29T22:05:26+00:00",
    },
    "learn/algorithms": {"starisk": 4.8, "scrapedAt": "2026-01-01T00:00:00+00:00"},
    "projects/chatgpt-for-beginners": {
        "starisk": 4.7,
        "scrapedAt": "2026-11-30T03:33:24+00:00",
    },
}


class ScoresTest(unittest.TestCase):
    def test_moves_the_alias_and_keeps_the_earliest_position(self):
        scores, moves = rekey_scores(SCORES, PROJECTS)

        self.assertEqual(list(scores), ["projects/chatgpt-for-beginners", "learn/algorithms"])
        self.assertEqual(moves, [Move("learn/chatgpt-for-beginners", "projects/chatgpt-for-beginners", True)])

    def test_a_merge_keeps_the_fresher_parse(self):
        scores, _ = rekey_scores(SCORES, PROJECTS)

        self.assertEqual(
            scores["projects/chatgpt-for-beginners"]["scrapedAt"], "2026-11-30T03:33:24+00:00"
        )

    def test_a_moved_record_names_its_new_family(self):
        scores, _ = rekey_scores(
            {"learn/x": {"starisk": 4.0, "type": "course", "slug": "learn/x"}},
            frozenset({"x"}),
        )

        self.assertEqual(scores["projects/x"]["type"], "project")
        self.assertEqual(scores["projects/x"]["slug"], "projects/x")

    def test_a_record_without_a_stamp_loses_to_one_with_it(self):
        scores, _ = rekey_scores(
            {
                "learn/x": {"starisk": 1.0},
                "projects/x": {"starisk": 2.0, "scrapedAt": "2026-01-01T00:00:00+00:00"},
            },
            frozenset({"x"}),
        )

        self.assertEqual(scores["projects/x"]["starisk"], 2.0)

    def test_a_blocked_key_is_left_alone(self):
        scores, moves = rekey_scores(SCORES, PROJECTS, frozenset({"learn/chatgpt-for-beginners"}))

        self.assertEqual(moves, [])
        self.assertEqual(list(scores), list(SCORES))


class SourcesTest(unittest.TestCase):
    def test_the_queue_loses_the_alias_and_keeps_its_order(self):
        sources = ["learn/chatgpt-for-beginners", "learn/algorithms", "projects/chatgpt-for-beginners"]

        self.assertEqual(
            rekey_sources(sources, PROJECTS), ["projects/chatgpt-for-beginners", "learn/algorithms"]
        )


class GroupingsTest(unittest.TestCase):
    def test_members_follow_their_scores(self):
        groupings = {
            "specializations/excel": {
                "key": "specializations/excel",
                "courses": ["learn/chatgpt-for-beginners", "learn/algorithms"],
            }
        }

        out = rekey_groupings(groupings, PROJECTS)

        self.assertEqual(
            out["specializations/excel"]["courses"],
            ["projects/chatgpt-for-beginners", "learn/algorithms"],
        )
        self.assertEqual(out["specializations/excel"]["key"], "specializations/excel")


class IdempotenceTest(unittest.TestCase):
    def test_a_second_pass_changes_nothing(self):
        sources, scores, groupings, _ = migrate(
            ["learn/chatgpt-for-beginners", "learn/algorithms"],
            SCORES,
            {"specializations/excel": {"courses": ["learn/chatgpt-for-beginners"]}},
            PROJECTS,
        )

        again = migrate(sources, scores, groupings, PROJECTS)

        self.assertEqual(again[0], sources)
        self.assertEqual(again[1], scores)
        self.assertEqual(again[2], groupings)
        self.assertEqual(again[3], [])


class _FakeOpener:
    def __init__(self, code=302, location=None):
        self.code = code
        self.location = location

    def open(self, request, timeout=None):
        if self.location is None:
            return object()
        headers = Message()
        headers["Location"] = self.location
        raise urllib.error.HTTPError(request.full_url, self.code, "Found", headers, None)


class RedirectTest(unittest.TestCase):
    def test_a_project_alias_is_confirmed(self):
        opener = _FakeOpener(302, "https://www.coursera.org/projects/chatgpt-for-beginners")

        self.assertTrue(redirects_to_project("chatgpt-for-beginners", opener=opener))

    def test_a_redirect_somewhere_else_is_not(self):
        opener = _FakeOpener(302, "https://www.coursera.org/learn/other")

        self.assertFalse(redirects_to_project("chatgpt-for-beginners", opener=opener))

    def test_a_page_that_does_not_redirect_is_not_a_project(self):
        self.assertFalse(redirects_to_project("chatgpt-for-beginners", opener=_FakeOpener()))


class MainTest(unittest.TestCase):
    def run_main(self, argv=(), sitemap=None, download_error=None):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scores.json").write_text(json.dumps({"learn/x": {"starisk": 4.0}}))
            (root / "sources.json").write_text(json.dumps(["learn/x"]))
            (root / "groupings.json").write_text(json.dumps({}))
            with (
                mock.patch.object(rekey, "project_slug_set", return_value=frozenset()),
                mock.patch.object(
                    rekey,
                    "project_slugs",
                    return_value=sitemap or [],
                    side_effect=download_error,
                ) as download,
                mock.patch.object(rekey, "SCORES_PATH", root / "scores.json"),
                mock.patch.object(rekey, "SOURCES_PATH", root / "sources.json"),
                mock.patch.object(rekey, "GROUPINGS_PATH", root / "groupings.json"),
            ):
                code = rekey.main(list(argv))
            return code, download

    def test_a_missing_sitemap_is_downloaded_once(self):
        code, download = self.run_main(sitemap=["x"])

        self.assertEqual(code, 0)
        download.assert_called_once()

    def test_an_unreadable_sitemap_is_reported(self):
        code, _ = self.run_main(download_error=RuntimeError("offline"))

        self.assertEqual(code, 1)

    def test_an_empty_sitemap_is_not_a_migration(self):
        code, _ = self.run_main(sitemap=[])

        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
