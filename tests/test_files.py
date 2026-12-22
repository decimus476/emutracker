# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Files the script keeps: safe writes, manifests, source_status.json, the folder layout and
the one-copy-at-a-time lock. Everything happens in temporary folders.

Run from the project folder:  python3 -m unittest discover -s tests
"""
import _isolate  # noqa: F401  (first: throwaway settings folders)
import email.message
import hashlib
import io
import json
import os
import subprocess
import urllib.error
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from emutracker import tracker as T  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent


class TempFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class WriteSafely(TempFolder):
    def test_writes_and_replaces(self):
        p = self.dir / "a.json"
        T.write_safely(p, "one")
        T.write_safely(p, "two")
        self.assertEqual(p.read_text(encoding="utf-8"), "two")
        self.assertEqual(sorted(x.name for x in self.dir.iterdir()), ["a.json"])   # no temp file left

    def test_a_failed_write_keeps_the_old_file(self):
        p = self.dir / "a.json"
        T.write_safely(p, "good")
        with self.assertRaises(TypeError):
            T.write_safely(p, 12345)              # fails part-way: after the temp file is opened
        self.assertEqual(p.read_text(encoding="utf-8"), "good")
        self.assertEqual(sorted(x.name for x in self.dir.iterdir()), ["a.json"])

    @unittest.skipIf(os.name == "nt", "no file modes on Windows")
    def test_private_from_the_start(self):
        # the token must never sit in a file others can read, not even the temporary one
        modes, real_fsync = [], os.fsync
        common = sys.modules["emutracker.common"]

        def fsync(fd):
            modes.append(os.fstat(fd).st_mode & 0o777)
            real_fsync(fd)
        old = os.umask(0o022)
        try:
            with mock.patch.object(common.os, "fsync", fsync):
                T.write_safely(self.dir / "token.txt", "secret", private=True)
        finally:
            os.umask(old)
        self.assertEqual(modes, [0o600])
        self.assertEqual(os.stat(self.dir / "token.txt").st_mode & 0o777, 0o600)

    def test_makes_the_folder(self):
        T.write_safely(self.dir / "new" / "a.txt", "x")
        self.assertTrue((self.dir / "new" / "a.txt").is_file())


class Manifest(TempFolder):
    def test_round_trip_and_checksums(self):
        emu = self.dir / "Emu"
        (emu / "Windows").mkdir(parents=True)
        (emu / "Windows" / "emu.zip").write_bytes(b"data")
        manifest = {"stable": {"key": "k1", "files": {"Windows/emu.zip": {"key": "k1", "sha256": "ab" * 32}}}}
        T.save_manifest(emu, manifest)
        self.assertEqual(T.load_manifest(emu), manifest)
        self.assertIn("Windows/emu.zip", (emu / T.ARCHIVE_SUMS).read_text())

    def test_damaged_or_missing_is_empty(self):
        emu = self.dir / "Emu"
        self.assertEqual(T.load_manifest(emu), {})
        emu.mkdir()
        (emu / "manifest.json").write_text('{"stable": {"files"')      # cut off half-way
        self.assertEqual(T.load_manifest(emu), {})


class SourceStatus(TempFolder):
    def test_parallel_checks_all_recorded(self):
        # sources are checked a few at a time; no result may overwrite another's
        threads = [threading.Thread(target=T.record_status,
                                    args=(self.dir, {"name": f"Emu{i}"}, False, "failed", "boom"))
                   for i in range(40)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        data = T.load_status(self.dir)
        self.assertEqual(len(data), 40)
        self.assertTrue(all(st["fails"] == 1 for st in data.values()))

    def test_success_resets(self):
        cfg = {"name": "Emu"}
        T.record_status(self.dir, cfg, False, "failed", "boom")
        T.record_status(self.dir, cfg, False, "failed", "boom")
        self.assertEqual(T.load_status(self.dir)[T.status_key(cfg, False)]["fails"], 2)
        T.record_status(self.dir, cfg, False, "updated")
        self.assertEqual(T.load_status(self.dir)[T.status_key(cfg, False)]["fails"], 0)

    def test_rate_limits_are_not_the_sources_fault(self):
        # an hourly run without a token runs out of GitHub's 60 checks: the entries checked
        # after that fail every time, but nothing is wrong with them
        headers = email.message.Message()
        headers["X-RateLimit-Remaining"] = "0"
        limited = urllib.error.HTTPError("https://api.github.com/x", 403, "rate limit exceeded", headers, None)
        too_many = urllib.error.HTTPError("https://gitlab.com/x", 429, "Too Many Requests", None, None)
        cfg = {"name": "Emu"}
        for error in (T.github_error("o/r", limited), str(too_many)) * T.FAIL_ALERT:
            T.record_status(self.dir, cfg, False, "failed", error)
        self.assertEqual(T.failing_sources(self.dir), [])

    def test_other_403s_still_count(self):
        refused = urllib.error.HTTPError("https://api.github.com/x", 403, "Forbidden", email.message.Message(), None)
        cfg = {"name": "Emu"}
        for _ in range(T.FAIL_ALERT):
            T.record_status(self.dir, cfg, False, "failed", T.github_error("o/r", refused))
        self.assertEqual(len(T.failing_sources(self.dir)), 1)


class Verify(TempFolder):
    def test_a_download_finished_during_verify_is_kept(self):
        # Verify reads a manifest, spends minutes hashing, then records the checksums it
        # worked out. A download that finished meanwhile (the app runs both at once) must
        # still be in the manifest afterwards.
        emu = self.dir / "emulators" / "Emu"
        emu.mkdir(parents=True)
        (emu / "old.zip").write_bytes(b"old")
        T.save_manifest(emu, {"stable": {"version": "1", "key": "k1",
                                         "files": {"old.zip": {"key": "k1", "version": "1"}}}})
        real = T.sha256_of

        def hash_while_downloading(path):
            if not (emu / "new.zip").exists():                 # the download finishes now
                (emu / "new.zip").write_bytes(b"new")
                m = T.load_manifest(emu)
                m["stable"]["files"]["new.zip"] = {"key": "k2", "version": "2",
                                                   "sha256": hashlib.sha256(b"new").hexdigest()}
                T.save_manifest(emu, m)
            return real(path)
        with mock.patch.object(T, "sha256_of", hash_while_downloading), mock.patch("builtins.print"):
            T.verify_all(self.dir)
        files = T.load_manifest(emu)["stable"]["files"]
        self.assertIn("new.zip", files)
        self.assertEqual(files["old.zip"].get("sha256"), hashlib.sha256(b"old").hexdigest())
        self.assertIn("new.zip", (emu / "checksums.sha256").read_text())


class CustomNames(TempFolder):
    # each custom entry gets a folder named after it
    def setUp(self):
        super().setUp()
        for kind in T.CUSTOM_FILES:
            self.addCleanup(lambda k=kind: [T.table_for(k).pop(key) for key in list(T.table_for(k))
                                            if key.startswith("custom_")])

    def add(self, name):
        return T.add_custom_emulator(self.dir, {"name": name, "source": "github", "repo": "o/r"})

    def test_names_that_cant_be_folders_are_refused(self):
        for name in ("AC/DC", "back\\slash", "a:b", "..", ".", "_archive", "CON", "lpt1", "dots.",
                     "what?", "tab\there"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.add(name)
        self.assertFalse((self.dir / T.CUSTOM_FILES["emulator"]).exists())

    def test_ordinary_names_are_fine(self):
        for name in ("Dolphin (fork)", "AC-DC", "Émulateur 2.0", "con-man"):
            with self.subTest(name=name):
                self.add(name)

    def test_a_bad_name_in_the_file_is_skipped(self):
        (self.dir / T.CUSTOM_FILES["emulator"]).write_text(json.dumps(
            {"custom_up": {"name": "..", "source": "github", "repo": "o/r"},
             "custom_ok": {"name": "Fine", "source": "github", "repo": "o/r"}}))
        self.assertEqual(list(T.load_custom(self.dir, "emulator")), ["custom_ok"])


class CustomSources(TempFolder):
    # custom entries from GitHub, GitLab, Forgejo / Gitea, SourceForge or direct links (1.8.0)
    def setUp(self):
        super().setUp()
        for kind in T.CUSTOM_FILES:
            self.addCleanup(lambda k=kind: [T.table_for(k).pop(key) for key in list(T.table_for(k))
                                            if key.startswith("custom_")])

    def test_known_sites(self):
        cases = {
            "owner/repo": {"source": "github", "repo": "owner/repo"},
            "https://github.com/owner/repo/releases/latest": {"source": "github", "repo": "owner/repo"},
            "github.com/owner/repo.git": {"source": "github", "repo": "owner/repo"},
            "https://gitlab.com/group/sub/project/-/releases": {
                "source": "gitlab", "host": "https://gitlab.com", "repo": "group/sub/project"},
            "https://www.gitlab.com/group/project": {
                "source": "gitlab", "host": "https://gitlab.com", "repo": "group/project"},
            "https://codeberg.org/owner/repo/releases": {
                "source": "forgejo", "host": "https://codeberg.org", "repo": "owner/repo"},
            "https://gitea.com/owner/repo": {
                "source": "forgejo", "host": "https://gitea.com", "repo": "owner/repo"},
            "https://sourceforge.net/projects/ppsspp/files/": {"source": "sourceforge", "project": "ppsspp"},
            "https://sourceforge.net/p/vice-emu/code/": {"source": "sourceforge", "project": "vice-emu"},
            "https://mame.sourceforge.net/": {"source": "sourceforge", "project": "mame"},
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(T.project_link(text), want)
                self.assertEqual(T.source_problem(want), "")
        for text in ("https://example.org/owner/repo", "https://github.com/owner", "hello",
                     "https://downloads.sourceforge.net/project/x/file.zip"):
            with self.subTest(text=text):
                self.assertIsNone(T.project_link(text))

    def test_files_on_project_sites_are_files(self):
        # a download on GitHub / GitLab / Codeberg / SourceForge is a file, not the project
        files = ["https://github.com/o/r/releases/download/v1.0/emu-win64.zip",
                 "https://github.com/o/r/releases/download/v1.0/emu",
                 "https://github.com/o/r/archive/refs/tags/v1.0.tar.gz",
                 "https://gitlab.com/g/p/-/package_files/123/download",
                 "https://gitlab.com/g/p/-/releases/v1/downloads/emu.AppImage",
                 "https://gitlab.com/g/p/uploads/abc/emu.zip",
                 "https://codeberg.org/o/r/releases/download/v1/emu.zip",
                 "https://codeberg.org/attachments/4a1b2c3d",
                 "https://sourceforge.net/projects/x/files/1.0/emu.zip/download"]
        for url in files:
            with self.subTest(url=url):
                self.assertIsNone(T.project_link(url))
                with self.no_api() as asked, self.head("application/octet-stream"):
                    self.assertEqual(T.identify_link(url), ("file", url))
                asked.assert_not_called()          # no need to ask whether it's a project
        # pages of a project stay the project
        for url in ("https://github.com/o/r/releases/latest", "https://gitlab.com/g/p/-/releases",
                    "https://sourceforge.net/projects/x/files/", "https://github.com/o/downloads"):
            with self.subTest(url=url):
                self.assertIsNotNone(T.project_link(url))

    def test_link_details(self):
        cases = {
            # SourceForge's own subdomains aren't projects; files there are files
            "https://prdownloads.sourceforge.net/foo/emu-win.zip": None,
            "https://foo.sourceforge.io/download/emu.zip": None,
            "https://web.sourceforge.net/x": None,
            # GitLab group / project names that look like download words are still projects
            "https://gitlab.com/mygroup/downloads/emu": {
                "source": "gitlab", "host": "https://gitlab.com", "repo": "mygroup/downloads/emu"},
            "https://gitlab.com/group/sub/archive": {
                "source": "gitlab", "host": "https://gitlab.com", "repo": "group/sub/archive"},
            # GitLab pages linked without /-/
            "https://gitlab.com/group/project/releases": {
                "source": "gitlab", "host": "https://gitlab.com", "repo": "group/project"},
            "https://gitlab.com/group/project/tree/main": {
                "source": "gitlab", "host": "https://gitlab.com", "repo": "group/project"},
            # a link pasted without https:// isn't a GitHub owner/repo
            "example.org/emu.zip": None,
            "dolphin-emu.org/download": None,
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(T.project_link(text), want)

    def test_self_hosted_address_without_password(self):
        asked = []

        def answers(url, retries=2, timeout=20, **_k):
            asked.append(url)
            if url.endswith("/api/v1/repos/me/emu"):
                return io.BytesIO(b'{"full_name": "me/emu"}')
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
        with mock.patch.object(T, "http_open", answers):
            what, found = T.identify_link("https://user:pw@git.example.org:3000/me/emu")
        self.assertEqual(found["host"], "https://git.example.org:3000")
        self.assertNotIn("user", asked[0])
        self.assertEqual(T.source_problem(found), "")

    def test_quick_check_for_direct_links(self):
        with self.no_api() as asked, self.head("application/octet-stream"):
            self.assertEqual(T.identify_link("https://example.org/get/windows", ask=False)[0], "file")
        asked.assert_not_called()

    def test_bad_sources_refused(self):
        for cfg in ({"source": "page"}, {"source": "gitlab", "host": "gitlab.com", "repo": "a/b"},
                    {"source": "gitlab", "host": "https://gitlab.com", "repo": "a"},
                    {"source": "forgejo", "host": "https://x.org", "repo": "a/b/c"},
                    {"source": "sourceforge", "project": "a/b"}, {"source": "static", "urls": []},
                    {"source": "github", "repo": "../x"}):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                T.add_custom_emulator(self.dir, dict(cfg, name="X"))

    def test_saved_and_loaded(self):
        added = [T.add_custom_emulator(self.dir, {"name": "Lab", "source": "gitlab",
                                                  "host": "https://gitlab.com", "repo": "g/p"}),
                 T.add_custom_emulator(self.dir, {"name": "Berg", "source": "forgejo",
                                                  "host": "https://codeberg.org", "repo": "o/r"}),
                 T.add_custom_emulator(self.dir, {"name": "Forge", "source": "sourceforge",
                                                  "project": "forge"})]
        loaded = T.load_custom(self.dir, "emulator")
        self.assertEqual(sorted(loaded), sorted(added))
        self.assertEqual(T.project_page(loaded[added[1]]), "https://codeberg.org/o/r")
        self.assertEqual(T.release_page(loaded[added[0]]), "https://gitlab.com/g/p/-/releases")

    def no_api(self):
        return mock.patch.object(T, "http_open", side_effect=urllib.error.HTTPError("u", 404, "x", None, None))

    def test_self_hosted_sites_are_asked(self):
        asked = []

        def answers(url, retries=2, timeout=20, **_k):
            asked.append((retries, timeout))
            body = {"https://git.example.org/api/v1/repos/me/emu": {"full_name": "me/emu"},
                    "https://lab.example.org/api/v4/projects/team%2Femu": {"path_with_namespace": "team/emu"}}
            if url not in body:
                raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
            return io.BytesIO(json.dumps(body[url]).encode())
        with mock.patch.object(T, "http_open", answers):
            self.assertEqual(T.identify_link("https://git.example.org/me/emu/releases"),
                             ("project", {"source": "forgejo", "host": "https://git.example.org",
                                          "repo": "me/emu"}))
            self.assertEqual(T.identify_link("https://lab.example.org/team/emu/-/releases"),
                             ("project", {"source": "gitlab", "host": "https://lab.example.org",
                                          "repo": "team/emu"}))
        # each site is asked once, briefly: a site that doesn't answer isn't a project site
        self.assertTrue(all(r == (1, T.CHECK_TIMEOUT) for r in asked), asked)

    def head(self, content_type, disposition=""):
        class Answer:
            headers = email.message.Message()
            def __enter__(self): return self
            def __exit__(self, *a): return False
        Answer.headers["Content-Type"] = content_type
        if disposition:
            Answer.headers["Content-Disposition"] = disposition
        return mock.patch("urllib.request.urlopen", return_value=Answer())

    def test_files_and_pages(self):
        no_api = self.no_api()
        with no_api as asked, self.head("application/zip"):
            self.assertEqual(T.identify_link("https://example.org/files/emu-win64.zip"),
                             ("file", "https://example.org/files/emu-win64.zip"))
            asked.assert_not_called()           # a file name: no need to ask for a project
        with no_api, self.head("application/octet-stream"):
            self.assertEqual(T.identify_link("https://example.org/download/latest")[0], "file")
        with no_api, self.head("text/html", "attachment; filename=emu.zip"):
            self.assertEqual(T.identify_link("https://example.org/get?id=3")[0], "file")
        with no_api, self.head("text/html; charset=utf-8"), self.assertRaises(ValueError) as e:
            T.identify_link("https://example.org/downloads/page")
        self.assertIn("web page", str(e.exception))
        with self.assertRaises(ValueError):
            T.identify_link("not a link at all")

    def test_sourceforge_file_checked_as_a_plain_script(self):
        # SourceForge answers browsers with a "your download will start" page
        sent = []

        class Answer:
            headers = email.message.Message()
            def __enter__(self): return self
            def __exit__(self, *a): return False
        Answer.headers["Content-Type"] = "application/octet-stream"

        def urlopen(req, timeout=None):
            sent.append(req.get_header("User-agent"))
            return Answer()
        with mock.patch("urllib.request.urlopen", urlopen):
            T.identify_link("https://downloads.sourceforge.net/project/x/emu.zip")
            T.identify_link("https://example.org/files/emu.zip")
        self.assertEqual(sent[0], T.PLAIN_UA)
        self.assertNotEqual(sent[1], T.PLAIN_UA)

    def test_missing_link(self):
        gone = urllib.error.HTTPError("u", 404, "Not Found", None, None)
        with mock.patch.object(T, "http_open", side_effect=gone), \
                mock.patch("urllib.request.urlopen", side_effect=gone), self.assertRaises(ValueError) as e:
            T.identify_link("https://example.org/a/b")
        self.assertIn("nothing found", str(e.exception))

    def test_entries_this_version_cant_use_are_kept_when_saving(self):
        # e.g. written by a newer version: adding or removing an entry here must not delete them
        path = self.dir / T.CUSTOM_FILES["emulator"]
        future = {"name": "Future", "source": "some_new_site", "id": 7}
        path.write_text(json.dumps({"custom_future": future,
                                    "custom_gone": {"name": "Gone", "source": "github", "repo": "o/g"}}))
        T.load_custom(self.dir, "emulator")
        T.add_custom_emulator(self.dir, {"name": "New", "source": "github", "repo": "o/n"})
        saved = json.loads(path.read_text())
        self.assertEqual(saved["custom_future"], future)
        self.assertIn("custom_new", saved)
        entries = T.load_custom(self.dir, "emulator")      # remove one, as the app does
        entries.pop("custom_gone")
        T.save_custom(self.dir, "emulator", entries)
        saved = json.loads(path.read_text())
        self.assertNotIn("custom_gone", saved)
        self.assertEqual(saved["custom_future"], future)

    def test_a_damaged_file_is_copied_before_saving(self):
        path = self.dir / T.CUSTOM_FILES["tool"]
        for i, text in enumerate(('{"custom_mine": {"name": "Mine"},}', "[]")):
            with self.subTest(text=text), mock.patch("builtins.print") as said:
                path.write_text(text)
                self.assertEqual(T.load_custom(self.dir, "tool"), {})
                self.assertIn("couldn't read", said.call_args[0][0])
                T.save_custom(self.dir, "tool", {})
                copy = path.with_name(path.name + (".damaged" if not i else ".damaged2"))
                self.assertEqual(copy.read_text(), text)
                self.assertEqual(json.loads(path.read_text()), {})

    def test_a_file_that_cant_be_read_is_left_alone(self):
        path = self.dir / T.CUSTOM_FILES["tool"]
        path.write_text('{"custom_mine": {"name": "Mine"}}')
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("no")):
            with self.assertRaises(PermissionError):
                T.save_custom(self.dir, "tool", {})
        self.assertIn("Mine", path.read_text())

    def test_older_entries_still_load(self):
        (self.dir / T.CUSTOM_FILES["tool"]).write_text(json.dumps(
            {"custom_a": {"name": "A", "source": "github", "repo": "o/r"},
             "custom_b": {"name": "B", "source": "static", "urls": ["https://x.org/b.zip"]},
             "custom_c": {"name": "C", "source": "nightly_link", "repo": "o/r"}}))
        self.assertEqual(sorted(T.load_custom(self.dir, "tool")), ["custom_a", "custom_b"])


class Readme(unittest.TestCase):
    def test_lists_every_linux_type(self):
        part = T.readme_text().split("--linux-formats <type>")[1].split("e.g.")[0]
        for fmt in T.LINUX_FORMATS:
            self.assertRegex(part, rf"\b{fmt}\b")


class Quiet(unittest.TestCase):
    def test_only_this_threads_lines_are_left_out(self):
        out, inside, done = io.StringIO(), threading.Event(), threading.Event()

        def background():
            with T.quiet():
                inside.set()
                done.wait(5)
                T._say("hidden")
        with mock.patch.object(sys, "stdout", out):
            t = threading.Thread(target=background)
            t.start()
            inside.wait(5)
            T._say("shown")
            done.set()
            t.join()
            with T.quiet():
                pass
            T._say("shown again")
        self.assertEqual(out.getvalue(), "shown\nshown again\n")


class GitHubToken(unittest.TestCase):
    # the GitHub token goes to GitHub's API and nowhere else
    def sent(self, url):
        reqs = []
        opener = sys.modules["emutracker.net"]._GITHUB_OPENER
        with mock.patch.object(T, "GITHUB", {**T.GITHUB, "token": "secret-token"}), \
                mock.patch("urllib.request.urlopen", lambda req, timeout=None: reqs.append(req) or "ok"), \
                mock.patch.object(opener, "open", lambda req, timeout=None: reqs.append(req) or "ok"), \
                mock.patch("builtins.print"):
            T.http_open(url)
        req = reqs[0]
        return req.get_header("Authorization"), req

    def test_only_to_githubs_api(self):
        auth, req = self.sent("https://api.github.com/repos/o/r/releases/latest")
        self.assertEqual(auth, "Bearer secret-token")
        self.assertNotIn("Authorization", req.headers)     # not passed on if GitHub redirects
        for url in ("https://api.github.com.example.org/o/r",
                    "https://example.org/api.github.com/o/r",
                    "https://example.org/api/v1/repos/api.github.com/x",
                    "http://api.github.com/repos/o/r",
                    "https://github.com/o/r/releases/download/v1/emu.zip"):
            with self.subTest(url=url):
                self.assertIsNone(self.sent(url)[0])


    def test_redirects_keep_the_token_only_within_githubs_api(self):
        import urllib.request
        handler = sys.modules["emutracker.net"]._GitHubRedirect()
        req = urllib.request.Request("https://api.github.com/repos/old/name/releases/latest")
        req.add_unredirected_header("Authorization", "Bearer secret-token")
        moved = handler.redirect_request(req, None, 301, "Moved", {},
                                         "https://api.github.com/repositories/123/releases/latest")
        self.assertEqual(moved.get_header("Authorization"), "Bearer secret-token")
        away = handler.redirect_request(req, None, 302, "Found", {}, "https://example.org/x")
        self.assertIsNone(away.get_header("Authorization"))
        self.assertNotIn("Authorization", away.headers)


class FolderLayout(TempFolder):
    def test_main_folder_is_not_an_emulators_folder(self):
        # the main folder holds emulators/ and launchers/ (and a log, from a mixed-up run)
        for name in ("emulators", "launchers", "tools"):
            (self.dir / name).mkdir()
        (self.dir / T.LOG_FILE).write_text("")
        self.assertFalse(T.is_emulators_folder(self.dir))

    def test_old_emulators_folders(self):
        (self.dir / T.SELECTION_FILE).write_text("{}")
        self.assertTrue(T.is_emulators_folder(self.dir))
        other = self.dir / "old"
        (other / "_Launchers").mkdir(parents=True)
        self.assertTrue(T.is_emulators_folder(other))

    def test_an_empty_folder_is_not(self):
        self.assertFalse(T.is_emulators_folder(self.dir))

    def test_exact_names(self):
        # on drives that ignore case, "Launchers" would also be found as "launchers";
        # _exact_names only counts the name as it is really spelt
        (self.dir / "launchers").mkdir()
        self.assertEqual(T._exact_names(self.dir, ["Launchers"]), [])
        self.assertTrue(T._exact_names(self.dir, ["launchers"]))

    def test_default_folders(self):
        saved = dict(T.FOLDERS)
        self.addCleanup(lambda: (T.FOLDERS.clear(), T.FOLDERS.update(saved)))
        root = T.set_folders(self.dir)
        self.assertEqual(root, self.dir / "emulators")
        self.assertEqual(T.folder_of(root, "launcher"), self.dir / "launchers")
        self.assertEqual(T.folder_of(root, "tool"), self.dir / "tools")

    def _layout(self, *names):
        saved = dict(T.FOLDERS)
        self.addCleanup(lambda: (T.FOLDERS.clear(), T.FOLDERS.update(saved)))
        for name in names:
            (self.dir / name).mkdir(parents=True)
        return T.set_folders(self.dir)

    def test_rom_tools_is_renamed_once(self):
        # before 1.6.0 the tools folder was rom-tools/: it's renamed to tools/, contents and all
        root = self._layout("emulators", "rom-tools/Igir/Linux")
        self.assertEqual(T.folder_of(root, "tool"), self.dir / "rom-tools")   # used until renamed
        msg = T.upgrade_layout(root)
        self.assertIn("Renamed the tools folder", msg)
        self.assertTrue((self.dir / "tools" / "Igir" / "Linux").is_dir())
        self.assertFalse((self.dir / "rom-tools").exists())
        self.assertEqual(T.folder_of(root, "tool"), self.dir / "tools")
        self.assertEqual(T.upgrade_layout(root), "")                           # nothing left to do

    def test_rom_tools_kept_when_it_cant_be_renamed(self):
        root = self._layout("emulators", "rom-tools/Igir")
        with mock.patch.object(Path, "rename", side_effect=PermissionError("in use")):
            msg = T.upgrade_layout(root)
        self.assertIn("Couldn't rename", msg)
        self.assertEqual(T.folder_of(root, "tool"), self.dir / "rom-tools")   # still found there

    def test_rom_tools_and_tools_both_there(self):
        root = self._layout("emulators", "rom-tools/Igir", "tools/Retool")
        self.assertIn("Both", T.upgrade_layout(root))
        self.assertEqual(T.folder_of(root, "tool"), self.dir / "tools")
        self.assertTrue((self.dir / "rom-tools" / "Igir").is_dir())             # left alone

    def test_tools_with_a_folder_of_their_own_are_left_alone(self):
        saved = dict(T.FOLDERS)
        self.addCleanup(lambda: (T.FOLDERS.clear(), T.FOLDERS.update(saved)))
        (self.dir / "rom-tools" / "Igir").mkdir(parents=True)
        own = self.dir / "elsewhere"
        root = T.set_folders(self.dir, {"tool": own})
        self.assertEqual(T.upgrade_layout(root), "")
        self.assertTrue((self.dir / "rom-tools").is_dir())
        self.assertEqual(T.folder_of(root, "tool"), own)


# Holds the lock in another program until its input is closed. Prints "held" once it has it.
HOLDER = """
import sys
sys.path.insert(0, sys.argv[1])
from emutracker import tracker as T
with T.COLLECTION_LOCK.hold(sys.argv[2]):
    print("held", flush=True)
    sys.stdin.read()
