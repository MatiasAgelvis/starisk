import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from starisk.cache import store_page
from starisk.logos import localize_images, prune_base_logos, sniff_extension
from starisk.naming import provider_slug

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 32
AVIF = b"\x00\x00\x00\x1cftypavif" + b"0" * 32
TIFF = b"II*\x00" + b"0" * 32

PAGE = (
    '<img src="https://d3njjcbhbojbot.cloudfront.net/api/utilities/v1/imageproxy/'
    'https://coursera-university-assets.s3.amazonaws.com/aa/bb/logo.png'
    '?auto=format%2Ccompress&amp;dpr=1&amp;w=28&amp;h=28" alt=""/>'
)


class ProviderSlugTest(unittest.TestCase):
    def test_common_names(self):
        self.assertEqual(provider_slug("DeepLearning.AI"), "deeplearning-ai")
        self.assertEqual(provider_slug("Yale University"), "yale-university")
        self.assertEqual(provider_slug("  Google  "), "google")

    def test_accents_and_junk(self):
        self.assertEqual(provider_slug("École Polytechnique"), "ecole-polytechnique")
        self.assertEqual(provider_slug("University of Michigan & friends"), "university-of-michigan-friends")
        self.assertEqual(provider_slug(""), "provider")
        self.assertEqual(provider_slug("!!!"), "provider")

    def test_a_wild_name_cannot_become_a_900_char_filename(self):
        self.assertLessEqual(len(provider_slug("type-person-name-andrew-ng " * 40)), 64)


class SniffTest(unittest.TestCase):
    def test_known_formats(self):
        self.assertEqual(sniff_extension(PNG), ".png")
        self.assertEqual(sniff_extension(b"\xff\xd8\xff\xe0rest"), ".jpg")
        self.assertEqual(sniff_extension(WEBP), ".webp")
        self.assertEqual(sniff_extension(AVIF), ".avif")
        self.assertEqual(sniff_extension(b"GIF89a...."), ".gif")
        self.assertEqual(sniff_extension(b'  <svg xmlns="...">'), ".svg")

    def test_unknown(self):
        self.assertIsNone(sniff_extension(b"<html>nope</html>"))
        self.assertIsNone(sniff_extension(b""))


class PruneTest(unittest.TestCase):
    def make(self, out):
        for sub in ("tile", "full"):
            (out / sub).mkdir(exist_ok=True)
        return out

    def test_removes_the_lockup_once_both_sizes_exist(self):
        with TemporaryDirectory() as tmp:
            out = self.make(Path(tmp))
            (out / "yale-university.png").write_bytes(PNG)
            (out / "tile" / "yale-university.png").write_bytes(PNG)
            (out / "full" / "yale-university.png").write_bytes(PNG)
            scores = {
                "learn/a": {"provider": "Yale University", "image": "/logos/yale-university.png"},
                "learn/b": {"provider": "Yale University", "image": "/logos/yale-university.png"},
            }

            removed = prune_base_logos(scores, out_dir=out, log=lambda *_: None)

            # One file, two records: both are repointed, the file is deleted once.
            self.assertEqual(removed, 1)
            self.assertFalse((out / "yale-university.png").exists())
            for key in scores:
                self.assertEqual(scores[key]["image"], "/logos/tile/yale-university.png")

    def test_keeps_the_lockup_when_a_size_is_missing(self):
        # The lockup is then the only mark the page has.
        with TemporaryDirectory() as tmp:
            out = self.make(Path(tmp))
            (out / "duke-university.png").write_bytes(PNG)
            (out / "tile" / "duke-university.png").write_bytes(PNG)
            scores = {
                "learn/a": {"provider": "Duke University", "image": "/logos/duke-university.png"}
            }

            removed = prune_base_logos(scores, out_dir=out, log=lambda *_: None)

            self.assertEqual(removed, 0)
            self.assertTrue((out / "duke-university.png").exists())
            self.assertEqual(scores["learn/a"]["image"], "/logos/duke-university.png")

    def test_leaves_a_variant_path_alone(self):
        with TemporaryDirectory() as tmp:
            out = self.make(Path(tmp))
            (out / "tile" / "yale-university.png").write_bytes(PNG)
            (out / "full" / "yale-university.png").write_bytes(PNG)
            scores = {
                "learn/a": {"provider": "Yale University", "image": "/logos/tile/yale-university.png"}
            }

            removed = prune_base_logos(scores, out_dir=out, log=lambda *_: None)

            self.assertEqual(removed, 0)
            self.assertEqual(scores["learn/a"]["image"], "/logos/tile/yale-university.png")


