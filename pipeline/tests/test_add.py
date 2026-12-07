import io
import unittest
from contextlib import redirect_stderr

from starisk.add import (
    classify,
    merge,
    next_courses,
    next_projects,
    parse_args,
    sources_from_text,
)


class ParseArgsTest(unittest.TestCase):
    def test_positional_and_flags(self):
        options = parse_args(["learn/a", "--from", "links.txt", "--check", "--dry-run"])

        self.assertEqual(options.sources, ["learn/a"])
        self.assertEqual(options.source_file, "links.txt")
        self.assertTrue(options.check)
        self.assertTrue(options.dry_run)

    def test_from_stdin(self):
        self.assertEqual(parse_args(["--from", "-"]).source_file, "-")

    def test_unknown_flags_are_rejected(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args(["--nope"])

    def test_projects_discovery_flag(self):
        options = parse_args(["--projects", "20"])

        self.assertEqual(options.projects, 20)
        self.assertEqual(options.sources, [])

    def test_courses_discovery_flag(self):
        options = parse_args(["--courses", "80", "--refresh"])

        self.assertEqual(options.courses, 80)
        self.assertTrue(options.refresh)
        self.assertEqual(options.sources, [])


class ClassifyTest(unittest.TestCase):
    def test_accepts_the_shapes_a_person_actually_pastes(self):
        for raw in (
            "learn/machine-learning",
            "/learn/machine-learning/",
            "https://www.coursera.org/learn/machine-learning",
            "https://www.coursera.org/learn/machine-learning/reviews",
            "machine-learning",
        ):
            self.assertEqual(classify(raw), "learn/machine-learning", raw)

    def test_accepts_specializations_but_not_random_paths(self):
        self.assertEqual(
            classify("https://www.coursera.org/specializations/deep-learning"),
            "specializations/deep-learning",
        )
        self.assertIsNone(classify("https://www.coursera.org/instructor/andrewng"))
        self.assertIsNone(classify("https://www.coursera.org/account/accomplishments/x"))

    def test_rejects_garbage(self):
        self.assertIsNone(classify(""))
        self.assertIsNone(classify("   "))
        self.assertIsNone(classify("not a slug at all"))

    def test_a_bare_project_slug_gets_the_project_family(self):
        projects = frozenset({"chatgpt-for-beginners"})

        self.assertEqual(
            classify("chatgpt-for-beginners", projects), "projects/chatgpt-for-beginners"
        )
        self.assertEqual(
            classify("learn/chatgpt-for-beginners", projects),
            "projects/chatgpt-for-beginners",
        )


class SourcesFromTextTest(unittest.TestCase):
    def test_one_per_line_ignores_blanks_and_comments(self):
        text = "\n# my picks\nhttps://www.coursera.org/learn/a\n\n  learn/b  \n"
        self.assertEqual(
            sources_from_text(text),
            ["https://www.coursera.org/learn/a", "learn/b"],
        )


class MergeTest(unittest.TestCase):
    def test_dedupes_against_the_list_and_itself(self):
        added, duplicates, invalid, merged = merge(
            [
                "learn/new-one",
                "https://www.coursera.org/learn/old-one",
                "new-one",
                "https://www.coursera.org/instructor/x",
            ],
            ["learn/old-one"],
        )

        self.assertEqual(added, ["learn/new-one"])
        # The repeated slug is a duplicate of the one added earlier in this batch.
        self.assertEqual(duplicates, ["learn/old-one", "learn/new-one"])
        self.assertEqual(len(invalid), 1)
        self.assertEqual(merged, ["learn/old-one", "learn/new-one"])

    def test_does_not_mutate_the_existing_list(self):
        existing = ["learn/a"]
        merge(["learn/b"], existing)
        self.assertEqual(existing, ["learn/a"])


class NextProjectsTest(unittest.TestCase):
    def test_skips_what_the_list_already_has(self):
        picked = next_projects(["a", "b", "c"], ["projects/a"], 5)

        self.assertNotIn("projects/a", picked)
        self.assertEqual(sorted(picked), ["projects/b", "projects/c"])

    def test_takes_the_requested_number_in_a_stable_spread_order(self):
        slugs = [f"p{index}" for index in range(50)]

        picked = next_projects(slugs, [], 3)

        self.assertEqual(len(picked), 3)
        # Same answer on every run: the order is a hash, not a shuffle.
        self.assertEqual(picked, next_projects(slugs, [], 3))
        # Not the alphabetical head, which is where a nightly walk would stall.
        self.assertNotEqual(picked, ["projects/p0", "projects/p1", "projects/p2"])


class NextCoursesTest(unittest.TestCase):
    def test_skips_listed_retired_and_project_slugs(self):
        picked = next_courses(
            ["a", "b", "c", "p"],
            ["learn/a"],
            limit=5,
            projects=frozenset({"p"}),
            retired=frozenset({"learn/b"}),
        )

        self.assertEqual(picked, ["learn/c"])

    def test_takes_the_requested_number_in_a_stable_spread_order(self):
        slugs = [f"c{index}" for index in range(50)]

        picked = next_courses(slugs, [], 3)

        self.assertEqual(len(picked), 3)
        # Same answer on every run, and not the alphabetical head the sitemap starts at.
        self.assertEqual(picked, next_courses(slugs, [], 3))
        self.assertNotEqual(picked, ["learn/c0", "learn/c1", "learn/c2"])


if __name__ == "__main__":
    unittest.main()