"""


class SavedLinuxTypes(TempFolder):
    """selection.json from before Arch packages (1.10.0): "every type" gets them too."""
    def saved(self, **sel):
        (self.dir / T.SELECTION_FILE).write_text(json.dumps(sel))
        return T.load_selection(self.dir)["linux_formats"]

    def test_every_type_before_gets_arch_packages(self):
        self.assertEqual(self.saved(linux_formats=["appimage", "deb", "rpm", "flatpak", "archive"]),
                         T.LINUX_FORMATS)

    def test_a_narrowed_choice_stays(self):
        self.assertEqual(self.saved(linux_formats=["appimage", "flatpak"]), ["appimage", "flatpak"])

    def test_left_out_on_purpose_stays_out(self):
        sel = T.load_selection(self.dir) or {"linux_formats": ["appimage", "deb", "rpm", "flatpak", "archive"]}
        T.save_selection(self.dir, sel)          # saved by this version: it knows Arch packages
        self.assertEqual(json.loads((self.dir / T.SELECTION_FILE).read_text())["linux_formats_known"],
                         T.LINUX_FORMATS)
        self.assertNotIn("arch", T.load_selection(self.dir)["linux_formats"])


class OtherProgram:
    def other_program(self, folder=None):
        p = subprocess.Popen([sys.executable, "-c", HOLDER, str(PROJECT / "src"), str(folder or self.dir)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.finish, p)
        self.assertEqual(p.stdout.readline().strip(), "held")
        return p

    @staticmethod
    def finish(p):
        p.kill()
        p.wait(10)
        for pipe in (p.stdin, p.stdout):
            if pipe and not pipe.closed:
                pipe.close()


class OneCopyAtATime(OtherProgram, TempFolder):
    def test_busy_while_another_program_works(self):
        p = self.other_program()
        with self.assertRaises(T.FolderBusy):
            with T.COLLECTION_LOCK.hold(self.dir):
                pass
        p.stdin.close()                           # the other program finishes...
        p.wait(10)
        with T.COLLECTION_LOCK.hold(self.dir):    # ...and we can start
            pass

    def test_a_crashed_program_leaves_no_lock(self):
        p = self.other_program()
        p.kill()
        p.wait(10)
        with T.COLLECTION_LOCK.hold(self.dir):
            pass

    def test_verify_waits_for_the_other_program(self):
        # --verify rewrites manifests: not while the app (or another --verify) works here
        self.other_program()
        with self.assertRaises(T.FolderBusy), mock.patch("builtins.print"):
            T.verify_all(self.dir)

    def test_several_jobs_in_one_program_share_it(self):
        # the app runs a few downloads at once: all share the lock, and the last one lets go
        with T.COLLECTION_LOCK.hold(self.dir):
            with T.COLLECTION_LOCK.hold(self.dir):
                pass
            self.assertIsNotNone(T.COLLECTION_LOCK._file)       # the first job still holds it
        self.assertIsNone(T.COLLECTION_LOCK._file)
        p = self.other_program()                                 # now free for others
        p.stdin.close()
        p.wait(10)


class DeleteFiles(OtherProgram, TempFolder):
    """Deleting an entry's files by hand (the Files window, --delete-files, the web UI)."""
    def setUp(self):
        super().setUp()
        self.root = self.dir / "emulators"
        self.emu = self.root / "PCSX2"
        win = self.emu / "Windows"
        (win / "nightly").mkdir(parents=True)
        (win / "pcsx2-v2.6.7z").write_bytes(b"s" * 10)
        (win / "pcsx2-v2.6").mkdir()                              # unpacked next to it
        (win / "pcsx2-v2.6" / "pcsx2.exe").write_bytes(b"u" * 5)
        (win / "nightly" / "pcsx2-dev.7z").write_bytes(b"n" * 7)
        arch = win / "_archive"
        arch.mkdir()
        (arch / "v2.4__pcsx2-v2.4.7z").write_bytes(b"o" * 20)
        (arch / "v2.5__pcsx2-v2.5.7z").write_bytes(b"p" * 30)
        os.utime(arch / "v2.4__pcsx2-v2.4.7z", (1000, 1000))      # v2.5 is the newer one
        T.write_sums(arch, {"v2.4__pcsx2-v2.4.7z": "a" * 64, "v2.5__pcsx2-v2.5.7z": "b" * 64})
        T.save_manifest(self.emu, {
            "stable": {"version": "v2.6", "key": "k1", "files": {
                "Windows/pcsx2-v2.6.7z": {"key": "k1", "version": "v2.6", "sha256": "c" * 64,
                                          "unpacked": "Windows/pcsx2-v2.6"}}},
            "nightly": {"version": "v2.7-dev", "key": "k2", "files": {
                "Windows/nightly/pcsx2-dev.7z": {"key": "k2", "version": "v2.7-dev", "sha256": "d" * 64}}}})

    def test_listing(self):
        got = T.stored_files(self.emu)
        self.assertEqual([(ch, [f.path for f in fs]) for ch, fs in got.current],
                         [("stable", ["Windows/pcsx2-v2.6.7z"]), ("nightly", ["Windows/nightly/pcsx2-dev.7z"])])
        self.assertEqual(got.current[0][1][0].size, 15)               # with its unpacked folder
        self.assertEqual([v for v, _ in got.older], ["v2.5", "v2.4"])  # newest first
        old = got.older[1][1][0]
        self.assertEqual((old.path, old.name, old.archived), ("Windows/_archive/v2.4__pcsx2-v2.4.7z",
                                                              "Windows/pcsx2-v2.4.7z", True))
        self.assertEqual(got.size, 15 + 7 + 20 + 30)
        self.assertTrue(T.stored_files(self.root / "Nothing").empty)

    def test_a_programs_own_archive_folder_is_left_alone(self):
        # a program that ships an _archive folder of its own, unpacked here and in an archived copy
        mine = self.emu / "Windows" / "pcsx2-v2.6" / "_archive"
        mine.mkdir()
        (mine / "v1__data.bin").write_bytes(b"x" * 3)
        old_unpacked = self.emu / "Windows" / "_archive" / "v2.5__pcsx2-v2.5" / "_archive"
        old_unpacked.mkdir(parents=True)
        (old_unpacked / "v1__data.bin").write_bytes(b"y" * 3)
        self.assertEqual(T.archive_folders(self.emu), [self.emu / "Windows" / "_archive"])
        listed = [f.path for _, fs in T.stored_files(self.emu).older for f in fs]
        self.assertFalse(any("data.bin" in p for p in listed), listed)
        with self.assertRaises(FileNotFoundError):
            T.delete_file(self.root, self.emu, "Windows/pcsx2-v2.6/_archive/v1__data.bin")
        with mock.patch("builtins.print"):
            T.trim_archives(self.root, keep=1)
        self.assertTrue((mine / "v1__data.bin").exists())                  # trimming left it too
        self.assertTrue((old_unpacked / "v1__data.bin").exists())
        self.assertFalse((self.emu / "Windows" / "_archive" / "v2.4__pcsx2-v2.4.7z").exists())

    def test_delete_an_older_version(self):
        f = T.delete_file(self.root, self.emu, "Windows/_archive/v2.4__pcsx2-v2.4.7z")
        self.assertEqual(f.size, 20)
        arch = self.emu / "Windows" / "_archive"
        self.assertFalse((arch / "v2.4__pcsx2-v2.4.7z").exists())
        self.assertEqual(T.read_sums(arch), {"v2.5__pcsx2-v2.5.7z": "b" * 64})
        T.delete_file(self.root, self.emu, "Windows/_archive/v2.5__pcsx2-v2.5.7z")
        self.assertFalse(arch.exists())                     # empty: gone, checksum list too

    def test_delete_a_current_file(self):
        T.delete_file(self.root, self.emu, "Windows/pcsx2-v2.6.7z")
        self.assertFalse((self.emu / "Windows" / "pcsx2-v2.6.7z").exists())
        self.assertFalse((self.emu / "Windows" / "pcsx2-v2.6").exists())     # and its unpacked copy
        manifest = T.load_manifest(self.emu)
        self.assertEqual(T.channel_state(manifest, "stable")["files"], {})
        self.assertIn("Windows/nightly/pcsx2-dev.7z", T.channel_state(manifest, "nightly")["files"])
        self.assertEqual(T.read_sums(self.emu), {"Windows/nightly/pcsx2-dev.7z": "d" * 64})

    def test_only_listed_files(self):
        (self.dir / "secret.txt").write_text("keep")
        (self.emu / "mine.txt").write_text("keep")
        for path in ("../../secret.txt", str(self.dir / "secret.txt"), "manifest.json", "mine.txt",
                     "Windows/_archive/" + T.ARCHIVE_SUMS, "Windows\\pcsx2-v2.6.7z", "",
                     "Windows/../Windows/pcsx2-v2.6.7z", "Windows/pcsx2-v2.6"):
            with self.assertRaises(FileNotFoundError, msg=path):
                T.delete_file(self.root, self.emu, path)
        self.assertTrue((self.dir / "secret.txt").exists())
        self.assertTrue((self.emu / "mine.txt").exists())

    def test_links_out_are_not_followed(self):
        (self.dir / "secret.txt").write_text("keep")
        link = self.emu / "Windows" / "_archive" / "v1__evil.7z"
        link.symlink_to(self.dir / "secret.txt")
        self.assertNotIn("Windows/_archive/v1__evil.7z", [f.path for f in T.stored_files(self.emu).files])
        T.delete_all(self.root, self.emu)
        self.assertTrue((self.dir / "secret.txt").exists())

    def test_delete_all(self):
        gone = T.delete_all(self.root, self.emu)
        self.assertEqual((len(gone.files), gone.size), (4, 72))
        self.assertFalse(self.emu.exists())                 # nothing else was in it
        self.assertTrue(self.root.is_dir())
        self.assertTrue(T.delete_all(self.root, self.emu).empty)     # nothing left: fine

    def test_delete_all_keeps_other_files(self):
        (self.emu / "Windows" / "my-settings.ini").write_text("mine")
        T.delete_all(self.root, self.emu)
        self.assertEqual(sorted(p.relative_to(self.emu).as_posix() for p in self.emu.rglob("*")),
                         ["Windows", "Windows/my-settings.ini", "manifest.json"])
        self.assertTrue(T.stored_files(self.emu).empty)

    def test_command_line(self):
        def run(*args):
            return subprocess.run([sys.executable, str(PROJECT / "emutracker.py"), "--dir", str(self.dir),
                                   "--offline", "--delete-files", "pcsx2", *args],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        r = run("--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Current version v2.6: 1 file(s)", r.stdout)
        self.assertIn("Older versions v2.5, v2.4: 2 file(s), 50.0 B", r.stdout)
        self.assertIn("Would delete 4 file(s), freeing 72.0 B.", r.stdout)
        r = run()                                            # no keyboard to ask on, no --yes
        self.assertEqual(r.returncode, 1)
        self.assertIn("add --yes", r.stderr)
        self.assertTrue(self.emu.exists())
        r = run("--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Deleted 4 file(s) of PCSX2, freed 72.0 B.", r.stdout)
        self.assertFalse(self.emu.exists())

    def test_not_while_another_program_works(self):
        self.other_program(self.root)
        with self.assertRaises(T.FolderBusy):
            T.delete_file(self.root, self.emu, "Windows/pcsx2-v2.6.7z")
        with self.assertRaises(T.FolderBusy):
            T.delete_all(self.root, self.emu)
        self.assertTrue((self.emu / "Windows" / "pcsx2-v2.6.7z").exists())


class Runs(TempFolder):
    """process() as the command line calls it, with a made-up source and faked downloads."""
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(T, "download_part", self.fake_download),
                  mock.patch.dict(T.SETTINGS, {"cpu": list(T.CPU_TYPES), "keep_archived": 0, "jobs": 1}),
                  mock.patch.dict(T.POLICY, {"mode": "delete"}),
                  mock.patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)
        self.downloaded = []

    def fake_download(self, asset, dest_dir, progress):
        self.downloaded.append(asset.name)
        dest_dir.mkdir(parents=True, exist_ok=True)
        part = dest_dir / (asset.name + ".part")
        part.write_text(asset.sig)
        return part, "0" * 64

    def run_once(self, cfg):
        self.downloaded.clear()
        return T.process(cfg, self.dir, T.ALL_OSES, T.LINUX_FORMATS, False, False, False)

    def on_disk(self, name):
        return sorted(p.name for p in (self.dir / name).rglob("*")
                      if p.is_file() and p.name not in ("manifest.json", "checksums.sha256"))


