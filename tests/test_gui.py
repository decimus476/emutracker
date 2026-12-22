# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""The desktop app, driven without a screen (Qt's "offscreen" platform) and without the
network: start-up, Settings (App data, Create token), Backup, your own icons, where icons come
from, and a download with a made-up release whose file is "downloaded" by a fake. Message boxes
are answered by the test (ANSWER), restarts are recorded instead of done.

Skipped where PySide6 isn't installed. Run from the project folder:
    python3 -m unittest discover -s tests          (on NixOS: nix develop -c ...)
"""
import _isolate  # noqa: F401  (first: throwaway settings folders)
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QColor, QFont, QImage
    from PySide6.QtWidgets import QApplication, QLabel, QMenu, QMessageBox, QPushButton
    from emutracker import gui as G
    from emutracker import tracker as T
    HAVE_QT = True
except ImportError:                     # PySide6 not installed: the class below is skipped
    HAVE_QT = False

ANSWER = []                             # the button text the next message box gets "clicked"
SHOWN = []                              # texts of information / warning boxes
MENUS = []                              # actions of each context menu opened


def offline(*_a, **_k):
    raise OSError("no network in tests")


class Ignore:
    """Stands in for a closed window's thread pools: work handed to it is dropped."""
    def submit(self, *_a, **_k):
        return None

    def shutdown(self, *_a, **_k):
        return None


def small_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("emu.exe", b"not really an emulator")
    return buf.getvalue()


