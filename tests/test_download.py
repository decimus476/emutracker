# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Downloads: resuming, servers that get resuming wrong, dropped connections and checksums.
A small web server on this computer stands in for the download sites; nothing goes online.

Run from the project folder:  python3 -m unittest discover -s tests
"""
import _isolate  # noqa: F401  (first: throwaway settings folders)
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from emutracker import tracker as T  # noqa: E402

DATA = bytes(range(256)) * 400          # 100 KiB, every byte position recognisable


class Handler(BaseHTTPRequestHandler):
    """Serves DATA. The server's `modes` list says how to answer each request in turn:
    "ok"           as a good server does (honours Range)
    "ignore"       ignores Range: sends the whole file with 200
    "wrong-start"  says 206 but sends the file from the start (Content-Range: bytes 0-...)
    "no-range"     says 206 without a Content-Range line
    "cut"          stops half-way through (a dropped connection)
    a number       answers with that error (503, 404...)
    The server's `etag` (None = none) is sent as ETag; a Range with an If-Range that doesn't
    match it gets the whole file, as real servers do when the file has changed."""
    def log_message(self, *args):
        pass

    def do_GET(self):
        srv = self.server
        mode = srv.modes.pop(0) if srv.modes else "ok"
        rng = self.headers.get("Range")
        srv.ranges.append(rng)
        if isinstance(mode, int):
            self.send_response(mode)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if rng and self.headers.get("If-Range") is not None and self.headers["If-Range"] != srv.etag:
            rng = None                                  # changed since: the whole new file
        start = int(re.match(r"bytes=(\d+)-", rng).group(1)) if rng else 0
        if mode == "ignore" or not rng:
            start = 0
        if mode == "wrong-start":
            start = 0
        body = DATA[start:]
        if mode == "cut":
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(body)))
            if srv.etag:
                self.send_header("ETag", srv.etag)
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{len(DATA) - 1}/{len(DATA)}")
            self.end_headers()
            self.wfile.write(body[:len(body) // 2])
            self.close_connection = True
            return
        partial = rng and mode != "ignore"
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        if srv.etag:
            self.send_header("ETag", srv.etag)
        if partial and mode != "no-range":
            self.send_header("Content-Range", f"bytes {start}-{len(DATA) - 1}/{len(DATA)}")
        self.end_headers()
        self.wfile.write(body)


class Quiet:
    """Stands in for the progress bars."""
    def __init__(self):
        self.notes = []

    def start(self, *a, **k):
        pass

    def update(self, *a):
        pass

    def finish(self, *a, **k):
        pass

    def status(self, *a):
        pass

    def print_above(self, text):
        self.notes.append(text)


class Download(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/emu.bin"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.server.modes, self.server.ranges, self.server.etag = [], [], None
        for patch in (mock.patch.object(T.time, "sleep"),                  # no waiting between tries
                      mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"}),
                      mock.patch("builtins.print")):                       # no "GET ..." lines
            patch.start()
            self.addCleanup(patch.stop)
        self.progress = Quiet()

    def asset(self, digest=""):
        return T.Asset("emu.bin", self.url, "Linux", len(DATA), digest, sig="upload-1")

    def half_done(self, asset):
        """A .part left by an earlier run: the first 1000 bytes, for this very upload."""
        part, meta = T._part_paths(self.dir, asset)
        part.write_bytes(DATA[:1000])
        meta.write_text(json.dumps({"url": asset.url, "sig": asset.sig, "size": asset.size}))
        return part

    def download(self, asset):
        part, sha = T.download_part(asset, self.dir, self.progress)
        self.assertEqual(part.read_bytes(), DATA)
        self.assertEqual(sha, hashlib.sha256(DATA).hexdigest())

    def test_fresh(self):
        self.download(self.asset("sha256:" + hashlib.sha256(DATA).hexdigest()))
        self.assertEqual(self.server.ranges, [None])

    def test_resumes_where_it_stopped(self):
        asset = self.asset()
        self.half_done(asset)
        self.download(asset)
        self.assertEqual(self.server.ranges, ["bytes=1000-"])

    def test_server_ignores_resuming(self):
        asset = self.asset()
        self.half_done(asset)
        self.server.modes = ["ignore"]
        self.download(asset)

    def test_server_resumes_at_the_wrong_place(self):
        asset = self.asset()
        self.half_done(asset)
        self.server.modes = ["wrong-start"]
        self.download(asset)
        self.assertEqual(self.server.ranges, ["bytes=1000-", None])        # started again
        self.assertTrue(any("didn't resume" in n for n in self.progress.notes))

    def test_server_resumes_without_saying_where(self):
        asset = self.asset()
        self.half_done(asset)
        self.server.modes = ["no-range"]
        self.download(asset)
        self.assertEqual(self.server.ranges, ["bytes=1000-", None])

    def test_dropped_connection_resumes(self):
        self.server.modes = ["cut"]
        self.download(self.asset())
        self.assertEqual(self.server.ranges[0], None)
        self.assertRegex(self.server.ranges[1], r"bytes=\d+-")
        self.assertNotEqual(self.server.ranges[1], "bytes=0-")

    def test_keeps_dropping_keeps_the_part(self):
        self.server.modes = ["cut"] * T.DOWNLOAD_ATTEMPTS
        with self.assertRaises(T.DownloadInterrupted):
            T.download_part(self.asset(), self.dir, self.progress)
        part, meta = T._part_paths(self.dir, self.asset())
        self.assertTrue(part.exists() and meta.exists())              # for the next run

    def test_a_busy_server_keeps_the_part(self):
        for code in (503, 429):
            with self.subTest(code=code):
                asset = self.asset()
                part = self.half_done(asset)
                self.server.modes = [code] * 10
                with self.assertRaises(T.DownloadInterrupted):
                    T.download_part(asset, self.dir, self.progress)
                self.assertEqual(part.read_bytes(), DATA[:1000])
                self.server.modes, self.server.ranges = [], []
                self.download(asset)                                   # the next run carries on
                self.assertEqual(self.server.ranges, ["bytes=1000-"])

    def test_a_file_that_is_gone_leaves_no_part(self):
        asset = self.asset()
        part = self.half_done(asset)
        self.server.modes = [404] * 10
        with self.assertRaises(T.urllib.error.HTTPError):
            T.download_part(asset, self.dir, self.progress)
        self.assertFalse(part.exists())

    def test_wrong_checksum(self):
        asset = self.asset("sha256:" + "0" * 64)
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            T.download_part(asset, self.dir, self.progress)
        self.assertFalse(T._part_paths(self.dir, asset)[0].exists())

    def test_a_different_upload_starts_again(self):
        asset = self.asset()
        self.half_done(asset)
        asset.sig = "upload-2"                    # the project replaced the file since
        self.download(asset)
        self.assertEqual(self.server.ranges, [None])


    # Sources that give no signature for their files (page scrapers, plain links): a paused or
    # dropped download must still carry on where it stopped, when the server can confirm the
    # file hasn't changed since (its ETag, sent back as If-Range).
    def interrupted_unsigned(self):
        asset = T.Asset("emu.bin", self.url, "Linux", len(DATA))         # no sig
        self.server.modes = ["cut"] * T.DOWNLOAD_ATTEMPTS
        with self.assertRaises(T.DownloadInterrupted):
            T.download_part(asset, self.dir, self.progress)
        self.server.ranges = []
        return asset

    def test_unsigned_download_resumes(self):
        self.server.etag = '"v1"'
        asset = self.interrupted_unsigned()
        self.download(asset)
        self.assertEqual(len(self.server.ranges), 1)
        self.assertRegex(self.server.ranges[0] or "", r"bytes=[1-9]\d*-")

    def test_unsigned_download_changed_since_starts_again(self):
        self.server.etag = '"v1"'
        asset = self.interrupted_unsigned()
        self.server.etag = '"v2"'                 # replaced on the server since
        self.download(asset)

    def test_unsigned_download_without_etag_starts_again(self):
        asset = self.interrupted_unsigned()       # nothing to prove it's the same file
        self.download(asset)
        self.assertEqual(self.server.ranges, [None])


if __name__ == "__main__":
    unittest.main()