class PartOfAReleaseMissing(Runs):
    """RPCS3's files come from a repository per platform: one that can't be read for now."""
    CFG = {"name": "Many", "source": "github", "repos": ["o/win", "o/x64", "o/arm64"]}
    FILES = {"o/win": "emu-{}-win64.7z", "o/x64": "emu-{}-linux64.AppImage",
             "o/arm64": "emu-{}-linux-aarch64.AppImage"}

    def setUp(self):
        super().setUp()
        self.version, self.down = "1", set()
        p = mock.patch.object(T, "_gh_release", self.release)
        p.start()
        self.addCleanup(p.stop)

    def release(self, repo, nightly, want, tag_re=None):
        if repo in self.down:
            raise OSError("timed out")
        name = self.FILES[repo].format(self.version)
        return {"tag_name": f"{repo[2:]}-{self.version}", "assets": [
            {"name": name, "browser_download_url": f"https://example.org/{name}", "size": 0,
             "digest": "sha256:" + hashlib.sha256(name.encode()).hexdigest()}]}

    def names(self, *versions):
        return sorted(f.format(v) for f, v in zip(self.FILES.values(), versions))

    def test_files_of_the_missing_repository_stay(self):
        self.run_once(self.CFG)
        self.assertEqual(self.on_disk("Many"), self.names("1", "1", "1"))
        self.down = {"o/x64"}
        self.assertEqual(self.run_once(self.CFG), "up to date")
        self.assertEqual(self.on_disk("Many"), self.names("1", "1", "1"))
        self.down = set()                                  # back again: nothing to download
        self.run_once(self.CFG)
        self.assertEqual(self.downloaded, [])

    def test_the_others_are_still_updated(self):
        self.run_once(self.CFG)
        self.version, self.down = "2", {"o/x64"}
        self.assertEqual(self.run_once(self.CFG), "updated")
        self.assertEqual(self.on_disk("Many"), self.names("2", "1", "2"))
        self.down = set()
        self.run_once(self.CFG)
        self.assertEqual(self.on_disk("Many"), self.names("2", "2", "2"))

    def test_no_build_for_another_cpu_instead(self):
        with mock.patch.dict(T.SETTINGS, {"cpu": ["x64"]}):
            win, x64, _ = (f.format("1") for f in self.FILES.values())
            self.run_once(self.CFG)
            self.assertEqual(self.on_disk("Many"), sorted([win, x64]))
            self.version, self.down = "2", {"o/x64"}
            self.run_once(self.CFG)                        # the ARM build isn't taken instead
            win2, x64_2, arm2 = (f.format("2") for f in self.FILES.values())
            self.assertEqual(self.on_disk("Many"), sorted([win2, x64]))
            self.down = set()
            self.run_once(self.CFG)
            self.assertEqual(self.on_disk("Many"), sorted([win2, x64_2]))
            # a project that really has no x64 build: its ARM build is still taken
            self.run_once(dict(self.CFG, name="Arm", repos=["o/win", "o/arm64"]))
            self.assertEqual(self.on_disk("Arm"), sorted([win2, arm2]))


