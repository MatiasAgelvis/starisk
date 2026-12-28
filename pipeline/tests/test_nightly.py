import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starisk import nightly

DATA = ["pipeline/data/scores.json"]


def record(score=4.2, reviews=20, **extra):
    return {"starisk": score, "reviews": reviews, **extra}


def corpus(**scores):
    return {f"learn/{name}": value for name, value in scores.items()}


class AllowedTest(unittest.TestCase):
    def test_data_files_are_allowed(self):
        self.assertTrue(nightly.allowed("pipeline/data/scores.json"))
        self.assertTrue(nightly.allowed("pipeline/data/retired.json"))
        self.assertTrue(nightly.allowed("web/src/data/logo-sizes.json"))
        self.assertTrue(nightly.allowed("web/public/logos/tile/acme.png"))

    def test_code_is_not(self):
        self.assertFalse(nightly.allowed("pipeline/starisk/crawl.py"))
        self.assertFalse(nightly.allowed("web/src/pages/index.astro"))
        self.assertFalse(nightly.allowed("TODO.md"))


class DiffSummaryTest(unittest.TestCase):
    def test_counts_records_both_ways(self):
        before = corpus(a=record(), b=record(), gone=record())
        after = corpus(a=record(score=4.5), b=record(), fresh=record())

        summary = nightly.diff_summary(before, after)

        self.assertEqual(summary["added"], ["learn/fresh"])
        self.assertEqual(summary["removed"], ["learn/gone"])
        self.assertEqual(summary["updated"], ["learn/a"])
        self.assertEqual(summary["scored"], 3)
        self.assertEqual(summary["scored_before"], 3)

    def test_untouched_records_are_not_updated(self):
        before = corpus(a=record())
        summary = nightly.diff_summary(before, corpus(a=record()))

        self.assertEqual(summary["updated"], [])

    def test_a_rekey_is_neither_added_nor_removed(self):
        before = {"learn/chatgpt": record(), "learn/a": record()}
        after = {"projects/chatgpt": record(), "learn/a": record()}

        summary = nightly.diff_summary(before, after)

        self.assertEqual(summary["added"], [])
        self.assertEqual(summary["removed"], [])
        self.assertEqual(summary["rekeyed"], [("learn/chatgpt", "projects/chatgpt")])


