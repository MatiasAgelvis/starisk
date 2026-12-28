import io
import unittest
from contextlib import redirect_stdout

from starisk.completeness import _count, report


class CountTest(unittest.TestCase):
    def test_only_slugs_the_sitemap_lists_count_as_coverage(self):
        records = {
            "learn/read": {"starisk": 4.2},
            "learn/unscored": {"starisk": None},
            "learn/gone": {"starisk": 3.9},
            "projects/not-a-course": {"starisk": 4.0},
        }

        have, scored, extra = _count(records, "learn", {"read", "unscored"})

        self.assertEqual((have, scored, extra), (2, 1, 1))

    def test_a_family_with_no_extra_records_has_no_remainder(self):
        have, scored, extra = _count({"learn/a": {"starisk": 4.0}}, "learn", {"a", "b"})

        self.assertEqual((have, scored, extra), (1, 1, 0))


class ReportTest(unittest.TestCase):
    def test_off_sitemap_records_are_shown_apart_from_the_share(self):
        data = {
            "families": [
                {"label": "Courses", "have": 2, "total": 3, "scored": 2, "extra": 5}
            ]
        }
        out = io.StringIO()

        with redirect_stdout(out):
            report(data)

        line = out.getvalue()
        self.assertIn("66.7%", line)
        self.assertIn("2 scored", line)
        self.assertIn("5 not in the sitemap", line)


if __name__ == "__main__":
    unittest.main()