class SameNameBuilds(Runs):
    """A rolling release built more than once a day: every build is "latest <that day>"."""
    CFG = {"name": "Rolling", "source": "github", "repo": "o/r"}
    FILES = {"Linux": ("emu-sdl1-x86_64.zip", "emu-sdl2-x86_64.zip"),
             "Windows": ("emu-win-arm64.zip", "emu-win-x86_32.zip", "emu-win-x86_64.zip")}

    def setUp(self):
        super().setUp()
        T.SETTINGS["keep_archived"] = 1
        T.POLICY["mode"] = "archive"
        self.failing = set()

    def fake_download(self, asset, dest_dir, progress):
        if asset.name in self.failing:
            raise OSError("paused")
        return super().fake_download(asset, dest_dir, progress)

    def build(self, n):
        """Build n: some of its files have the size they had in the build before."""
        rel = T.Release("latest 2026-12-21", f"latest|{n}", [
            T.Asset(name, "https://example.org/" + name, os_name, 1,
                    sig=f"{n}{name}" + "x" * (n if "sdl2" in name or "arm64" in name else 0))
            for os_name, names in self.FILES.items() for name in names])
        return T.process(self.CFG, self.dir, T.ALL_OSES, T.LINUX_FORMATS, False, False, False, rel=rel)

    def archived(self):
        """{file: number of the build it's from} in the _archive folders."""
        return {p.name.split("__")[1]: int(p.read_text()[0]) for p in self.dir.rglob("_archive/*__*")}

    def test_the_whole_build_before_is_kept(self):
        every = [n for names in self.FILES.values() for n in names]
        for n in (1, 2, 3, 4):
            self.assertEqual(self.build(n), "updated")
            if n > 1:
                self.assertEqual(self.archived(), dict.fromkeys(every, n - 1))

    def test_paused_halfway(self):
        every = [n for names in self.FILES.values() for n in names]
        self.build(1)
        self.build(2)
        self.failing = {"emu-win-x86_64.zip", "emu-sdl1-x86_64.zip"}
        self.assertEqual(self.build(3), "failed")
        self.failing = set()
        self.assertEqual(self.build(3), "updated")
        self.assertEqual(self.archived(), dict.fromkeys(every, 2))
        self.assertNotIn("archive_as", (self.dir / "Rolling" / "manifest.json").read_text())

    def test_other_versions_keep_their_plain_name(self):
        self.build(1)
        self.build(2)
        names = {p.name.split("__")[0] for p in self.dir.rglob("_archive/*__*")}
        self.assertEqual(names, {"latest 2026-12-21"})


