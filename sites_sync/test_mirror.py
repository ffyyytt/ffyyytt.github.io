"""Small offline regression suite for the mirroring and publication gates."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lxml import html
from mirror import BASE, HOME, REQUIRED, Mirror, check_release, image_ext, parse, route


class Tests(unittest.TestCase):
    def setUp(self):
        self.before = {
            "source": BASE,
            "sha256": "before",
            "pages": {
                k: {"chars": 200, "images": 2, "pdfs": 1, "sections": 3}
                for k in sorted(REQUIRED | {"detail"})
            },
        }
        self.after = copy.deepcopy(self.before)
        self.after["sha256"] = "after"

    def test_routes(self):
        self.assertEqual(route(BASE + "/"), HOME)
        self.assertEqual(route(BASE + "/a/b?usp=sharing#id"), "a/b")
        self.assertIsNone(route(BASE + "-other/a"))
        self.assertIsNone(route("https://example.org/view/duonganhkiet/a"))
        for path in ("/%2e%2e/test", "//a", "/a%5Cb", "/a/b:bad"):
            with self.assertRaises(ValueError):
                route(BASE + path)

    def test_login_or_incomplete_page(self):
        with self.assertRaises(ValueError):
            parse(b"<html><title>Login</title></html>", HOME)

    def test_error_page_instead_of_image(self):
        with self.assertRaises(ValueError):
            image_ext(b"<html>Access denied</html>")

    def test_unchanged(self):
        self.assertFalse(check_release(self.before, self.before))
        self.assertTrue(check_release(self.after, self.before))

    def test_small_initial_build(self):
        with self.assertRaises(ValueError):
            check_release(self.after)

    def test_unexpected_losses(self):
        for metric in ("images", "pdfs", "sections", "chars"):
            changed = copy.deepcopy(self.after)
            changed["pages"][HOME][metric] = 0
            with self.assertRaises(ValueError):
                check_release(changed, self.before)
            self.assertTrue(check_release(changed, self.before, approve=True))

    def test_missing_page(self):
        del self.after["pages"]["detail"]
        with self.assertRaises(ValueError):
            check_release(self.after, self.before)
        self.assertTrue(check_release(self.after, self.before, approve=True))
        del self.after["pages"][HOME]
        with self.assertRaises(ValueError):
            check_release(self.after, self.before, approve=True)

    def test_image_refresh(self):
        with tempfile.TemporaryDirectory() as folder:
            mirror = Mirror(Path(folder))

            def source(link, block="pic"):
                return html.document_fromstring(
                    f'<section id="{block}"><img src="{link}"></section>'
                )

            mirror.docs = {HOME: source("old")}

            def download(link, ref):
                if link == "old":
                    raise RuntimeError("expired")
                mirror.assets[link] = "assets/file.png"

            with (
                patch.object(mirror, "asset", side_effect=download),
                patch.object(mirror, "load", return_value=source("new")),
            ):
                mirror.images()
                self.assertEqual(mirror.docs[HOME].xpath("//img/@src"), ["new"])
            mirror.docs = {HOME: source("old")}
            with (
                patch.object(mirror, "asset", side_effect=download),
                patch.object(mirror, "load", return_value=source("new", "other")),
                self.assertRaises(ValueError),
            ):
                mirror.images()

    def test_drive_and_custom_embed(self):
        with tempfile.TemporaryDirectory() as folder:
            mirror = Mirror(Path(folder))
            doc = html.fromstring(
                '<section><div><iframe data-src="https://drive.google.com/file/d/test/preview"></iframe></div><iframe src="https://example.org/"></iframe></section>'
            )
            mirror.embeds(doc, HOME)
            self.assertEqual(
                doc.xpath("//iframe/@src"), ["https://drive.google.com/file/d/test/preview"]
            )
            self.assertIn("https://drive.google.com/file/d/test/view", doc.xpath("//a/@href"))
            self.assertIn(BASE + "/cv", doc.xpath("//a/@href"))


if __name__ == "__main__":
    unittest.main()