class DecideTest(unittest.TestCase):
    def setUp(self):
        self.before = corpus(a=record(), b=record())
        self.before_stats = nightly.crawl.summarize(self.before)

    def decide(self, after, changed=None, adapter_ok=True, rehearsal=False):
        summary = nightly.diff_summary(self.before, after)
        return nightly.decide(
            DATA if changed is None else changed,
            summary,
            self.before_stats,
            adapter_ok=adapter_ok,
            rehearsal=rehearsal,
        )

    def test_a_clean_run_commits(self):
        decision = self.decide(corpus(a=record(), b=record(score=4.4)))

        self.assertEqual(decision.code, nightly.OK)
        self.assertTrue(decision.commit)

    def test_a_broken_adapter_does_not_commit(self):
        decision = self.decide(corpus(a=record()), adapter_ok=False)

        self.assertEqual(decision.code, nightly.SMOKE)
        self.assertFalse(decision.commit)

    def test_code_changes_are_refused(self):
        decision = self.decide(corpus(a=record()), changed=DATA + ["web/src/pages/index.astro"])

        self.assertEqual(decision.code, nightly.GATE)
        self.assertFalse(decision.commit)

    def test_nothing_changed_is_not_a_commit(self):
        decision = self.decide(corpus(a=record(), b=record()), changed=[])

        self.assertEqual(decision.code, nightly.NOTHING)
        self.assertFalse(decision.commit)

    def test_disappearing_records_are_refused(self):
        decision = self.decide(corpus(a=record()))

        self.assertEqual(decision.code, nightly.GATE)
        self.assertIn("disappeared", decision.reason)

    def test_a_rekey_does_not_lose_the_night(self):
        # The repair moves a key; that is not a record disappearing. Treating it as
        # one would refuse the very run that fixes the corpus.
        before = {"learn/chatgpt": record(), "learn/a": record()}
        after = {"projects/chatgpt": record(), "learn/a": record()}

        decision = nightly.decide(
            DATA,
            nightly.diff_summary(before, after),
            nightly.crawl.summarize(before),
        )

        self.assertEqual(decision.code, nightly.OK)

    def test_a_score_drop_is_refused(self):
        before = {f"learn/{index}": record() for index in range(10)}
        after = {
            **{f"learn/{index}": {"no_reviews": True} for index in range(7)},
            **{f"learn/{index}": record() for index in range(7, 10)},
        }

        decision = nightly.decide(
            DATA,
            nightly.diff_summary(before, after),
            nightly.crawl.summarize(before),
        )

        self.assertEqual(decision.code, nightly.GATE)
        self.assertIn("dropped", decision.reason)

    def test_error_growth_is_refused(self):
        after = corpus(
            a=record(),
            b=record(error="fetch: timeout"),
            c=record(error="fetch: x"),
            d=record(error="fetch: y"),
        )

        decision = self.decide(after)

        self.assertEqual(decision.code, nightly.GATE)
        self.assertIn("errors", decision.reason)

    def test_a_few_errors_in_a_large_batch_are_partial_not_refused(self):
        after = {
            "learn/a": record(),
            "learn/b": record(),
            **{f"learn/e{index}": {"error": "fetch: timeout"} for index in range(3)},
            **{f"learn/n{index}": record() for index in range(56)},
        }

        decision = self.decide(after)

        self.assertEqual(decision.code, nightly.PARTIAL)
        self.assertTrue(decision.commit)
        self.assertIn("3 record(s) with errors", decision.reason)
        self.assertFalse(decision.alert)

    def test_a_rate_limited_run_is_partial_not_refused(self):
        after = corpus(a=record(), b=record(landing_error="rate limited: 429"))

        decision = self.decide(after)

        self.assertEqual(decision.code, nightly.PARTIAL)
        self.assertTrue(decision.commit)

    def test_a_rehearsal_does_not_claim_a_commit(self):
        decision = self.decide(corpus(a=record(), b=record(score=4.4)), rehearsal=True)

        self.assertEqual(decision.code, nightly.OK)
        self.assertNotIn("committed", decision.reason)
        self.assertIn("nothing published", decision.reason)

    def test_a_rehearsal_still_reports_its_errors(self):
        decision = self.decide(
            corpus(a=record(), b=record(score=4.4), c=record(error="fetch: timeout")),
            rehearsal=True,
        )

        self.assertEqual(decision.code, nightly.PARTIAL)
        self.assertIn("1 record(s) with errors", decision.reason)
        self.assertNotIn("committed", decision.reason)

    def test_fixing_errors_is_a_clean_run(self):
        # The delta is against the previous count, so recovering a record that
        # errored last night makes it negative. That is an improvement, not a
        # partial night with "-1 record(s) with errors".
        before = {
            "learn/a": {"error": "fetch: timeout"},
            "learn/b": record(),
        }
        after = {"learn/a": record(score=4.4), "learn/b": record()}

        decision = nightly.decide(
            DATA,
            nightly.diff_summary(before, after),
            nightly.crawl.summarize(before),
        )

        self.assertEqual(decision.code, nightly.OK)
        self.assertNotIn("record(s) with errors", decision.reason)
        self.assertFalse(decision.alert)

    def test_persisted_errors_raise_an_alert(self):
        # The delta is zero, so the gate says OK; three broken records surviving
        # from earlier runs is exactly the markup change the delta cannot see.
        before = {
            f"learn/e{index}": {"error": "no reviews parsed (markup changed?)"}
            for index in range(3)
        }
        after = dict(before)

        decision = nightly.decide(
            DATA,
            nightly.diff_summary(before, after),
            nightly.crawl.summarize(before),
        )

        self.assertEqual(decision.code, nightly.OK)
        self.assertTrue(decision.alert)

    def test_persisted_errors_alert_even_when_nothing_changed(self):
        # A re-read that errors exactly as before produces no file change; the
        # nightly would otherwise go silent with the breakage still in place.
        before = {f"learn/e{index}": {"error": "fetch: timeout"} for index in range(3)}
        after = dict(before)

        decision = nightly.decide(
            [], nightly.diff_summary(before, after), nightly.crawl.summarize(before)
        )

        self.assertEqual(decision.code, nightly.PARTIAL)
        self.assertTrue(decision.alert)
        self.assertIn("persist", decision.reason)

    def test_a_couple_of_persisted_errors_do_not_alert(self):
        before = {f"learn/e{index}": {"error": "fetch: timeout"} for index in range(2)}
        after = dict(before)

        decision = nightly.decide(
            DATA,
            nightly.diff_summary(before, after),
            nightly.crawl.summarize(before),
        )

        self.assertEqual(decision.code, nightly.OK)
        self.assertFalse(decision.alert)

    def test_rate_limited_errors_do_not_count_as_persisted(self):
        before = {
            f"learn/e{index}": {"error": "rate limited: 429"} for index in range(3)
        }
        after = dict(before)

        decision = nightly.decide(
            DATA,
            nightly.diff_summary(before, after),
            nightly.crawl.summarize(before),
        )

        self.assertEqual(decision.code, nightly.PARTIAL)
        self.assertFalse(decision.alert)