class FixedLinks(Runs):
    """A fixed download link whose server doesn't answer the check."""
    CFG = {"name": "Fixed", "source": "static",
           "urls": [{"url": "https://example.org/f.zip", "os": "Windows"}]}

    def setUp(self):
        super().setUp()
        self.error = None
        p = mock.patch.object(T.urllib.request, "urlopen", self.answer)
        p.start()
        self.addCleanup(p.stop)

    def answer(self, req, timeout=None):
        if self.error:
            raise self.error
        r = mock.MagicMock()
        r.__enter__.return_value.headers = {"ETag": "e1", "Content-Length": "5"}
        return r

    @staticmethod
    def http_error(code):
        return urllib.error.HTTPError("https://example.org/f.zip", code, "no", email.message.Message(),
                                      io.BytesIO())

    def test_a_failed_check_downloads_nothing(self):
        self.run_once(self.CFG)
        for error in (urllib.error.URLError("timed out"), self.http_error(503)):
            with self.subTest(error=error):
                self.error = error
                with self.assertRaisesRegex(RuntimeError, "couldn't check"):
                    self.run_once(self.CFG)
                self.error = None
                self.assertEqual(self.run_once(self.CFG), "up to date")
                self.assertEqual(self.downloaded, [])
        self.assertEqual(self.on_disk("Fixed"), ["f.zip"])

    def test_a_server_that_refuses_the_question(self):
        self.error = self.http_error(405)
        self.assertEqual(self.run_once(self.CFG), "updated")
        self.assertEqual(self.run_once(self.CFG), "up to date")


if __name__ == "__main__":
    unittest.main()