class LocalizeTest(unittest.TestCase):
    def test_one_download_per_provider(self):
        calls = []

        def fake_fetch(url):
            calls.append(url)
            return PNG

        scores = {
            "learn/a": {"provider": "DeepLearning.AI", "image": "https://cdn/x.png"},
            "learn/b": {"provider": "DeepLearning.AI", "image": "https://cdn/x.png"},
            "learn/c": {"provider": "Yale University", "image": "https://cdn/y.png"},
        }
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            localize_images(scores, fetch=fake_fetch, out_dir=out, log=lambda *_: None)

            self.assertEqual(len(calls), 2)
            self.assertEqual(scores["learn/a"]["image"], "/logos/deeplearning-ai.png")
            self.assertEqual(scores["learn/b"]["image"], "/logos/deeplearning-ai.png")
            self.assertEqual(scores["learn/c"]["image"], "/logos/yale-university.png")
            self.assertTrue((out / "deeplearning-ai.png").exists())
            self.assertEqual(list(out.glob("*.tmp")), [])

    def test_second_run_makes_no_requests(self):
        def failing_fetch(url):
            raise AssertionError("should have reused the file")

        scores = {
            "learn/a": {"provider": "DeepLearning.AI", "image": "https://cdn/x.png"},
        }
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            localize_images(scores, fetch=lambda _: PNG, out_dir=out, log=lambda *_: None)
            localize_images(scores, fetch=failing_fetch, out_dir=out, log=lambda *_: None)

            self.assertEqual(scores["learn/a"]["image"], "/logos/deeplearning-ai.png")

    def test_failure_keeps_the_remote_url(self):
        def failing_fetch(url):
            raise RuntimeError("timeout")

        scores = {"learn/a": {"provider": "Yale University", "image": "https://cdn/y.png"}}
        with TemporaryDirectory() as tmp:
            localize_images(scores, fetch=failing_fetch, out_dir=Path(tmp), log=lambda *_: None)

            self.assertEqual(scores["learn/a"]["image"], "https://cdn/y.png")

    def test_downloads_are_spaced_and_failures_pause_too(self):
        slept = []

        def fetch(url):
            if "bad" in url:
                raise RuntimeError("timeout")
            return PNG

        scores = {
            "learn/a": {"provider": "Yale University", "image": "https://cdn/y.png"},
            "learn/b": {"provider": "Duke University", "image": "https://cdn/bad.png"},
        }
        with TemporaryDirectory() as tmp:
            localize_images(
                scores,
                fetch=fetch,
                out_dir=Path(tmp),
                log=lambda *_: None,
                delay=1.0,
                sleep=slept.append,
            )

        # One pause per request, including the one that failed.
        self.assertEqual(len(slept), 2)
        for pause in slept:
            self.assertGreaterEqual(pause, 1.0)
            self.assertLessEqual(pause, 1.5)

    def test_unrecognised_bytes_keep_the_remote_url(self):
        scores = {"learn/a": {"provider": "Yale University", "image": "https://cdn/y.png"}}
        with TemporaryDirectory() as tmp:
            localize_images(scores, fetch=lambda _: b"<html>nope</html>", out_dir=Path(tmp), log=lambda *_: None)

            self.assertEqual(scores["learn/a"]["image"], "https://cdn/y.png")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_a_broken_lockup_falls_back_to_the_cached_header_mark(self):
        scores = {
            "learn/a": {
                "provider": "Jordan University of Science and Technology",
                "image": "https://proxy/broken.pn",
            }
        }
        calls, logged = [], []

        def fetch(url):
            calls.append(url)
            if "broken" in url:
                raise RuntimeError("HTTP 400 for broken")
            return PNG

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache, out = root / "cache", root / "out"
            store_page("learn/a", PAGE, cache)
            localize_images(
                scores,
                fetch=fetch,
                out_dir=out,
                cache_dir=cache,
                log=logged.append,
            )

            self.assertEqual(
                scores["learn/a"]["image"],
                "/logos/jordan-university-of-science-and-technology.png",
            )
            self.assertTrue((out / "jordan-university-of-science-and-technology.png").exists())

        self.assertEqual(len(calls), 2)
        self.assertEqual(
            calls[1],
            "https://d3njjcbhbojbot.cloudfront.net/api/utilities/v1/imageproxy/"
            "https://coursera-university-assets.s3.amazonaws.com/aa/bb/logo.png",
        )
        self.assertEqual(logged, [])

    def test_a_tiff_course_photo_falls_back_to_the_cached_header_mark(self):
        scores = {
            "learn/a": {
                "provider": "The World Bank Group",
                "image": "https://cdn/CrossRiver.jpg",
            }
        }

        def fetch(url):
            if "CrossRiver" in url:
                return TIFF
            return PNG

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache, out = root / "cache", root / "out"
            store_page("learn/a.landing", PAGE, cache)
            localize_images(
                scores,
                fetch=fetch,
                out_dir=out,
                cache_dir=cache,
                log=lambda *_: None,
            )

            self.assertEqual(scores["learn/a"]["image"], "/logos/the-world-bank-group.png")

    def test_avif_lockups_are_kept(self):
        scores = {"learn/a": {"provider": "Genentech", "image": "https://cdn/genlogo.png"}}
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            localize_images(scores, fetch=lambda _: AVIF, out_dir=out, log=lambda *_: None)

            self.assertEqual(scores["learn/a"]["image"], "/logos/genentech.avif")
            self.assertTrue((out / "genentech.avif").exists())

    def test_a_serialized_provider_is_not_a_filename(self):
        # An old crawl stored the JSON-LD person blob as the provider; the logo
        # file must fall back to a hash instead of Errno 63.
        scores = {
            "learn/a": {
                "provider": "[{'@type': 'Person', 'name': 'Andrew Ng'}]",
                "image": "https://cdn/x.png",
            }
        }
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            localize_images(scores, fetch=lambda _: PNG, out_dir=out, log=lambda *_: None)

            found = list(out.iterdir())
            self.assertEqual(len(found), 1)
            self.assertLessEqual(len(found[0].name), 64)
            self.assertTrue(scores["learn/a"]["image"].startswith("/logos/"))

    def test_local_and_missing_images_are_left_alone(self):
        scores = {
            "learn/a": {"provider": "Already Local", "image": "/logos/already-local.png"},
            "learn/b": {"provider": "No Image", "image": None},
            "learn/c": {"provider": "No Provider", "image": "https://cdn/z.png"},
        }
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            localize_images(scores, fetch=lambda _: PNG, out_dir=out, log=lambda *_: None)

            self.assertEqual(scores["learn/a"]["image"], "/logos/already-local.png")
            self.assertIsNone(scores["learn/b"]["image"])
            # No provider name: the file is named from the URL, still localized.
            self.assertTrue(scores["learn/c"]["image"].startswith("/logos/"))
            self.assertEqual(len(list(out.iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
