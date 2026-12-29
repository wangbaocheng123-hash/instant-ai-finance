"""Regression coverage for article metadata and static-file dispatch."""

import errno
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from instant_ai import server
from instant_ai.thumbnails import _ArticleMetadataParser


class ArticleMetadataTest(unittest.TestCase):
    def test_unmarked_meta_does_not_hide_images(self):
        parser = _ArticleMetadataParser()
        parser.feed('<meta><meta charset="utf-8"><meta property><meta name><meta itemprop>'
                    '<meta property="OG:IMAGE" content=" img.jpg ">'
                    '<meta name="twitter:image" content="second.jpg">'
                    '<meta itemprop="image" content="third.jpg">')
        parser.close()
        self.assertEqual(parser.images, ["img.jpg", "second.jpg", "third.jpg"])


class StaticDispatchTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "static"
        self.root.mkdir()
        (self.root / "index.html").write_bytes(b"home")
        (self.root / "logo.png").write_bytes(b"logo")
        self.enterContext(patch.object(server, "STATIC_ROOT", self.root))

    def request(self, path, method="GET"):
        h = server.InstantAIHandler.__new__(server.InstantAIHandler)
        h.command = method
        h.wfile = io.BytesIO()
        h.send_response, h.send_header, h.end_headers = Mock(), Mock(), Mock()
        h._serve_static(path)
        h.send_response.assert_called_once()
        return h.send_response.call_args.args[0], h.wfile.getvalue()

    def test_invalid_and_overlong_paths(self):
        for path in ("/%00", "/a%00.jpg", "/" + "s" * 256, "/" + "%E4%B8%AD" * 86,
                     "/" + "abc/" * 1025):
            with self.subTest(length=len(path)):
                self.assertEqual(self.request(path)[0], 404)

    def test_real_files_and_frontend_fallback(self):
        for path in ("", "/", "/frontend/detail"):
            self.assertEqual(self.request(path), (200, b"home"))
        self.assertEqual(self.request("/logo.png"), (200, b"logo"))
        self.assertEqual(self.request("/logo.png", "HEAD"), (200, b""))

    def test_outside_static_root(self):
        self.assertEqual(self.request("/%2e%2e/other.txt")[0], 404)

    def test_os_length_error(self):
        with patch.object(Path, "is_file", side_effect=OSError(errno.ENAMETOOLONG, "too long")):
            self.assertEqual(self.request("/logo.png")[0], 404)

    def test_other_io_errors_propagate(self):
        with patch.object(Path, "is_file", side_effect=OSError(errno.EIO, "read error")):
            with self.assertRaises(OSError) as ctx:
                self.request("/logo.png")
        self.assertEqual(ctx.exception.errno, errno.EIO)