@unittest.skipUnless(HAVE_QT, "PySide6 isn't installed")
class Gui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        G.apply_theme("snes")
        cls.head, body = G.pick_font()
        cls.app.setStyleSheet(G.stylesheet(cls.head, body))

        class TestMenu(QMenu):
            def exec(self, *_a):
                MENUS.append([a.text() for a in self.actions()])
        patches = [mock.patch.object(T, "get_json", offline), mock.patch.object(T, "get_text", offline),
                   mock.patch.object(T, "http_open", offline), mock.patch.object(G, "_get", offline),
                   mock.patch.object(QMessageBox, "exec", lambda box: setattr(
                       box, "_pick", next((b for b in box.buttons() if ANSWER and b.text() == ANSWER[0]), None))),
                   mock.patch.object(QMessageBox, "clickedButton", lambda box: getattr(box, "_pick", None)),
                   mock.patch.object(QMessageBox, "information", staticmethod(lambda *a, **k: SHOWN.append(a[2]))),
                   mock.patch.object(QMessageBox, "warning", staticmethod(lambda *a, **k: SHOWN.append(a[2]))),
                   mock.patch.object(QMessageBox, "question",
                                     staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)),
                   mock.patch("PySide6.QtWidgets.QMenu", TestMenu)]
        for p in patches:
            p.start()
            cls.addClassCleanup(p.stop)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "Games").mkdir()
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg"),
                                           "XDG_CACHE_HOME": str(self.tmp / "cache")})
        env.start()
        self.addCleanup(env.stop)
        fallback = mock.patch.object(T, "DATA_FALLBACK", False)
        fallback.start()
        self.addCleanup(fallback.stop)
        self.addCleanup(G.set_data_dirs)            # back to the throwaway folders after the test
        G.set_data_dirs()
        ANSWER.clear()
        SHOWN.clear()
        MENUS.clear()
        self.home = T.default_app_dirs()[0]

    def pump(self, seconds=0.3):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def window(self):
        out = sys.stdout
        w = G.MainWindow(QFont(self.head))
        w.restarted = False
        w.restart_app = lambda: setattr(w, "restarted", True)
        w.set_root(str(self.tmp / "Games"))

        def close():
            w.hide()
            for name in ("fetch_pool", "job_pool", "icon_pool"):
                getattr(w.worker, name).shutdown(wait=True, cancel_futures=True)
                setattr(w.worker, name, Ignore())     # timers firing later find nothing to start
            sys.stdout = out
            # Delete the window, or every later test's theme switch restyles all the windows
            # before it too (thousands of widgets each: minutes). deleteLater() alone waits for
            # an event loop, so the deletion is carried out here.
            w.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(close)
        self.pump(0.1)
        return w

    def restart(self):
        """What a restart does: read the folders again, open a new window."""
        G.set_data_dirs()
        return self.window()

    # ------------------------------------------------------------------ start-up
    def test_tabs_and_settings(self):
        w = self.window()
        self.assertEqual([w.tabs.tabText(i) for i in range(w.tabs.count())],
                         ["Emulators", "Launchers", "Tools", "Follow", "Settings"])
        labels = {lab.text() for lab in w.settings_page.findChildren(QLabel)}
        for section in ("DOWNLOAD LOCATION", "GITHUB API TOKEN", "BACKUP", "APP DATA", "ABOUT"):
            self.assertIn(section, labels)
        buttons = {b.text() for b in w.settings_page.findChildren(QPushButton)}
        self.assertIn("Create token", buttons)
        self.assertTrue(T.token_create_url().startswith("https://github.com/settings/personal-access-tokens/new?"))

    # ------------------------------------------------------------------ App data

    def test_new_version_notice(self):
        """The daily check finds a newer Emu Tracker: "New version" at the far left of the bottom
        bar (messages don't hide it), its notes on a click, still there after a restart, gone
        once you have that version."""
        mine = T.app_version()
        releases = [{"version": "99.0.0", "url": "https://example.invalid/v99.0.0", "date": "2099-01-01",
                     "notes": "- Something new"},
                    {"version": mine, "url": "", "date": "", "notes": "- What this one brought"}]
        notes = sys.modules["emutracker.app.notes"].AppNotesDialog
        shown = []
        # The start-up tip comes 0.4 s after the window opens: on a slow computer that's in the
        # middle of this test, and it would replace the message checked below.
        tip = mock.patch.object(G.MainWindow, "auto_check", lambda _w: None)
        tip.start()
        self.addCleanup(tip.stop)
        w = self.window()
        bar, btn = w.statusBar(), w.app_update_btn
        self.assertFalse(btn.isVisibleTo(w))
        w.on_app_update(releases, "")
        self.assertTrue(btn.isVisibleTo(w))
        self.assertIn("New version 99.0.0", btn.text())
        self.assertEqual(bar.row.indexOf(btn), 0)                 # far left
        bar.showMessage("Deleted 1 file", 5000)
        self.pump(0.05)
        self.assertTrue(btn.isVisibleTo(w))
        self.assertEqual(bar.currentMessage(), "Deleted 1 file")
        with mock.patch.object(notes, "exec", lambda d: shown.append(d.view.toPlainText())):
            btn.click()
            self.assertIn("Something new", shown[-1])
            self.assertNotIn("What this one brought", shown[-1])
            w.show_app_notes()                                    # Settings > About > Release notes
            self.assertIn("What this one brought", shown[-1])
        w = self.restart()                                        # remembered: checks run once a day
        self.assertTrue(w.app_update_btn.isVisibleTo(w))
        w.on_app_update([releases[1]], "")                        # updated: nothing newer
        self.assertFalse(w.app_update_btn.isVisibleTo(w))
        self.assertEqual(w.cfg["app_update"], [])
    def test_buttons_look_the_same_in_every_theme(self):
        from emutracker.app import theme as TH
        faces = {k: v for k, v in TH.build_theme(TH.SNES).items() if k.startswith("face_")}
        for key, (_name, base) in TH.THEMES.items():
            self.assertEqual({k: v for k, v in TH.build_theme(base).items() if k.startswith("face_")},
                             faces, key)
        self.assertEqual(faces["face_purple"], TH.SNES["purple"])
        w = self.window()
        page = w.pages["emulator"]
        by_text = {b.text(): b.property("face") for b in page.findChildren(QPushButton)}
        self.assertEqual(by_text["Update all"], "purple")
        self.assertEqual(by_text["Download all"], "green")
        self.assertEqual(by_text["Check for updates"], "blue")
        card = w.all_cards()[0]
        self.assertEqual((card.update_btn.text(), card.update_btn.property("face")), ("Update", "purple"))
        row = card.update_btn.parentWidget().layout()
        order = [row.indexOf(b) for b in (card.update_btn, card.channel, card.notes_btn, card.folder_btn,
                                          card.unfollow_btn)]
        self.assertEqual(order, sorted(order))
        w.switch_theme("xbox")
        self.addCleanup(lambda: (TH.apply_theme("snes"), self.app.setStyleSheet(TH.stylesheet(*TH.pick_font()))))
        self.assertIn(f"background: {faces['face_purple']}", self.app.styleSheet().split('[face="purple"]')[1][:80])

    def test_follow_tab_chips_take_the_new_theme(self):
        from emutracker.app import theme as TH
        w = self.window()
        page = w.follow_page
        w.worker.projects["emulator:dolphin"] = {"archived": True, "checked": time.time()}
        page.update_status("emulator:dolphin")

        def chip_style():
            t = page.tables["emulator"]
            row = next(r for r in range(t.rowCount()) if t.item(r, 0).data(Qt.UserRole) == "emulator:dolphin")
            labels = [lab for lab in t.cellWidget(row, 3).findChildren(QLabel) if lab.text() == "ARCHIVED"]
            return labels[0].styleSheet()
        old = TH.C["dpad"]
        self.assertIn(f"background:{old}", chip_style())
        w.switch_theme("xbox")
        self.addCleanup(lambda: (TH.apply_theme("snes"), self.app.setStyleSheet(TH.stylesheet(*TH.pick_font()))))
        self.assertNotEqual(TH.C["dpad"], old)
        self.assertIn(f"background:{TH.C['dpad']}", chip_style())

    def test_app_data_moves_and_comes_back(self):
        nas = self.tmp / "nas"
        w = self.window()
        w.set_token("github_pat_TEST")
        w.cfg["followed"] = ["emulator:dolphin"]
        w.cfg.save()
        w.change_data_location(str(nas), "computer", "computer")
        self.assertTrue(w.restarted)
        saved = json.loads((nas / "gui.json").read_text())
        self.assertEqual(saved["followed"], ["emulator:dolphin"])
        self.assertNotIn("token", saved)                        # the token stays on this computer
        self.assertIn("github_pat_TEST", (self.home / T.TOKEN_FILE).read_text())

        w = self.restart()
        self.assertEqual(G.CONFIG_FILE, nas / "gui.json")
        self.assertEqual(w.cfg["token"], "github_pat_TEST")      # found in this computer's file

        ANSWER[:] = ["Keep it on this computer"]                # the warning: say no
        w.change_data_location(str(nas), "data", "data")
        self.assertEqual(T.data_location()["token"], "computer")
        ANSWER[:] = ["Move it anyway"]
        w.change_data_location(str(nas), "data", "data")
        self.assertIn("github_pat_TEST", (nas / T.TOKEN_FILE).read_text())

        w = self.restart()
        ANSWER[:] = ["Replace them"]                            # this computer has old settings
        w.change_data_location("", "data", "data")
        self.assertEqual(T.data_location(), T.DATA_DEFAULTS)
        self.assertFalse((nas / T.TOKEN_FILE).exists())        # not left on the drive

    def test_missing_data_folder(self):
        T.save_data_location(self.tmp / "unplugged")
        ANSWER[:] = ["Quit"]
        self.assertFalse(G.check_data_folder())
        ANSWER[:] = ["Use this computer's settings"]
        self.assertTrue(G.check_data_folder())
        self.assertTrue(T.DATA_FALLBACK)
        self.assertEqual(G.CONFIG_DIR, self.home)

    # ------------------------------------------------------------------ Backup
    def test_export_and_import(self):
        w = self.window()
        w.set_token("github_pat_TEST")
        w.cfg["followed"] = ["emulator:mame"]
        backup = self.tmp / "backup.json"
        with mock.patch.object(G, "pick_json_file", lambda *a, **k: str(backup)):
            w.settings_page.export_token.setChecked(True)
            w.export_settings()
            data = json.loads(backup.read_text())
            self.assertEqual((data["app"], data["github_token"]), (G.APP_ID, "github_pat_TEST"))
            w.cfg["followed"] = []
            w.set_token("")
            w.import_settings()
        self.assertEqual(w.cfg["followed"], ["emulator:mame"])
        self.assertEqual(w.cfg["token"], "github_pat_TEST")

    def test_import_backup_from_before_the_rename(self):
        w = self.window()
        backup = self.tmp / "old.json"
        backup.write_text(json.dumps({"app": "emu-tracker", "format": 1,
                                      "settings": {"theme": "xbox"}}))
        with mock.patch.object(G, "pick_json_file", lambda *a, **k: str(backup)):
            w.import_settings()
        self.assertEqual(w.cfg["theme"], "xbox")

    def test_import_reaches_the_follow_tab(self):
        w = self.window()
        backup = self.tmp / "backup.json"
        backup.write_text(json.dumps({"app": G.APP_ID, "format": 1, "settings": {
            "followed": ["emulator:mame"], "show_oses": ["Linux"], "keep_archived": 9,
            "collection": "hoard_lite"}}))
        with mock.patch.object(G, "pick_json_file", lambda *a, **k: str(backup)):
            w.import_settings()
        self.assertEqual(w.emu_page.get_all.text(), "Hoard lite")       # the button says so too
        page = w.follow_page
        self.assertTrue(page.bar.isHidden())
        page.policy.setCurrentIndex(1)                       # one change, saved
        page.save()
        self.assertEqual((w.cfg["followed"], w.cfg["show_oses"], w.cfg["keep_archived"], w.cfg["old_versions"]),
                         (["emulator:mame"], ["Linux"], 9, "delete"))

    # ------------------------------------------------------------------ icons
    def test_icons_never_from_owner_pictures(self):
        tables = {**T.EMULATORS, **T.LAUNCHERS, **T.TOOLS}
        for key, cfg in tables.items():
            for url in G.Worker._icon_urls(cfg):
                if isinstance(url, str):
                    with self.subTest(key=key):
                        self.assertFalse(url.startswith("https://github.com/") and url.endswith(".png?size=96"))

    def test_own_icon(self):
        w = self.window()
        card = w.card("emulator:ruffle")
        card.icon_menu(QPoint(0, 0))
        self.assertEqual(MENUS[-1], ["Use my own icon..."])

        wide = QImage(300, 150, QImage.Format_ARGB32)
        wide.fill(QColor("blue"))
        wide.save(str(self.tmp / "wide.png"))
        ANSWER[:] = ["Choose image..."]
        with mock.patch.object(G, "pick_file", lambda *a, **k: str(self.tmp / "wide.png")):
            w.set_own_icon(card.entry)
        saved = QImage(str(G.own_icon_path(card.entry)))
        self.assertEqual((saved.width(), saved.height()), (256, 256))
        self.assertEqual(saved.pixelColor(5, 5).alpha(), 0)          # transparent edges
        self.assertTrue(card.real_icon)
        card.icon_menu(QPoint(0, 0))
        self.assertEqual(MENUS[-1], ["Use my own icon...", "Remove my own icon"])

        (self.tmp / "not-an-image.png").write_text("hello")
        with mock.patch.object(G, "pick_file", lambda *a, **k: str(self.tmp / "not-an-image.png")):
            w.set_own_icon(card.entry)
        self.assertTrue(any("Couldn't use" in s for s in SHOWN))
        self.assertEqual(QImage(str(G.own_icon_path(card.entry))).width(), 256)   # kept

        w.remove_own_icon(card.entry)
        self.assertFalse(G.own_icon_path(card.entry).exists())
        self.assertFalse(card.real_icon)

    # ------------------------------------------------------------------ a download
    def test_download_with_a_faked_file(self):
        w = self.window()
        entry = w.card("emulator:gearboy").entry
        data = small_zip()
        rel = T.Release("9.9.9", "test-key", [T.Asset("gearboy-9.9.9-windows-x64.zip",
                                                       "https://example.org/gearboy.zip", "Windows",
                                                       len(data))], date="2026-12-01")
        w.store.put(entry.id, False, rel, "")

        def fake_download(asset, dest_dir, progress):
            part = Path(dest_dir) / (asset.name + ".part")
            part.parent.mkdir(parents=True, exist_ok=True)
            part.write_bytes(data)
            return part, hashlib.sha256(data).hexdigest()

        states = []
        w.bridge.job_state.connect(lambda _job, state, _detail: states.append(state))
        with mock.patch.object(T, "download_part", fake_download):
            w.worker.enqueue(entry, False, {"gearboy-9.9.9-windows-x64.zip"}, "test")
            deadline = time.time() + 20
            while time.time() < deadline and not set(states) - {"queued", "running"}:
                self.pump(0.1)
        self.assertNotIn("failed", states, states)
        files = list(entry.base(w.cfg.root).rglob("gearboy-9.9.9-windows-x64.zip"))
        self.assertEqual(len(files), 1, states)
        self.assertEqual(files[0].parent.name, "Windows")
        manifest = json.loads((entry.folder(w.cfg.root) / "manifest.json").read_text())
        self.assertIn("9.9.9", json.dumps(manifest))

    def test_a_failed_check_keeps_the_release_found_before(self):
        w = self.window()
        card = w.card("emulator:gearboy")
        rel = T.Release("9.9.9", "k", [T.Asset("gearboy-9.9.9-windows-x64.zip", "https://example.org/g.zip",
                                               "Windows", 5)])
        w.store.put(card.entry.id, False, rel, "")
        w.worker.fetch_now(card.entry, False)                    # offline
        cached = w.store.get(card.entry.id, False)
        self.assertEqual(cached["rel"].version, "9.9.9")
        self.assertTrue(cached["error"])
        w.worker.fetching.clear()
        card.toggle()
        self.assertTrue(any("The last check failed" in lab.text() for lab in card.body.findChildren(QLabel)))
        w.store.put(card.entry.id, False, None, "No longer available: gone")      # not a failure
        self.assertIsNone(w.store.get(card.entry.id, False)["rel"])

    def test_a_release_read_in_part_is_known_after_a_restart(self):
        w = self.window()
        entry = w.card("emulator:rpcs3").entry
        arm = T.Asset("emu-linux-aarch64.AppImage", "https://example.org/a", "Linux", 5)
        cfg = {"show_oses": ["Linux"], "cpu": ["x64"]}
        with mock.patch.dict(T.SETTINGS):
            for partial, names in ((True, set()), (False, {arm.name})):
                w.store.put(entry.id, False, T.Release("1", "k", [arm], partial=partial), "")
                rel = type(w.store)().get(entry.id, False)["rel"]      # read from disk again
                self.assertEqual(rel.partial, partial)
                self.assertEqual(G.wanted_names(rel, cfg), names)      # no ARM build in its place

    def test_pause_too_late_is_a_finished_download(self):
        w = self.window()
        entry = w.card("emulator:gearboy").entry
        rel = T.Release("9.9.9", "k", [T.Asset("g-windows-x64.zip", "https://example.org/g.zip", "Windows", 5)])
        w.store.put(entry.id, False, rel, "")
        states = []
        w.bridge.job_state.connect(lambda _job, state, _detail: states.append(state))

        def process(*_a, **_k):
            w.worker.stop(1, "pause")
            return "updated"
        with mock.patch.object(T, "process", process):
            w.worker.enqueue(entry, False, {"g-windows-x64.zip"}, "test")
            deadline = time.time() + 10
            while time.time() < deadline and not set(states) - {"queued", "running"}:
                self.pump(0.05)
        self.assertEqual(states[-1], "updated")

    def test_moving_the_emulators_folder(self):
        w = self.window()
        old = w.cfg.root
        (old / "Dolphin").mkdir(parents=True)
        (old / "Dolphin" / "x").write_text("x")
        with T.COLLECTION_LOCK.hold(old):
            pass                                          # leaves its lock file behind
        SHOWN.clear()
        w.set_own_folder("emulator", str(self.tmp / "New"))
        self.assertTrue(w._moving)
        with mock.patch.object(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.No)):
            ev = mock.Mock()
            w.closeEvent(ev)                              # asks first; No: stays open
        ev.ignore.assert_called_once()
        deadline = time.time() + 10
        while time.time() < deadline and w._moving:
            self.pump(0.05)
        self.assertFalse(w._moving)
        self.assertEqual(SHOWN, [])                       # nothing to complain about
        self.assertTrue((self.tmp / "New" / "Dolphin" / "x").exists())
        self.assertLessEqual({p.name for p in old.iterdir()} if old.exists() else set(),
                             {T.LOCK_FILE, T.LOG_FILE})   # (the old log stays, on purpose)

    def test_nothing_queued_for_retired_entries(self):
        w = self.window()
        card = w.card("emulator:gearboy")
        queued = []
        with mock.patch.dict(card.entry.cfg, {"retired": "gone"}), \
                mock.patch.object(w.worker, "enqueue", lambda *a, **k: queued.append(a)), \
                mock.patch.object(G, "channel_records", lambda *a: {"Windows/g.zip": {"key": "k"}}):
            w.queue_update([card.entry])
            w.download_all([card.entry])
        self.assertEqual(queued, [])

    # -- the Files window: what's on disk, deleting files --
    def files_window(self):
        w = self.window()
        card = w.card("emulator:gearboy")
        folder = card.entry.folder(w.cfg.root)
        arch = folder / "Windows" / "_archive"
        arch.mkdir(parents=True)
        (folder / "Windows" / "gearboy-3.7.zip").write_bytes(b"c" * 10)
        (arch / "3.6__gearboy-3.6.zip").write_bytes(b"o" * 20)
        T.write_sums(arch, {"3.6__gearboy-3.6.zip": "a" * 64})
        T.save_manifest(folder, {"stable": {"version": "3.7", "key": "k", "files": {
            "Windows/gearboy-3.7.zip": {"key": "k", "version": "3.7", "sha256": "b" * 64}}}})
        card.refresh()
        asked = []
        real_exec = QMessageBox.exec

        def exec_(box):
            asked.append((box.text(), box.informativeText(), [b.text() for b in box.buttons()]))
            return real_exec(box)
        patch = mock.patch.object(QMessageBox, "exec", exec_)
        patch.start()
        self.addCleanup(patch.stop)
        dlg = G.FilesDialog(w, card.entry)
        self.addCleanup(dlg.close)
        dlg.show()
        self.pump(0.1)
        return w, card, folder, dlg, asked

    def test_files_window(self):
        w, card, folder, dlg, _asked = self.files_window()
        row = card.notes_btn.parentWidget().layout()
        order = [row.indexOf(b) for b in (card.notes_btn, card.files_btn, card.folder_btn, card.unfollow_btn)]
        self.assertEqual(order, sorted(order))
        texts = [lab.text() for lab in dlg.findChildren(QLabel)]
        self.assertIn("CURRENT VERSION · 3.7", texts)
        self.assertIn("OLDER VERSIONS (_ARCHIVE)", texts)
        self.assertIn("Windows/gearboy-3.6.zip", texts)
        self.assertEqual(set(dlg.rows), {"Windows/gearboy-3.7.zip", "Windows/_archive/3.6__gearboy-3.6.zip"})
        self.assertTrue(dlg.delete_all_btn.isEnabled())
        dlg.grab().save(str(self.tmp / "files.png"))

    def test_delete_one_file(self):
        w, card, folder, dlg, asked = self.files_window()
        ANSWER[:] = ["Cancel"]
        dlg.rows["Windows/_archive/3.6__gearboy-3.6.zip"][1].click()
        self.assertTrue((folder / "Windows" / "_archive" / "3.6__gearboy-3.6.zip").exists())
        self.assertEqual(asked[-1][0], "Delete gearboy-3.6.zip?")
        self.assertIn("An older version of Gearboy (3.6, in Windows/_archive), 20.0 B", asked[-1][1])
        self.assertEqual(sorted(asked[-1][2]), ["Cancel", "Delete"])     # in the desktop's order
        ANSWER[:] = ["Delete"]
        dlg.rows["Windows/_archive/3.6__gearboy-3.6.zip"][1].click()
        self.assertFalse((folder / "Windows" / "_archive").exists())
        self.assertEqual(set(dlg.rows), {"Windows/gearboy-3.7.zip"})            # the window was redrawn
        # a current file: also out of the manifest; Normal collection = it stays deleted
        dlg.rows["Windows/gearboy-3.7.zip"][1].click()
        self.assertIn("Your collection is Normal, so it stays deleted", asked[-1][1])
        self.assertEqual(T.stored_files(folder).files, [])
        self.assertFalse(dlg.delete_all_btn.isEnabled())

    def test_delete_all_files(self):
        w, card, folder, dlg, asked = self.files_window()
        ANSWER[:] = ["Cancel"]
        dlg.delete_all_btn.click()
        text, info, buttons = asked[-1]
        self.assertEqual(text, "Delete all Gearboy files?")
        self.assertIn("Current version 3.7: 1 file(s), 10.0 B", info)
        self.assertIn("Older versions 3.6: 1 file(s), 20.0 B", info)
        self.assertIn("freeing 30.0 B", info)
        self.assertEqual(sorted(buttons), ["Cancel", "Delete and unfollow", "Delete files"])
        self.assertTrue(folder.exists())
        w.cfg["collection"] = "hoard_lite"
        ANSWER[:] = ["Delete and unfollow"]
        dlg.delete_all_btn.click()
        self.assertIn("data hoard, so Download all and Update all bring them back", asked[-1][1])
        self.assertFalse(folder.exists())
        self.assertNotIn("emulator:gearboy", w.cfg["followed"])
        self.assertFalse(card.isVisibleTo(w.pages["emulator"]))

    def test_delete_counts_what_went_before_an_error(self):
        w, card, folder, dlg, asked = self.files_window()
        real = T.delete_file

        def second_fails(root, f, path):
            if "_archive" in path:
                raise PermissionError(13, "Permission denied")
            return real(root, f, path)
        with mock.patch.object(T, "delete_file", second_fails):
            w.delete_files(card.entry, ["Windows/gearboy-3.7.zip", "Windows/_archive/3.6__gearboy-3.6.zip"])
        self.assertIn("Deleted 1 file(s) of Gearboy", w.statusBar().currentMessage())

    def test_no_deleting_while_downloading(self):
        w, card, folder, dlg, asked = self.files_window()
        with mock.patch.object(type(w), "downloading", lambda self, entry: True):
            ANSWER[:] = ["Delete files"]
            dlg.delete_all_btn.click()
        self.assertIn("Gearboy is downloading", SHOWN[-1])
        self.assertTrue((folder / "Windows" / "gearboy-3.7.zip").exists())

    # -- the Follow tab --
    def follow_row(self, page, eid):
        for kind, t in page.tables.items():
            for r in range(t.rowCount()):
                if t.item(r, 0).data(Qt.UserRole) == eid:
                    return t, r
        raise AssertionError(f"{eid} not on the Follow tab")

    def test_first_start_follows_what_was_not_hidden(self):
        w = self.window()
        w.cfg["followed"] = None
        w.cfg["hidden"] = ["emulator:gearboy"]
        w.start_following()
        self.assertNotIn("emulator:gearboy", w.cfg["followed"])
        self.assertIn("emulator:pcsx2", w.cfg["followed"])
        self.assertFalse(w.card("emulator:gearboy").followed)

    def test_saved_linux_types(self):
        """Settings from before Arch packages (1.10.0): every type ticked gets them too; a
        choice saved by this version with them left out stays that way."""
        before = ["appimage", "deb", "rpm", "flatpak", "archive"]
        G.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        G.CONFIG_FILE.write_text(json.dumps({"formats": before}))
        self.assertEqual(G.Config()["formats"], T.LINUX_FORMATS)
        G.CONFIG_FILE.write_text(json.dumps({"formats": ["appimage"]}))
        self.assertEqual(G.Config()["formats"], ["appimage"])
        G.CONFIG_FILE.write_text(json.dumps({"formats": before, "formats_known": T.LINUX_FORMATS}))
        self.assertEqual(G.Config()["formats"], before)
        w = self.window()
        box = w.follow_page.format_boxes["arch"]
        self.assertEqual(box.text(), "Arch packages")
        self.assertFalse(box.isChecked())

    def test_follow_tab(self):
        w = self.window()
        page = w.follow_page
        self.assertTrue(page.bar.isHidden())
        labels = {lab.text() for lab in page.findChildren(QLabel)}
        for box in ("SYSTEMS TO DOWNLOAD FOR", "LINUX FORMATS", "CPU TYPES", "COLLECTION"):
            self.assertIn(box, labels)
        settings = {lab.text() for lab in w.settings_page.findChildren(QLabel)}
        self.assertNotIn("OLD VERSIONS", settings)                 # moved to the Follow tab
        w.tabs.setCurrentWidget(page)
        self.pump(0.05)
        # untick Gearboy, pick PCSX2's nightly builds, untick ARM 32-bit: nothing changes until Save
        t, r = self.follow_row(page, "emulator:gearboy")
        t.item(r, 0).setCheckState(Qt.Unchecked)
        t2, r2 = self.follow_row(page, "emulator:pcsx2")
        t2.cellWidget(r2, 4).setCurrentIndex(1)
        page.cpu_boxes["arm32"].setChecked(False)
        self.assertFalse(page.bar.isHidden())
        self.assertIn("emulator:gearboy", w.cfg["followed"])
        page.save()
        self.assertTrue(page.bar.isHidden())
        self.assertNotIn("emulator:gearboy", w.cfg["followed"])
        self.assertEqual(w.cfg["channels"]["emulator:pcsx2"], "nightly")
        self.assertEqual(w.card("emulator:pcsx2").channel.currentIndex(), 1)
        self.assertNotIn("arm32", w.cfg["cpu"])
        self.assertEqual(T.SETTINGS["cpu"], w.cfg["cpu"])
        self.assertFalse(w.card("emulator:gearboy").isVisibleTo(w.emu_page))
        self.assertNotIn(w.card("emulator:gearboy").entry, w.emu_page.entries())   # Update all skips it
        # Discard changes puts the saved choices back
        t, r = self.follow_row(page, "emulator:gearboy")
        t.item(r, 0).setCheckState(Qt.Checked)
        self.assertFalse(page.bar.isHidden())
        page.discard_btn.click()
        self.assertTrue(page.bar.isHidden())
        self.assertEqual(t.item(r, 0).checkState(), Qt.Unchecked)
        # no system ticked: not saved
        for cb in page.os_boxes.values():
            cb.setChecked(False)
        with mock.patch.object(QMessageBox, "warning", staticmethod(lambda *a, **k: SHOWN.append(a[2]))):
            page.save()
        self.assertIn("Tick at least one system", SHOWN[-1])
        self.assertTrue(w.cfg["show_oses"])

    def test_follow_tab_status_after_a_check(self):
        w = self.window()
        page = w.follow_page
        t, r = self.follow_row(page, "emulator:gearboy")
        self.assertEqual(t.cellWidget(r, 3).text(), "–")              # not checked yet
        w.store.put("emulator:gearboy", False, T.Release("3.7", "k", [], date="2026-12-01"), "")
        w.on_release("emulator:gearboy", False)
        labels = [lab.text() for lab in t.cellWidget(r, 3).findChildren(QLabel)]
        self.assertEqual(labels, ["ACTIVE"])

    def test_unfollow_from_a_card(self):
        w = self.window()
        page = w.follow_page
        card = w.card("emulator:gearboy")
        page.cpu_boxes["x86"].setChecked(False)              # a change waiting to be saved
        card.unfollow_btn.click()
        self.assertNotIn("emulator:gearboy", w.cfg["followed"])
        self.assertFalse(card.isVisibleTo(w.emu_page))
        t, r = self.follow_row(page, "emulator:gearboy")
        self.assertEqual(t.item(r, 0).checkState(), Qt.Unchecked)
        self.assertFalse(page.bar.isHidden())                 # the CPU change is still waiting
        self.assertIn("x86", w.cfg["cpu"])

    def test_channel_from_a_card_survives_the_follow_tabs_save(self):
        w = self.window()
        page = w.follow_page
        page.cpu_boxes["x86"].setChecked(False)              # a change waiting to be saved
        w.card("emulator:pcsx2").channel.setCurrentIndex(1)
        t, r = self.follow_row(page, "emulator:pcsx2")
        self.assertEqual(t.cellWidget(r, 4).currentIndex(), 1)
        self.assertFalse(page.cpu_boxes["x86"].isChecked())
        page.save()
        self.assertEqual(w.cfg["channels"]["emulator:pcsx2"], "nightly")
        self.assertNotIn("x86", w.cfg["cpu"])

    def test_update_never_changes_the_cpu_type(self):
        entry = G.Entry("emulator", "demo", {"name": "Demo", "source": "github", "repo": "a/b"})

        def update(have, *new):
            rel = T.Release("2", "k2", [T.Asset(n, "https://example.org/" + n, T.detect_os(n), sig=n) for n in new])
            os_name = T.detect_os(have)
            return G.outdated_names(entry, rel, {f"{os_name}/{have}": {"key": "k1", "os": os_name}}, False)
        x64, arm64 = "emu-2-linux-x86_64.AppImage", "emu-2-linux-aarch64.AppImage"
        self.assertEqual(update("emu-1-linux-x86_64.AppImage", arm64), set())
        self.assertEqual(update("emu-1-linux-x86_64.AppImage", arm64, x64), {x64})
        self.assertEqual(update("emu-1-linux.AppImage", x64), {x64})            # the name didn't say
        self.assertEqual(update("emu-1-macos-x64.dmg", "emu-2-macos-universal.dmg"),
                         {"emu-2-macos-universal.dmg"})

    def test_nothing_followed(self):
        w = self.window()
        w.cfg["followed"] = []
        tools = w.pages["tool"]
        tools.apply_filter()
        self.assertFalse(tools.empty.isHidden())
        self.assertTrue(tools.scroll.isHidden())
        buttons = tools.empty.findChildren(QPushButton)
        buttons[0].click()
        self.assertIs(w.tabs.currentWidget(), w.follow_page)
        self.assertEqual(w.follow_page.kind, "tool")

    def test_download_all_uses_the_follow_choices(self):
        cfg = {"show_oses": ["Linux", "Windows"], "formats": ["appimage"], "cpu": ["x64"]}
        names = ["emu-linux-x86_64.AppImage", "emu-linux-aarch64.AppImage", "emu_amd64.deb",
                 "emu-windows-x64.zip", "emu-windows-arm64.zip", "emu-macos.dmg", "emu-src.tar.gz"]
        rel = T.Release("1", "k", [T.Asset(n, "https://example.org/" + n, T.detect_os(n) or "Other", 1,
                                           extra=T.extra_category(n) or "") for n in names])
        got = G.wanted_names(rel, cfg)
        self.assertEqual(got, {"emu-linux-x86_64.AppImage", "emu-windows-x64.zip"})

    # -- + Custom: project links and direct links, checked before adding --
    def custom_window(self, name="Berg"):
        dlg = G.CustomDialog(None, "emulator")
        self.addCleanup(dlg.close)
        dlg.show()
        dlg.name.setText(name)
        return dlg

    def wait_for_check(self, dlg):
        end = time.time() + 5
        while dlg.pending and time.time() < end:
            self.pump(0.05)
        self.assertIsNone(dlg.pending, "the check didn't finish")
        self.pump(0.05)

    def test_custom_window_project_link(self):
        dlg = self.custom_window()
        self.assertEqual(dlg.gh.text(), "Project link")
        dlg.repo.setText("https://codeberg.org/someone/berg/releases")
        rel = T.Release("v2.0", "k", [T.Asset("berg-win64.zip", "u", "Windows")])
        with mock.patch.object(T, "fetch_release", return_value=rel) as fetched:
            dlg.validate()
            self.assertFalse(dlg.add_button.isEnabled())       # no second Add while checking
            self.wait_for_check(dlg)
        self.assertEqual(fetched.call_args[0][0]["source"], "forgejo")
        self.assertEqual(dlg.result_cfg, {"name": "Berg", "source": "forgejo", "host": "https://codeberg.org",
                                          "repo": "someone/berg", "systems": []})

    def test_custom_window_project_problems(self):
        dlg = self.custom_window()
        cases = [
            (("file", "https://x.org/berg.zip"), None, "link to a file"),
            (ValueError("https://x.org/page is a web page, not a download"), None, "web page"),
            (("project", {"source": "github", "repo": "o/r"}), OSError("HTTP Error 404"), "Couldn't read the releases"),
            (("project", {"source": "github", "repo": "o/r"}), T.Release("v1", "k", []), "no files"),
        ]
        for n, (identified, release, said) in enumerate(cases):
            with self.subTest(said=said):
                dlg.repo.setText(f"https://x.org/whatever{n}")     # a new link: checked afresh
                ident = mock.patch.object(T, "identify_link", **(
                    {"side_effect": identified} if isinstance(identified, Exception) else {"return_value": identified}))
                fetch = mock.patch.object(T, "fetch_release", **(
                    {"side_effect": release} if isinstance(release, Exception) else {"return_value": release}))
                with ident, fetch:
                    dlg.validate()
                    self.wait_for_check(dlg)
                self.assertIn(said, dlg.error.text())
                self.assertIsNone(dlg.result_cfg)
                self.assertTrue(dlg.isVisible())
                self.assertTrue(dlg.add_button.isEnabled())

    def test_custom_window_add_anyway(self):
        # recognised, but its releases can't be read now (offline, GitHub's limit): Add again adds it
        dlg = self.custom_window()
        dlg.repo.setText("https://github.com/o/r")
        with mock.patch.object(T, "fetch_release", side_effect=OSError("HTTP Error 403: rate limit")):
            dlg.validate()
            self.wait_for_check(dlg)
        self.assertIn("Press Add again", dlg.error.text())
        self.assertIsNone(dlg.result_cfg)
        dlg.repo.setText("https://github.com/o/other")         # a different link: checked again
        with mock.patch.object(T, "fetch_release", side_effect=OSError("HTTP Error 403")):
            dlg.validate()
            self.wait_for_check(dlg)
        self.assertIsNone(dlg.result_cfg)
        dlg.validate()                                          # same link, Add again
        self.assertEqual(dlg.result_cfg, {"name": "Berg", "source": "github", "repo": "o/other", "systems": []})

    def test_custom_window_direct_links(self):
        from PySide6.QtWidgets import QTableWidgetItem
        dlg = self.custom_window("Zip Emu")
        dlg.links.setChecked(True)
        dlg.table.setItem(0, 0, QTableWidgetItem("https://example.org/files/zipemu-win64.zip"))
        dlg.version.setText("1.0")
        with mock.patch.object(T, "identify_link", lambda url, ask=True: ("file", url)):
            dlg.validate()
            self.wait_for_check(dlg)
        self.assertEqual(dlg.result_cfg, {"name": "Zip Emu", "source": "static", "systems": [], "version": "1.0",
                                          "urls": [{"url": "https://example.org/files/zipemu-win64.zip",
                                                    "os": "Windows"}]})

    def test_custom_window_direct_link_problems(self):
        from PySide6.QtWidgets import QTableWidgetItem
        dlg = self.custom_window()
        dlg.links.setChecked(True)
        cases = [("https://codeberg.org/o/r", ("project", {"source": "forgejo"}), "project page"),
                 ("https://example.org/page", ValueError("https://example.org/page is a web page"), "web page"),
                 ("https://example.org/get/latest", ("file", "https://example.org/get/latest"), "which OS"),
                 ("ftp://example.org/x.zip", ("file", "x"), "Not a web link")]
        for url, identified, said in cases:
            with self.subTest(url=url):
                dlg.table.setItem(0, 0, QTableWidgetItem(url))
                with mock.patch.object(T, "identify_link", **(
                        {"side_effect": identified} if isinstance(identified, Exception) else {"return_value": identified})):
                    dlg.validate()
                    self.wait_for_check(dlg)
                self.assertIn(said, dlg.error.text())
                self.assertIsNone(dlg.result_cfg)
        dlg.table.setItem(0, 0, QTableWidgetItem(""))
        dlg.validate()
        self.assertIn("at least one", dlg.error.text())
        self.assertIsNone(dlg.pending)


if __name__ == "__main__":
    unittest.main()