class NotifyTest(unittest.TestCase):
    def test_a_connection_reset_is_retried(self):
        attempts = []

        def flaky(request, timeout=15):
            attempts.append(request)
            if len(attempts) < 3:
                raise OSError("connection reset")
            return mock.MagicMock()

        with (
            mock.patch("starisk.nightly.urllib.request.urlopen", side_effect=flaky),
            mock.patch("starisk.nightly.time.sleep"),
        ):
            nightly.notify({"NTFY_URL": "https://ntfy.example/topic"}, "title", "message")

        self.assertEqual(len(attempts), 3)


class MessageTest(unittest.TestCase):
    def summary(self, added=0, updated=0):
        return {
            "added": [f"learn/new{i}" for i in range(added)],
            "updated": [f"learn/old{i}" for i in range(updated)],
            "scored": 800,
            "scored_before": 790,
            "errors": 0,
            "rate_limited": False,
        }

    def test_add_and_rescore(self):
        self.assertEqual(
            nightly.commit_message(self.summary(added=26, updated=7)),
            "data(crawl): add 26 courses, rescore 7",
        )

    def test_one_course_is_singular(self):
        self.assertEqual(
            nightly.commit_message(self.summary(added=1)), "data(crawl): add 1 course"
        )

    def test_rescore_only(self):
        self.assertEqual(
            nightly.commit_message(self.summary(updated=3)),
            "data(crawl): rescore 3 courses",
        )

    def test_a_mixed_batch_names_both_families(self):
        summary = self.summary(added=2)
        summary["added"] += ["projects/guided", "projects/another"]

        self.assertEqual(
            nightly.commit_message(summary),
            "data(crawl): add 2 courses and 2 projects",
        )

    def test_fallback_when_only_metadata_moved(self):
        self.assertEqual(
            nightly.commit_message(self.summary()), "data(crawl): refresh course data"
        )

    def test_a_rekey_only_run_says_so(self):
        summary = self.summary()
        summary["rekeyed"] = [("learn/x", "projects/x")]

        self.assertEqual(
            nightly.commit_message(summary), "fix(data): rekey 1 project key"
        )

    def test_a_rekey_is_named_in_the_pr_body(self):
        summary = self.summary()
        summary["rekeyed"] = [("learn/x", "projects/x"), ("learn/y", "projects/y")]

        body = nightly.pr_body(summary, nightly.Decision(nightly.OK, "committed"), "2026-11-30")

        self.assertIn("2 key(s) moved to their canonical family", body)

    def test_the_body_reports_the_delta(self):
        body = nightly.commit_body(self.summary(added=10, updated=2), nightly.Decision(nightly.OK, "committed"))

        self.assertIn("800 scored (+10), 2 rescored", body)

    def test_a_partial_run_says_so(self):
        body = nightly.commit_body(
            self.summary(added=1), nightly.Decision(nightly.PARTIAL, "Coursera rate-limited the crawl")
        )

        self.assertIn("Partial run", body)

    def test_the_pr_body_names_the_day_and_the_state(self):
        body = nightly.pr_body(self.summary(added=4), nightly.Decision(nightly.OK, "committed"), "2026-11-13")

        self.assertIn("2026-11-13", body)
        self.assertIn("committed", body)


class CoverageTest(unittest.TestCase):
    def test_a_family_per_line_with_its_share(self):
        lines = nightly.coverage_lines(
            {
                "families": [
                    {"label": "Courses", "have": 2489, "total": 22767, "scored": 1757},
                    {"label": "MasterTrack", "have": 0, "total": 30},
                ]
            }
        )

        self.assertEqual(lines[0], "")
        self.assertEqual(lines[1], "Corpus coverage:")
        self.assertEqual(lines[2], "- Courses 2,489 / 22,767 · 10.9% · 1,757 scored")
        # No scored figure at all: the family has no reviews to read.
        self.assertEqual(lines[3], "- MasterTrack 0 / 30 · 0.0%")

    def test_off_sitemap_records_are_not_counted_in_the_share(self):
        lines = nightly.coverage_lines(
            {"families": [{"label": "Courses", "have": 9, "total": 10, "extra": 4}]}
        )

        self.assertEqual(lines[2], "- Courses 9 / 10 · 90.0% · 4 not in the sitemap")

    def test_nothing_to_report_is_not_a_block(self):
        self.assertEqual(nightly.coverage_lines(None), [])


class EnvFileTest(unittest.TestCase):
    def test_values_land_in_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env.prod"
            path.write_text(
                "TURSO_DATABASE_URL=libsql://db.turso.io\nexport GITHUB_TOKEN=abc\n",
                encoding="utf-8",
            )
            environ = {"PATH": "/bin"}

            env, error = nightly.apply_env_file(str(path), environ)

        self.assertIsNone(error)
        self.assertEqual(env["TURSO_DATABASE_URL"], "libsql://db.turso.io")
        self.assertEqual(env["GITHUB_TOKEN"], "abc")
        self.assertEqual(env["PATH"], "/bin")
        # demand reads os.environ, so the merge has to be visible there too.
        self.assertEqual(environ["GITHUB_TOKEN"], "abc")

    def test_a_missing_file_is_reported(self):
        env, error = nightly.apply_env_file("/does/not/exist/.env", {})

        self.assertIn("not found", error)
        self.assertEqual(env, {})


class CooldownTest(unittest.TestCase):
    def test_there_is_no_cooldown_without_a_rate_limited_run(self):
        for record in (
            None,
            {},
            {"status": "ok"},
            {"status": "partial"},
            {"status": "partial", "rateLimited": False},
        ):
            self.assertIsNone(nightly.cooldown_reason(record))

    def test_a_rate_limited_run_buys_one_night(self):
        reason = nightly.cooldown_reason({"status": "partial", "rateLimited": True})

        self.assertIn("rate-limited", reason)

    def test_the_skipped_run_does_not_extend_the_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "last-run.json"
            with mock.patch.object(nightly, "LAST_RUN", path):
                nightly.finish({}, "2026-01-01T00:00:00Z", nightly.COOLDOWN, "skipped")
            record = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(record["status"], "cooldown")
        self.assertFalse(record["rateLimited"])
        self.assertIsNone(nightly.cooldown_reason(record))

    def test_a_rate_limited_run_records_the_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "last-run.json"
            with mock.patch.object(nightly, "LAST_RUN", path):
                nightly.finish(
                    {},
                    "2026-01-01T00:00:00Z",
                    nightly.PARTIAL,
                    "Coursera rate-limited the crawl",
                    rate_limited=True,
                )
            record = json.loads(path.read_text(encoding="utf-8"))

        self.assertTrue(record["rateLimited"])
        self.assertEqual(record["status"], "partial")

    def test_a_rehearsal_leaves_the_record_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "last-run.json"
            with mock.patch.object(nightly, "LAST_RUN", path):
                code = nightly.finish(
                    {},
                    "2026-01-01T00:00:00Z",
                    nightly.OK,
                    "rehearsal: nothing published",
                    persist=False,
                )

        self.assertEqual(code, nightly.OK)
        self.assertFalse(path.exists())


class FinishTest(unittest.TestCase):
    def test_persisted_errors_raise_a_high_priority_notification(self):
        with mock.patch.object(nightly, "notify") as notify:
            nightly.finish(
                {},
                "2026-01-01T00:00:00Z",
                nightly.OK,
                "committed",
                alert=True,
                persist=False,
            )

        _, title, _, priority = notify.call_args.args
        self.assertEqual(title, "Starisk nightly: errors persist")
        self.assertEqual(priority, "high")

    def test_a_clean_run_notifies_at_default_priority(self):
        with mock.patch.object(nightly, "notify") as notify:
            nightly.finish(
                {}, "2026-01-01T00:00:00Z", nightly.OK, "committed", persist=False
            )

        _, title, _, priority = notify.call_args.args
        self.assertEqual(title, "Starisk nightly")
        self.assertEqual(priority, "default")


if __name__ == "__main__":
    unittest.main()
