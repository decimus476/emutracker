# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""MainWindow, the start-up checks and main()."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QMainWindow, QMessageBox, QPushButton,
                               QSplitter, QTabWidget, QVBoxLayout, QWidget)

HERE = Path(__file__).resolve().parent.parent  # src/emutracker
PROJECT = HERE.parent.parent                    # the folder with emutracker_gui.py and assets/
from .. import __version__  # noqa: E402
from .. import tracker as T  # noqa: E402

from . import base as _base  # noqa: E402  (used while this module loads)


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
class MainWindow(QMainWindow):
    """The app's window: banner, the Emulators / Launchers / Tools / Settings tabs and
    the bottom panel.
    It owns the settings (cfg), the release cache (store) and the background Worker, and holds
    the actions the pages call: downloads, updates, settings changes, import / export..."""
    def __init__(self, head_font):
        super().__init__()
        self.setWindowTitle(_base.APP_NAME)
        self.resize(1180, 860)
        self.cfg = _config.Config()
        self.store = _store.ReleaseStore()
        self.bridge = _bridge.Bridge()
        self.worker = _worker.Worker(self.cfg, self.store, self.bridge)
        self.custom = {}
        self._log_root = None
        self._health = {}
        self._moving = 0                     # folders being moved (Settings > Download location)

        sys.stdout = _bridge.GuiStream(self.bridge, sys.__stdout__)
        # connected before the lists are built: icon downloads they start can finish before
        # this constructor does (the signal is queued and handled once the window runs)
        self.bridge.icon_ready.connect(self.on_icon)
        self.load_cached_definitions()
        self.sync_token_file()
        self.apply_backend()

        central = QWidget()
        central.setObjectName("page")
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.banner = _theme.Banner(head_font, self.cfg.get("show_trivia", True))
        v.addWidget(self.banner)
        split = QSplitter(Qt.Vertical)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(False)
        emus = [_entry.Entry("emulator", k, c) for k, c in T.EMULATORS.items()]
        emus.sort(key=lambda e: (bool(e.cfg.get("custom")), e.name.lower()))
        self.emu_page = _listpage.ListPage(self, "emulator", emus)
        self.tabs.addTab(self.emu_page, "Emulators")
        # one page per kind: emulators, then launchers and tools (T.SIDE_LISTS)
        self.pages = {"emulator": self.emu_page}
        for kind, side in T.SIDE_LISTS.items():
            self.pages[kind] = _listpage.ListPage(self, kind, [_entry.Entry(kind, k, c) for k, c in side["table"].items()])
            self.tabs.addTab(self.pages[kind], side["title"])
        self.follow_page = None                  # built once the custom entries are loaded
        self.settings_page = _settings.SettingsPage(self)
        self.tabs.addTab(self.settings_page, "Settings")
        wrap = QWidget()
        wrap.setObjectName("page")
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(10, 10, 10, 0)
        wl.addWidget(self.tabs)
        self.bottom = _panel.BottomPanel(self.job_action)
        bwrap = QWidget()
        bwrap.setObjectName("page")
        bl = QVBoxLayout(bwrap)
        bl.setContentsMargins(10, 4, 10, 8)
        bl.addWidget(self.bottom)
        split.addWidget(wrap)
        split.addWidget(bwrap)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([620, 220])
        v.addWidget(split, 1)
        self.setCentralWidget(central)

        b = self.bridge
        b.log.connect(self.bottom.log.appendPlainText)
        b.release_ready.connect(self.on_release)
        b.job_state.connect(self.bottom.job_state)
        b.file_start.connect(lambda j, *a: self._job_call(j, "file_start", *a))
        b.file_update.connect(lambda j, *a: self._job_call(j, "file_update", *a))
        b.file_status.connect(lambda j, *a: self._job_call(j, "file_status", *a))
        b.file_finish.connect(lambda j, *a: self._job_call(j, "file_finish", *a))
        b.entry_changed.connect(self.on_entry_changed)
        b.usage_ready.connect(self.on_usage)
        b.trim_done.connect(self.on_trim_done)
        b.move_done.connect(self.on_move_done)
        self.usage = {}
        b.verify_done.connect(self.on_verify_done)
        b.token_checked.connect(lambda ok, msg: self.settings_page.token_result(ok, msg))
        b.app_update.connect(self.on_app_update)
        b.definitions.connect(self.on_definitions)

        self.setStatusBar(_theme.StatusBar())
        self.app_update_btn = _theme.face(QPushButton(""), "purple")
        self.app_update_btn.setToolTip("What's new, and the download page")
        self.app_update_btn.hide()
        self.statusBar().add_notice(self.app_update_btn)          # far left; messages don't hide it
        self._manual_check = False
        self._want_notes = False            # the Settings button asked for this version's notes
        self._app_releases = None           # the app's releases, once fetched this session
        self.app_update_btn.clicked.connect(self.show_new_versions)
        self.show_app_update()              # found by an earlier check (the check runs once a day)

        self.reload_custom()
        self.start_following()
        self.follow_page = _followpage.FollowPage(self)
        self.tabs.insertTab(self.tabs.indexOf(self.settings_page), self.follow_page, "Follow")
        self.update_status()
        QTimer.singleShot(400, self.auto_check)
        QTimer.singleShot(800, lambda: self.worker.measure([c.entry for c in self.all_cards()]))
        QTimer.singleShot(1500, self.check_remote)

    # -- helpers --
    def _job_call(self, job_id, method, *args):
        row = self.bottom.jobs.get(job_id)
        if row is not None and (method == "file_start" or args[0] in row.files):
            getattr(row, method)(*args)

    def all_cards(self):
        return [c for page in self.pages.values() for c in page.cards.values()]

    def followed_cards(self):
        return [c for c in self.all_cards() if c.followed]

    # -- following (the Follow tab) --
    @property
    def followed(self):
        """The ids of the entries you follow. Before start_following has run: everything."""
        f = self.cfg.get("followed")
        return set(f) if f is not None else {c.entry.id for c in self.all_cards()}

    def start_following(self):
        """First start with a Follow tab (1.9.0): follow everything you hadn't hidden, so the
        tabs show what they showed before."""
        if self.cfg.get("followed") is None:
            hidden = set(self.cfg.get("hidden") or [])
            self.cfg["followed"] = sorted(c.entry.id for c in self.all_cards() if c.entry.id not in hidden)
            self.cfg.save()
        for page in self.pages.values():
            page.apply_filter()

    def show_follow(self, kind="emulator"):
        """Open the Follow tab at a kind's list."""
        self.tabs.setCurrentWidget(self.follow_page)
        i = list(_followpage.KIND_TITLES).index(kind)
        self.follow_page.kind_btns.button(i).setChecked(True)
        self.follow_page.show_kind(i)

    def set_followed(self, entry, on):
        """Follow or unfollow one entry now (a card's Unfollow, Delete and unfollow, an entry you
        just added)."""
        ids = set(self.followed)
        if (entry.id in ids) == on:
            return
        ids = ids | {entry.id} if on else ids - {entry.id}
        self.cfg["followed"] = sorted(ids)
        self.cfg.save()
        page = self.page_of(entry.id)
        card = page.cards.get(entry.id)
        if card:
            card.refresh()
        page.apply_filter()
        if self.follow_page:
            self.follow_page.set_followed(entry.id, on)
        if on and card:
            for ch in card.channels:
                self.worker.fetch(entry, ch)
        else:
            self.statusBar().showMessage(f"Stopped following {entry.name}. Follow it again on the Follow tab.", 8000)

    def apply_follow(self, values):
        """The Follow tab's Save: the entries you follow, their channels, the systems, Linux
        types and CPU types to download, the collection and old versions."""
        before = self.followed
        cfg = self.cfg
        cfg["followed"] = sorted(values["follow"])
        for eid, mode in values["follow"].items():
            if mode == "stable":
                cfg["channels"].pop(eid, None)
            else:
                cfg["channels"][eid] = mode
        for key in ("show_oses", "formats", "cpu", "collection", "keep_archived", "old_versions"):
            cfg[key] = values[key]
        cfg.save()
        self.apply_backend()
        self.mirror_selection(keep_archived=int(values["keep_archived"]))
        for page in self.pages.values():
            page.update_collection()
            for c in page.cards.values():
                c.sync_channel()
                c.refresh()
            page.apply_filter()
        new = [c for c in self.followed_cards() if c.entry.id not in before]
        for c in new:                               # newly followed: look for its latest release
            for ch in c.channels:
                self.worker.fetch(c.entry, ch)
        self.worker.measure([c.entry for c in new])

    def card(self, eid):
        return self.page_of(eid).cards.get(eid)

    def page_of(self, eid):
        """The page an entry is on, from its id ("<kind>:<key>")."""
        return self.pages.get(eid.split(":", 1)[0], self.emu_page)

    def channels_of(self, entry):
        """The channels you follow for an entry: [False], [True] or [False, True]."""
        c = self.card(entry.id)
        return c.channels if c else [False]

    def nightly_of(self, entry):
        c = self.card(entry.id)
        return c.nightly if c else False

    def health(self, entry, nightly):
        st = self._health.get(T.status_key(entry.cfg, nightly))
        if st and st.get("fails", 0) >= T.FAIL_ALERT:
            return (f"This source failed {st['fails']} checks in a row since {st.get('since', '?')[:10]}"
                    + (f"; last worked {st['last_ok'][:10]}" if st.get("last_ok") else "")
                    + f".\nLast error: {st.get('error', '?')}")
        return ""

    def reload_health(self):
        self._health = T.load_status(self.cfg.root) if self.cfg.root else {}

    # -- settings --
    def sync_token_file(self):
        """The token is shared with the command line through T.token_file() (in the settings
        folder, never the download folder). A token put there - e.g. by the command line -
        wins; otherwise the app's own token is written there."""
        try:
            tok = T._read_token_file(T.token_file())
            if tok and tok != self.cfg["token"]:
                self.cfg["token"] = tok
                self.cfg.save()
            elif self.cfg["token"] and not tok:
                T.save_github_token(self.cfg["token"])
        except OSError as e:
            print(f"!! couldn't update {T.token_file()}: {e}")

    def apply_backend(self):
        """Pass the app's settings on to tracker (SETTINGS, the download folder's
        selection.json, the log file and the GitHub token), after any change."""
        cfg = self.cfg
        chosen = cfg.chosen
        if chosen and chosen.name == T.EMULATORS_DIR and T.is_emulators_folder(chosen):
            # Chosen before 1.3.0, when you picked the emulators folder itself. From now on the
            # setting is the folder above it, which holds emulators/, launchers/, tools/.
            cfg["root"] = str(chosen.parent)
            cfg.save()
            if hasattr(self, "settings_page"):
                self.settings_page.root_edit.setText(cfg["root"])
        # the main folder, and any folders of their own (Settings > Download location)
        T.FOLDERS.clear()
        if chosen:
            T.set_folders(cfg.chosen, {kind: cfg.get(key, "") for kind, key in T.FOLDER_SETTINGS.items()})
        root = cfg.root
        T.SETTINGS.update(cpu=list(T.CPU_TYPES), unpack=False, extras=[], retroarch_cores=False, layout="by_os")
        if root:
            sel = T.load_selection(root)
            if sel:
                T.SETTINGS.update(cpu=sel["cpu"], unpack=sel["unpack"], extras=sel["extras"],
                                  retroarch_cores=sel["retroarch_cores"], layout=sel["layout"])
            if self._log_root != root:
                try:
                    T.setup_log(root)
                    moved = T.upgrade_layout(root)        # older layouts: launchers, rom-tools/
                    self._log_root = root
                    if moved:                       # once the window is up (also in the Activity log)
                        QTimer.singleShot(0, lambda m=moved: QMessageBox.information(self, _base.APP_NAME, m))
                except OSError as e:
                    print(f"!! can't use {root}: {e}")
        T.SETTINGS["cpu"] = list(cfg.get("cpu") or T.CPU_TYPES)       # the Follow tab's CPU types
        if cfg.get("unpack") is not None:
            T.SETTINGS["unpack"] = bool(cfg["unpack"])
        T.SETTINGS["hoard"] = cfg.get("collection", "normal") != "normal"
        T.SETTINGS["keep_archived"] = max(0, int(cfg["keep_archived"]))
        T.SETTINGS["jobs"] = max(1, int(cfg["jobs"]))
        T.POLICY["mode"] = "delete" if cfg["old_versions"] == "delete" else "archive"
        tok = cfg["token"].strip()
        T.GITHUB.update(token=tok, source="the GUI settings" if tok else "")
        self.reload_health()

    def switch_theme(self, key):
        """Change the colours now (and save the choice). The app-wide stylesheet and palette
        cover most of it; parts that took their colours when created are redrawn."""
        if key == _theme.CURRENT_THEME:
            return
        self.set_option("theme", _theme.apply_theme(key))
        app = QApplication.instance()
        app.setPalette(_theme.light_palette())
        app.setStyleSheet(_theme.stylesheet(*_theme.pick_font()))
        self.banner.update()
        for c in self.all_cards():
            c.recolor()
        for row in self.bottom.jobs.values():
            row.recolor()
        self.settings_page.recolor()
        if self.follow_page:
            self.follow_page.recolor()

    def set_option(self, key, value):
        """Save one setting and apply it straight away."""
        self.cfg[key] = value
        self.cfg.save()
        self.apply_backend()
        if key == "show_trivia":
            self.banner.set_trivia(value)
        if key == "collection":
            for page in self.pages.values():
                page.update_collection()
                page.refresh_all()
        if key == "keep_archived":
            self.mirror_selection(keep_archived=int(value))
        if key in ("show_oses", "show_extras"):
            for c in self.all_cards():
                c.refresh()

    def set_unpack(self, on):
        """Turn "Unpack downloads" on or off. When turned on, offer to unpack the archives
        already downloaded."""
        self.set_option("unpack", bool(on))
        self.mirror_selection(unpack=bool(on))
        if not on or not self.cfg.root:
            return
        # offer to unpack what's already downloaded (current versions only, nothing downloaded)
        todo = []
        for c in self.all_cards():
            for nightly in c.channels:
                cached = self.store.get(c.entry.id, nightly)
                rel = cached and cached["rel"]
                records = _ondisk.channel_records(c.entry, self.cfg.root, nightly)
                if not rel or not records:
                    continue
                names = {a.name for a in rel.assets
                         if not a.extra and T.archive_stem(a.name)
                         and _ondisk.asset_state(c.entry, rel, a, records, self.cfg.root, nightly)[0] == "have"
                         and not records[T.asset_rel_path(c.entry.cfg, a, nightly)].get("unpacked")}
                if names:
                    todo.append((c.entry, nightly, names))
        if not todo:
            return
        n = sum(len(names) for _, _, names in todo)
        if QMessageBox.question(self, _base.APP_NAME, f"Unpack the {n} archive(s) you've already downloaded "
                                f"({len(todo)} emulator(s)) now?\n\nNothing is downloaded.") \
                != QMessageBox.Yes:
            return
        for entry, nightly, names in todo:
            self.worker.enqueue(entry, nightly, names, "unpack downloaded files", exact=True)

    def mirror_selection(self, **values):
        """Keep emutracker.py's selection.json in step (only if it exists already)."""
        root = self.cfg.root
        p = root / T.SELECTION_FILE if root else None
        if not p or not p.exists():
            return
        try:
            data = json.loads(p.read_text())
            data.update(values)
            T.write_safely(p, json.dumps(data, indent=2))
        except (OSError, ValueError) as e:
            print(f"!! couldn't update {p}: {e}")

    def set_token(self, token):
        if token == self.cfg["token"]:
            return
        self.cfg["token"] = token
        self.cfg.save()
        self.apply_backend()
        try:
            T.save_github_token(token)      # shared with the command line
        except OSError as e:
            print(f"!! couldn't write {T.token_file()}: {e}")
        self.update_status()

    def set_root(self, path):
        """Use another download folder: create it if needed, then reload everything that lives
        there (selection, custom emulators, what's on disk, sizes)."""
        path = str(Path(path).expanduser()) if path else ""
        if path == self.cfg["root"]:
            return
        if path:
            try:
                Path(path).mkdir(parents=True, exist_ok=True)
            except OSError as e:
                QMessageBox.warning(self, _base.APP_NAME, f"Can't use that folder:\n{e}")
                return
        self.cfg["root"] = path
        self.cfg.save()
        self.apply_backend()
        self.settings_page.root_edit.setText(path)
        self.reload_folders()

    def reload_folders(self):
        """After a download folder changed: reload everything that lives there (selection,
        custom emulators, what's on disk, sizes)."""
        self.settings_page.update_folder_hints()
        self.settings_page.token_edit.setText(self.cfg["token"])
        self.settings_page.unpack.blockSignals(True)       # may differ per download folder
        self.settings_page.unpack.setChecked(bool(T.SETTINGS["unpack"]))
        self.settings_page.unpack.blockSignals(False)
        self.settings_page.update_sel_note()
        self.reload_custom()
        for c in self.all_cards():
            c.refresh()
        self.usage = {}
        for c in self.all_cards():
            c.set_usage(0, 0)
        self.worker.measure([c.entry for c in self.all_cards()])
        self.update_status()

    def set_own_folder(self, kind, path):
        """Give the emulators, launchers or tools (kind "emulator" / "launcher" / "tool")
        a folder of their own, or use the default in the main folder again (path "").
        Offers to move what's already there."""
        key, title = T.FOLDER_SETTINGS[kind], _config.FOLDER_WHAT[kind]
        path = str(Path(path).expanduser()) if path else ""
        edit = self.settings_page.own_edits[kind]
        if path == self.cfg.get(key, ""):
            edit.setText(path)
            return
        root = self.cfg.root
        old = T.folder_of(root, kind) if root else None
        if path:
            try:
                Path(path).mkdir(parents=True, exist_ok=True)
            except OSError as e:
                QMessageBox.warning(self, _base.APP_NAME, f"Can't use that folder:\n{e}")
                edit.setText(self.cfg.get(key, ""))
                return
        self.cfg[key] = path
        self.cfg.save()
        self.apply_backend()
        edit.setText(path)
        root = self.cfg.root
        new = T.folder_of(root, kind) if root else None
        if old and new and old.resolve() != new.resolve() and old.is_dir() and any(old.iterdir()):
            names = sorted(d.name for d in old.iterdir() if d.is_dir() and not d.name.startswith("_"))
            if QMessageBox.question(
                    self, _base.APP_NAME,
                    f"Move the {title} you already have to the new folder?\n\n"
                    f"From: {old}\nTo:   {new}\n\n{', '.join(names) or 'Old versions only'}\n\n"
                    "If you don't, they stay where they are and the app no longer sees them.") \
                    == QMessageBox.Yes:
                self.statusBar().showMessage(f"Moving the {title} to {new}...")
                self._moving += 1
                self.worker.move_folder(kind, old, new)
                return
        self.after_folder_change(kind)

    def on_move_done(self, kind, moved, problems):
        """A folder finished moving (set_own_folder)."""
        self._moving -= 1
        if problems:
            QMessageBox.warning(self, _base.APP_NAME, f"Moved {moved} item(s), but not everything:\n\n"
                                + "\n".join(problems[:10]) + ("\n..." if len(problems) > 10 else ""))
        else:
            self.statusBar().showMessage(f"Moved the {_config.FOLDER_WHAT[kind]} ({moved} item(s)).", 10000)
        self.after_folder_change(kind)

    def after_folder_change(self, kind):
        """Catch up after one kind's folder changed. The emulators folder also holds the
        saved selection, custom emulators and source health, so that reloads everything."""
        self.settings_page.update_folder_hints()
        if kind == "emulator":
            self.apply_backend()             # the log and settings from the new folder
            self.reload_folders()
        else:
            self.refresh_kind(kind)

    def refresh_kind(self, kind):
        """Redraw one page's cards after its folder changed, and measure them again."""
        cards = list(self.pages[kind].cards.values())
        for c in cards:
            c.refresh()
        self.worker.measure([c.entry for c in cards])

    def ensure_root(self):
        if self.cfg.root:
            return True
        QMessageBox.information(self, _base.APP_NAME, "First, choose the folder downloads are saved in. "
                                                f"The {T.EMULATORS_DIR}, {T.LAUNCHERS_DIR} and "
                                                f"{T.TOOLS_DIR} folders are made inside it.\n"
                                                "(You can change it later under Settings.)")
        d = _dialogs.pick_directory(self, "Choose the download folder", str(Path.home()))
        if not d:
            return False
        self.set_root(d)
        return bool(self.cfg.root)

    def update_status(self):
        """The permanent part of the status bar: GitHub token, download folder, space used."""
        root = self.cfg.chosen
        tok = "GitHub token: set" if self.cfg["token"] else "GitHub token: none (60 checks/hour)"
        if not hasattr(self, "_perm"):
            self._perm = QLabel()
            self._perm.setObjectName("muted")
            self.statusBar().addPermanentWidget(self._perm)
        used, usage = "", getattr(self, "usage", {})
        if root and usage:
            cur = sum(c for c, _a in usage.values())
            arch = sum(a for _c, a in usage.values())
            used = f"   ·   Using {T.human(cur + arch)}" + (f" ({T.human(arch)} old versions)" if arch else "")
        self._perm.setText(f"{tok}   ·   Saving to: {root or 'not set yet'}{used}  ")

    # -- download queue: pause / resume / cancel --
    def job_action(self, job_id, action):
        """A job row's button was pressed: pause, resume or cancel that download."""
        row = self.bottom.jobs.get(job_id)
        if row is None:
            return
        if action == "resume":
            self.worker.resume(job_id)
            self.bottom.remove_row(job_id)
        elif action == "cancel" and row.status == "paused":
            self.worker.discard_partial(job_id)
            row.set_state("cancelled", "")
            self.bottom.update_summary()
        else:
            self.worker.stop(job_id, action)
            row.state.setText("PAUSING..." if action == "pause" else "CANCELLING...")

    # -- export / import --
    EXPORT_KEYS = {"keep_archived": int, "old_versions": str, "show_oses": list, "show_extras": bool,
                   "jobs": int, "channels": dict, "unpack": (bool, type(None)),
                   "followed": list, "formats": list, "formats_known": list, "cpu": list, "collection": str,
                   "theme": str}

    def change_data_location(self, folder, token, cache):
        """Settings > App data > Apply and restart: copy the app's data to the chosen place
        ("" = this computer), point T.DATA_POINTER at it, then restart to use it."""
        home = T.default_app_dirs()[0]
        folder = str(Path(folder).expanduser()) if folder else ""
        if folder and Path(folder).resolve() == home.resolve():
            folder = ""                                   # that IS this computer's folder
        if not folder:
            token = cache = "computer"
        old = T.data_location()
        if {"folder": folder, "token": token, "cache": cache} == old and not T.DATA_FALLBACK:
            self.statusBar().showMessage("The app data is already there - nothing to change.", 6000)
            return
        if any(not r.done for r in self.bottom.jobs.values()):
            QMessageBox.information(self, _base.APP_NAME, "Emu Tracker restarts to use the new place. "
                                    "Let the downloads finish (or cancel them) first.")
            return
        dest = Path(folder) if folder else home
        token_away = bool(folder) and token == "data"
        if token_away and not (old["folder"] and old["token"] == "data" and Path(old["folder"]).expanduser() == dest):
            box = QMessageBox(QMessageBox.Warning, _base.APP_NAME, "Keep the GitHub token with the app data?")
            box.setInformativeText(
                f"It will be saved in {dest}.\n\n"
                "External drives and network shares often can't keep a file private: anyone who can open "
                "that folder, or who has the drive, can read the token and use it as you. A token made "
                "with Create token can only read public repositories, but it is still yours.\n\n"
                "Keep it on this computer unless you need it to move with the settings.")
            keep = box.addButton("Keep it on this computer", QMessageBox.RejectRole)
            box.addButton("Move it anyway", QMessageBox.AcceptRole)
            box.setDefaultButton(keep)
            box.exec()
            if box.clickedButton() is keep:
                token, token_away = "computer", False
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, _base.APP_NAME, f"Couldn't use {dest}:\n{e}")
            return
        use_existing = False
        if (dest / "gui.json").is_file() and dest.resolve() != _config.CONFIG_DIR.resolve():
            box = QMessageBox(QMessageBox.Question, _base.APP_NAME, f"{dest} already has Emu Tracker settings.")
            box.setInformativeText("They may be from another computer, or from before. Use the settings "
                                   "that are there, or replace them with the ones you're using now?")
            use = box.addButton("Use them", QMessageBox.AcceptRole)
            replace = box.addButton("Replace them", QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() not in (use, replace):
                return
            use_existing = box.clickedButton() is use
        new_cache = dest / "cache" if (folder and cache == "data") else T.default_app_dirs()[1]
        old_token = T.token_file()
        new_token = (dest if token_away else home) / T.TOKEN_FILE
        try:
            if not use_existing:
                data = dict(self.cfg)
                if folder and not token_away:
                    data.pop("token", None)       # the token stays on this computer
                T.write_safely(dest / "gui.json", json.dumps(data, indent=2), private=True)
                if _config.USER_ICON_DIR.is_dir():
                    shutil.copytree(_config.USER_ICON_DIR, dest / "icons", dirs_exist_ok=True)
            if self.cfg["token"] and new_token != old_token and not (use_existing and new_token.is_file()):
                T._write_private(new_token, T.TOKEN_TEMPLATE + self.cfg["token"] + "\n")
        except OSError as e:
            QMessageBox.warning(self, _base.APP_NAME, f"Couldn't copy the app data to {dest}:\n{e}\n\nNothing was changed.")
            return
        if new_cache.resolve() != _config.CACHE_DIR.resolve() and _config.CACHE_DIR.is_dir():
            try:                                   # only a cache: if it fails it is rebuilt
                shutil.copytree(_config.CACHE_DIR, new_cache, dirs_exist_ok=True)
            except (OSError, shutil.Error) as e:
                print(f"!! couldn't copy the cache to {new_cache}: {e}")
        T.save_data_location(folder, token, cache)
        # a token left on a drive or share it no longer belongs on: remove it
        if new_token != old_token and old_token.parent.resolve() != home.resolve():
            with contextlib.suppress(OSError):
                old_token.unlink()
        QMessageBox.information(self, _base.APP_NAME, "Emu Tracker will restart now to use "
                                + (str(dest) if folder else "this computer's folder") + ".")
        self.restart_app()

    def restart_app(self):
        """Start a new Emu Tracker and close this one (e.g. after the data folder changed: the
        folders are read once, at start). If it can't be started, ask the user to do it."""
        from PySide6.QtCore import QProcess
        proc = QProcess()
        if os.environ.get("APPIMAGE"):                    # the AppImage file itself
            proc.setProgram(os.environ["APPIMAGE"])
            proc.setArguments(sys.argv[1:])
            _dialogs._clean_process_env(proc)
        elif getattr(sys, "frozen", False):               # PyInstaller builds (Windows, macOS)
            proc.setProgram(sys.executable)
            proc.setArguments(sys.argv[1:])
        else:                                            # from source, .deb / .rpm / Nix ...
            proc.setProgram(sys.executable)
            proc.setArguments([str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])   # emutracker_gui.py
        started = proc.startDetached()
        if not (started[0] if isinstance(started, tuple) else started):
            QMessageBox.information(self, _base.APP_NAME, "Please open Emu Tracker again to finish.")
        self.close()

    def export_settings(self):
        """Save settings, what you follow, custom emulators and the download location to a JSON file
        (to set up another computer the same way); the GitHub token too if that box is ticked."""
        path = _dialogs.pick_json_file(self, "Export settings", str(Path.home() / "emutracker-settings.json"), save=True)
        if not path:
            return
        data = {"app": _base.APP_ID, "format": 1, "app_version": __version__,
                "exported": time.strftime("%Y-%m-%d %H:%M"),
                "settings": {k: self.cfg.get(k) for k in self.EXPORT_KEYS},
                "download_location": self.cfg["root"],
                # folders of their own for the emulators / launchers / tools, if they have them
                "own_folders": {key: self.cfg.get(key, "") for key in T.FOLDER_SETTINGS.values()},
                # custom entries: "custom_emulators", "custom_launchers", "custom_tools"
                **{T.CUSTOM_FILES[kind].removesuffix(".json"):
                   {k: {kk: vv for kk, vv in v.items() if kk not in T._CUSTOM_ADDED} for k, v in entries.items()}
                   for kind, entries in self.custom.items()}}
        if self.settings_page.export_token.isChecked() and self.cfg["token"]:
            data["github_token"] = self.cfg["token"]
        try:
            Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
            if "github_token" in data:
                os.chmod(path, 0o600)
        except OSError as e:
            QMessageBox.warning(self, _base.APP_NAME, f"Couldn't save the file:\n{e}")
            return
        self.statusBar().showMessage(f"Settings exported to {path}", 8000)

    def import_settings(self):
        """Load a file made by export_settings: settings, what you follow, custom emulators and
        (if wanted) the download location and GitHub token."""
        path = _dialogs.pick_json_file(self, "Import settings", str(Path.home()))
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if data.get("app") not in (_base.APP_ID, *_base.OLD_APP_IDS) or not isinstance(data.get("settings"), dict):
                raise ValueError("this isn't an Emu Tracker settings file")
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, _base.APP_NAME, f"Couldn't import {path}:\n{e}")
            return
        done = []
        for k, typ in self.EXPORT_KEYS.items():
            v = data["settings"].get(k)
            if k in data["settings"] and isinstance(v, typ) and not (typ is int and isinstance(v, bool)):
                self.cfg[k] = v
        if isinstance(data["settings"].get("formats"), list):   # in this version's Linux types
            self.cfg.take_formats(data["settings"]["formats"], data["settings"].get("formats_known"))
        if "followed" not in data["settings"] and isinstance(data["settings"].get("hidden"), list):
            hidden = set(data["settings"]["hidden"])     # a backup from before the Follow tab
            self.cfg["followed"] = sorted(c.entry.id for c in self.all_cards() if c.entry.id not in hidden)
        done.append("settings and what you follow")
        loc = data.get("download_location") or ""
        if loc and not self.cfg["root"] and Path(loc).expanduser().is_dir():
            self.cfg["root"] = loc
            done.append(f"download location ({loc})")
            # with it, any folders of their own (where they exist on this computer)
            for key, folder in (data.get("own_folders") or {}).items():
                if key in T.FOLDER_SETTINGS.values() and isinstance(folder, str) and folder \
                        and Path(folder).expanduser().is_dir():
                    self.cfg[key] = folder
                    done.append(f"{key.split('_')[0]} folder ({folder})")
        self.cfg.save()
        if isinstance(data.get("github_token"), str) and data["github_token"].strip():
            self.set_token(data["github_token"].strip())
            done.append("GitHub token")
        for kind, file in T.CUSTOM_FILES.items():          # custom emulators, launchers, tools
            customs = data.get(file.removesuffix(".json")) or {}
            if isinstance(customs, dict) and customs and self.ensure_root():
                merged = dict(self.custom.get(kind, {}))
                merged.update({k: v for k, v in customs.items() if isinstance(v, dict)})
                T.save_custom(self.cfg.root, kind, merged)
                done.append(f"{len(customs)} custom {T.CUSTOM_WHAT[kind]}(s)")
        # rebuild everything from the imported settings
        self.apply_backend()
        self.reload_custom()
        idx = self.tabs.indexOf(self.settings_page)
        self.tabs.removeTab(idx)
        self.settings_page.deleteLater()
        self.settings_page = _settings.SettingsPage(self)
        self.tabs.insertTab(idx, self.settings_page, "Settings")
        self.tabs.setCurrentIndex(idx)
        for page in self.pages.values():
            for c in page.cards.values():
                c.channel.blockSignals(True)
                mode = self.cfg["channels"].get(c.entry.id, "stable")
                c.channel.setCurrentIndex(_card.CHANNEL_MODES.index(mode) if mode in _card.CHANNEL_MODES else 0)
                c.channel.blockSignals(False)
                c.refresh()
            page.resort()
            page.update_collection()
        self.follow_page.load()          # or its next Save would bring the old choices back
        self.update_status()
        QMessageBox.information(self, _base.APP_NAME, "Imported: " + ", ".join(done) + ".")

    # -- app updates + emulator list from GitHub (once APP_REPO is set) --
    def load_cached_definitions(self):
        try:
            data = json.loads(_config.DEFS_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self._apply_definitions(data, quiet=True)

    def check_remote(self, manual=False):
        """Check (once a day, or now if manual) for a new Emu Tracker and an updated emulator list."""
        repo = _config.app_repo()
        if not repo:
            return
        if not manual and time.time() - self.cfg.get("last_remote_check", 0) < _config.REMOTE_CHECK_EVERY:
            return
        self._manual_check = manual
        self.cfg["last_remote_check"] = time.time()
        self.cfg.save()
        if manual:
            self.settings_page.update_msg.setText("Checking...")
        self.worker.check_app_update(repo)
        self.worker.fetch_definitions(repo)

    def newer_releases(self):
        """The app's releases newer than this version, newest first (as last checked)."""
        saved = self.cfg.get("app_update")
        return [r for r in saved if isinstance(r, dict) and isinstance(r.get("version"), str)
                and _config.version_tuple(r["version"]) > _config.version_tuple(__version__)] \
            if isinstance(saved, list) else []

    def show_app_update(self):
        """The "New version" notice at the far left of the bottom bar, if there is one."""
        newer = self.newer_releases()
        if newer:
            self.app_update_btn.setText(f"⬆ New version {newer[0]['version']}")
        self.app_update_btn.setVisible(bool(newer))

    def show_new_versions(self):
        """The notice was clicked: the notes of every version newer than this one."""
        newer = self.newer_releases()
        if not newer:
            return
        page = newer[0].get("url") or f"https://github.com/{_config.app_repo()}/releases/latest"
        _notes.AppNotesDialog(self, f"Emu Tracker {newer[0]['version']} is available",
                              f"You have {__version__}. What's new:", newer, page).exec()

    def show_app_notes(self):
        """Settings > About > Release notes: the notes of this version (fetched if needed)."""
        if self._app_releases is None:
            if not _config.app_repo():
                return
            self._want_notes = True
            self.settings_page.update_msg.setText("Getting the release notes...")
            self.worker.check_app_update(_config.app_repo())
            return
        mine = [r for r in self._app_releases if _config.version_tuple(r["version"]) == _config.version_tuple(__version__)]
        page = f"https://github.com/{_config.app_repo()}/releases/tag/v{__version__}"
        if not mine:                       # a development build, or the notes couldn't be read
            _dialogs.open_url(QUrl(page))
            return
        _notes.AppNotesDialog(self, f"Emu Tracker {__version__}: release notes", "", mine, page).exec()

    def on_app_update(self, releases, err):
        """The app's releases arrived: remember the newer ones (shown at every start until you
        update), show the notice, and answer the Settings buttons."""
        msg_label = self.settings_page.update_msg
        want_notes, self._want_notes = self._want_notes, False
        if err:
            if self._manual_check or want_notes:
                msg_label.setText(f"Couldn't check: {_card._esc(err)}")
            if want_notes:
                _dialogs.open_url(QUrl(f"https://github.com/{_config.app_repo()}/releases/tag/v{__version__}"))
            return
        self._app_releases = releases
        newer = [r for r in releases if _config.version_tuple(r["version"]) > _config.version_tuple(__version__)]
        self.cfg["app_update"] = newer
        self.cfg.save()
        self.show_app_update()
        if self._manual_check:
            msg_label.setText(f"Version {_card._esc(newer[0]['version'])} is available: see "
                              f"<b>New version</b> at the bottom left." if newer
                              else f"You have the latest version ({__version__}).")
        elif want_notes:
            msg_label.setText("")
        if want_notes:
            self.show_app_notes()

    def on_definitions(self, data, err):
        """An updated emulator list arrived: apply it, and save it for the next start."""
        if err:
            print(f"(emulator list update failed: {err})")
            return
        added, changed = self._apply_definitions(data)
        if added or changed:
            try:
                T.write_safely(_config.DEFS_CACHE, json.dumps(data))
            except OSError:
                pass
            self.statusBar().showMessage(f"Emulator list updated: {len(added)} new, {len(changed)} changed.", 15000)

    def _apply_definitions(self, data, quiet=False):
        """Merge a downloaded emulator list. Returns (added ids, changed ids)."""
        if not T.definitions_usable(data):          # too new, or older than this version
            return [], []
        try:
            added, changed, problems = T.apply_definitions(data)
        except ValueError as e:
            print(f"(emulator list ignored: {e})")
            return [], []
        for p in problems:
            print(f"(emulator list: skipped {p})")
        if quiet or not hasattr(self, "emu_page"):
            return added, changed
        tables = [("emulator", T.EMULATORS)] + [(kind, side["table"]) for kind, side in T.SIDE_LISTS.items()]
        for key in added + changed:
            for kind, table in tables:
                page = self.pages[kind]
                if key in table and not table[key].get("custom"):
                    entry = _entry.Entry(kind, key, table[key])
                    page.remove_entry(entry.id)          # rebuilt with the new definition
                    page.add_entry(entry)
                    if key in changed and entry.id in self.followed:
                        for ch in self.channels_of(entry):
                            self.worker.fetch(entry, ch)
        if (added or changed) and self.follow_page:
            self.follow_page.rebuild()          # new entries are listed there, not followed yet
        return added, changed

    # -- custom emulators, launchers and tools --
    def reload_custom(self):
        """(Re)load the custom entries of every kind from the emulators folder and show
        their cards. self.custom = {kind: {key: cfg}}."""
        for kind, entries in self.custom.items():
            for key in entries:
                T.table_for(kind).pop(key, None)
                self.pages[kind].remove_entry(f"{kind}:{key}")
        self.custom = T.load_custom_emulators(self.cfg.root) if self.cfg.root else {}
        for kind, entries in self.custom.items():
            for key, cfg in entries.items():
                self.pages[kind].add_entry(_entry.Entry(kind, key, cfg))
        if self.follow_page:
            self.follow_page.rebuild()

    def add_custom(self, kind="emulator"):
        """"+ Custom": ask for the emulator / launcher / tool, save it in its custom file
        (custom_emulators.json...) and show its card."""
        if not self.ensure_root():
            return
        dlg = _customdialog.CustomDialog(self, kind)
        if dlg.exec() != QDialog.Accepted or not dlg.result_cfg:
            return
        cfg = dlg.result_cfg
        try:
            key = T.add_custom_emulator(self.cfg.root, cfg, kind)
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, _base.APP_NAME, f"Can't add {cfg['name']}: {e}.")
            return
        self.reload_custom()
        page = self.pages[kind]
        card = page.cards.get(f"{kind}:{key}")
        if card:
            self.set_followed(card.entry, True)         # you add what you want to follow
            self.tabs.setCurrentWidget(page)
            card.toggle()
            QTimer.singleShot(100, lambda: page.scroll.ensureWidgetVisible(card))

    def remove_custom(self, entry):
        """A custom entry's Remove button: take it off the list (its files stay on disk)."""
        if QMessageBox.question(self, _base.APP_NAME, f"Remove {entry.name} from the list?\n\n"
                                "Files you downloaded for it stay on disk.") != QMessageBox.Yes:
            return
        entries = self.custom.get(entry.kind, {})
        entries.pop(entry.key, None)
        T.save_custom(self.cfg.root, entry.kind, entries)
        T.table_for(entry.kind).pop(entry.key, None)
        self.pages[entry.kind].remove_entry(entry.id)
        if entry.id in self.followed:
            self.cfg["followed"] = sorted(self.followed - {entry.id})
            self.cfg.save()
        if self.follow_page:
            self.follow_page.saved["follow"].pop(entry.id, None)
            self.follow_page.rebuild()

    # -- deleting files (the Files window) --
    def downloading(self, entry):
        """True while a download of this entry is queued or running here."""
        return any(not row.done and row.status != "paused"
                   and (info := self.worker.jobs_info.get(jid)) and info[0].id == entry.id
                   for jid, row in self.bottom.jobs.items())

    def delete_files(self, entry, paths, dialog=None, unfollow=False):
        """Delete some of an entry's files (paths as T.stored_files gives them), or all of them
        (paths None); then refresh its card, sizes and the Files window. unfollow: also stop
        following it (Delete and unfollow), so Download all and data hoards leave it alone."""
        parent = dialog or self
        if self.downloading(entry):
            QMessageBox.information(parent, _base.APP_NAME, f"{entry.name} is downloading. Wait for it to "
                                    "finish (or cancel it), then delete.")
            return
        root, folder = self.cfg.root, entry.folder(self.cfg.root)
        gone = []                               # what was deleted, also when one fails part-way
        try:
            if paths is None:
                gone = T.delete_all(root, folder).files
            else:
                for p in paths:
                    gone.append(T.delete_file(root, folder, p))
        except T.FolderBusy as e:
            if not gone:
                QMessageBox.warning(parent, _base.APP_NAME, f"Nothing was deleted: {e}.")
                return
            QMessageBox.warning(parent, _base.APP_NAME, f"Couldn't delete everything: {e}.")
        except OSError as e:
            QMessageBox.warning(parent, _base.APP_NAME, f"Couldn't delete everything: {e}")
        freed = sum(f.size for f in gone)
        print(f"Deleted {len(gone)} file(s) of {entry.name} by hand, freed {T.human(freed)}")     # Activity log
        self.statusBar().showMessage(f"Deleted {len(gone)} file(s) of {entry.name}, freed {T.human(freed)}", 10000)
        if unfollow:
            self.set_followed(entry, False)
        self.on_entry_changed(entry.id)
        if dialog is not None:
            dialog.fill()

    # -- actions --
    def queue_files(self, entry, nightly, assets):
        if not self.ensure_root():
            return
        for a in assets:
            self.worker.enqueue(entry, nightly, {a.name}, f"{a.os}: {a.name}")

    @property
    def hoarding(self):
        return self.cfg.get("collection", "normal") != "normal"

    def all_marker(self):
        return _ondisk.ALL_WITH_EXTRAS if self.cfg.get("collection") == "hoard" else _ondisk.ALL_FILES

    def channels_for(self, entry):
        """Which channels Download all covers: the one you follow, or (data hoard) stable +
        nightly / pre-release where the source has one."""
        if self.hoarding:
            return [False] + ([True] if entry.nightly_ok else [])
        return self.channels_of(entry)

    def download_estimate(self, entry, nightly, rel=None, records=None):
        """(files still to download, their size in bytes, known?) for "Download all" of one
        entry and channel, from the cached release. known is False if it hasn't been checked."""
        if rel is None:
            cached = self.store.get(entry.id, nightly)
            rel = cached and cached["rel"]
        if not rel:
            return 0, 0, False
        root = self.cfg.root
        if records is None:
            records = _ondisk.channel_records(entry, root, nightly)
        names = _ondisk.wanted_names(rel, self.cfg, extras=self.cfg.get("collection") == "hoard")
        todo = [a for a in rel.assets if a.name in names
                and not (root and _ondisk.asset_state(entry, rel, a, records, root, nightly)[0] == "have")]
        self._unsized = getattr(self, "_unsized", 0) + sum(1 for a in todo if not a.size)
        return len(todo), sum(a.size or 0 for a in todo), True

    def download_all(self, entries, confirm=True, channels=None):
        """Queue every build of the latest release of each entry. Data hoard modes: every
        emulator, launcher and tool, stable and nightly, (hoard) with extras."""
        if not self.ensure_root():
            return
        mode = self.cfg.get("collection", "normal")
        if self.hoarding and confirm:            # everything, from every tab
            entries = [c.entry for c in self.followed_cards()]
        entries = [e for e in entries if not _no_downloads(e)]
        if not entries:
            return
        jobs = [(e, n) for e in entries for n in (channels if channels is not None else self.channels_for(e))]
        if confirm:
            files = size = unknown = 0
            self._unsized = 0
            for e, n in jobs:
                k, b, known = self.download_estimate(e, n)
                files, size, unknown = files + k, size + b, unknown + (not known)
            oses = ", ".join(o for o in T.ALL_OSES if o in self.cfg["show_oses"]) or "no operating systems"
            what = {"normal": "Download every build of",
                    "hoard_lite": "DATA HOARD LITE: download every stable and nightly build of",
                    "hoard": "DATA HOARD: download every stable and nightly build, plus extras, of"}[mode]
            extras_note = ("Extra files (source code, debug symbols, checksums...) are included."
                           if mode == "hoard" else
                           "Extra files (source code, debug symbols, checksums...) are skipped.")
            msg = (f"{what} {len(entries)} entr{'y' if len(entries) == 1 else 'ies'} for {oses}?\n\n"
                   f"{extras_note} Files you already have are skipped.\n\n"
                   f"{files} file(s)" + (f", about {T.human(size)}" if size else ""))
            if self._unsized:
                msg += f" + {self._unsized} file(s) whose size the site doesn't publish"
            if unknown:
                msg += (f" - plus {unknown} release{'' if unknown == 1 else 's'} not checked yet "
                        f"(sizes unknown{', nightly builds mostly' if self.hoarding else ''})")
            msg += ".\n\nChange which systems, Linux formats and CPU types are included on the Follow tab."
            if QMessageBox.question(self, _base.APP_NAME, msg) != QMessageBox.Yes:
                return
        marker = self.all_marker()
        for e, n in jobs:
            label = "all builds" + (f" ({e.nightly_label})" if n else "") + (" + extras" if marker == _ondisk.ALL_WITH_EXTRAS else "")
            self.worker.enqueue(e, n, marker, label)

    def queue_update(self, entries):
        """Update / Update all: download the newer versions of the files you have (in a hoard,
        everything the collection should hold)."""
        if self.hoarding:                        # a hoard is kept complete: new builds, nightlies, extras
            self.download_all(entries)
            return
        if not self.ensure_root():
            return
        root = self.cfg.root
        entries = [e for e in entries if not _no_downloads(e)]
        todo = [(e, n) for e in entries for n in self.channels_of(e) if _ondisk.channel_records(e, root, n)]
        if not todo:
            QMessageBox.information(self, _base.APP_NAME, "Nothing downloaded here yet - expand an emulator "
                                                    "and download a file first.")
            return
        for e, n in todo:
            self.worker.enqueue(e, n, None, "update to latest" + (f" ({e.nightly_label})" if n else ""))

    def verify(self, kind="emulator"):
        """A tab's Verify files button: check that tab's files (see Worker.verify)."""
        what = _config.FOLDER_WHAT[kind]
        if not self.cfg.root or not T.folder_of(self.cfg.root, kind).is_dir():
            QMessageBox.information(self, _base.APP_NAME, f"No {what} downloaded yet - nothing to verify.")
            return
        self.bottom.setCurrentIndex(1)
        self.statusBar().showMessage(f"Verifying the {what}... (see the Activity log)")
        self.worker.verify(kind)

    def on_verify_done(self, kind, ok, error=""):
        self.update_status()
        if error:
            QMessageBox.warning(self, _base.APP_NAME, f"Couldn't verify the {T.CUSTOM_WHAT[kind]} files: {error}")
        elif ok:
            QMessageBox.information(self, _base.APP_NAME, f"All {T.CUSTOM_WHAT[kind]} files checked out OK.")
        else:
            QMessageBox.warning(self, _base.APP_NAME, f"Some {T.CUSTOM_WHAT[kind]} files are missing or changed - "
                                                "the Activity log lists them.")

    def auto_check(self):
        entries = [c.entry for c in self.followed_cards()]
        if not self.cfg["token"]:
            self.statusBar().showMessage("Tip: add a GitHub token under Settings, then press "
                                         "'Check for updates'.", 15000)
            return
        if time.time() - self.store.oldest([(e, n) for e in entries for n in self.channels_of(e)]) > _config.AUTO_CHECK_AFTER:
            for page in self.pages.values():
                page.check_all()

    # -- signal handlers --
    def on_release(self, eid, nightly):
        self.reload_health()
        c = self.card(eid)
        if c and nightly in c.channels:
            c.refresh()
            self.page_of(eid).apply_filter()
        if self.follow_page:
            self.follow_page.update_status(eid)

    def on_icon(self, eid, data):
        c = self.card(eid)
        if c:
            c.set_icon(data)

    def set_own_icon(self, entry):
        """Right-click > Use my own icon...: pick an image, save it (square PNG) as this entry's
        own icon, and show it."""
        box = QMessageBox(QMessageBox.Information, _base.APP_NAME, f"Choose an icon for {entry.name}.")
        box.setInformativeText(_theme.OWN_ICON_HELP)
        go = box.addButton("Choose image...", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is not go:
            return
        path = _dialogs.pick_file(self, f"Icon for {entry.name}", str(Path.home()), "Images", _theme.image_patterns())
        if not path:
            return
        try:
            data, too_small = _theme.make_own_icon(Path(path).read_bytes())
            _config.USER_ICON_DIR.mkdir(parents=True, exist_ok=True)
            _theme.own_icon_path(entry).write_bytes(data)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, _base.APP_NAME, f"Couldn't use {path} as an icon:\n{e}")
            return
        self.on_icon(entry.id, data)
        self.statusBar().showMessage(f"Using your own icon for {entry.name} ({_theme.own_icon_path(entry)})", 8000)
        if too_small:
            QMessageBox.information(self, _base.APP_NAME, f"That image is smaller than {_theme.OWN_ICON_MIN} x "
                                    f"{_theme.OWN_ICON_MIN} pixels, so the icon may look blurry on "
                                    f"high-resolution screens. It's used anyway.")

    def remove_own_icon(self, entry):
        """Right-click > Remove my own icon: go back to the downloaded icon (or the letter tile)."""
        try:
            _theme.own_icon_path(entry).unlink(missing_ok=True)
        except OSError as e:
            QMessageBox.warning(self, _base.APP_NAME, f"Couldn't remove {_theme.own_icon_path(entry)}:\n{e}")
            return
        c = self.card(entry.id)
        if c:
            c.clear_icon()
            data = self.worker.icon(entry)                   # cached, or fetched and sent later
            if data:
                c.set_icon(data)

    def on_usage(self, sizes):
        self.usage.update(sizes)
        for eid, (cur, arch) in sizes.items():
            c = self.card(eid)
            if c:
                c.set_usage(cur, arch)
        self.update_status()

    def trim_archives(self):
        """Apply the keep-last-N limit to every emulator now, after saying what it frees."""
        if not self.ensure_root():
            return
        keep = int(self.cfg["keep_archived"])
        if not keep:
            QMessageBox.information(self, _base.APP_NAME, "'Versions to keep' is set to All, so there's nothing "
                                    "to remove. Set a number first.")
            return
        if any(not r.done for r in self.bottom.jobs.values()):
            QMessageBox.information(self, _base.APP_NAME, "Wait until the downloads have finished, then try again.")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            n, freed = T.trim_archives(self.cfg.root, keep, dry_run=True)
        finally:
            QApplication.restoreOverrideCursor()
        if not n:
            QMessageBox.information(self, _base.APP_NAME, f"Every _archive folder already has {keep} old "
                                    f"version(s) or fewer. Nothing to remove.")
            return
        if QMessageBox.question(self, _base.APP_NAME, f"Remove {n} old version(s) from the _archive folders, "
                                f"freeing {T.human(freed)}?\n\nThe newest {keep} old version(s) of each "
                                f"emulator are kept. This can't be undone.") != QMessageBox.Yes:
            return
        self.follow_page.trim_btn.setEnabled(False)
        self.worker.trim(keep)

    def on_trim_done(self, n, freed):
        self.follow_page.trim_btn.setEnabled(True)
        if n < 0:
            QMessageBox.warning(self, _base.APP_NAME, "Couldn't remove every old version - see the Activity log.")
        else:
            self.statusBar().showMessage(f"Removed {n} old version(s), freed {T.human(freed)}", 10000)
        self.worker.measure([c.entry for c in self.all_cards()])

    def on_entry_changed(self, eid):
        self.reload_health()
        c = self.card(eid)
        if c:
            c.refresh()
            self.worker.measure([c.entry])
            self.page_of(eid).apply_filter()

    def closeEvent(self, ev):
        """On closing: ask first if downloads are still running, then stop the background work."""
        active = [r for r in self.bottom.jobs.values() if not r.done]
        if active and QMessageBox.question(
                self, _base.APP_NAME, f"{len(active)} download(s) still running. Quit anyway?\n"
                                "Partial downloads resume next time.") != QMessageBox.Yes:
            ev.ignore()
            return
        if self._moving and QMessageBox.question(
                self, _base.APP_NAME, "Files are still being moved to the new folder. If you quit now, the "
                                      "rest stays in the old folder, where the app no longer sees it. "
                                      "Quit anyway?") != QMessageBox.Yes:
            ev.ignore()
            return
        sys.stdout = sys.__stdout__
        for pool in (self.worker.fetch_pool, self.worker.job_pool, self.worker.icon_pool):
            pool.shutdown(wait=False, cancel_futures=True)
        ev.accept()
        os._exit(0)      # don't wait for downloads still running in worker threads


def _no_downloads(entry):
    """True for an entry with nothing to fetch: no longer available, or a manual download."""
    return bool(entry.cfg.get("retired") or entry.cfg.get("manual"))


USAGE = f"""{_base.APP_NAME} {__version__}

Usage:
  emutracker                  start the app
  emutracker cli [OPTIONS]    run the command line (what emutracker.py runs), e.g.
                              emutracker cli --dir ~/Emulators --check
  emutracker --version        show the version
"""


def check_data_folder():
    """At start: if the app's data was moved to a folder that isn't there now (drive not
    connected, NAS offline...), say so: try again, use this computer's settings this time
    (T.DATA_FALLBACK), or quit (False)."""
    while (missing := T.data_folder_missing()):
        box = QMessageBox(QMessageBox.Warning, _base.APP_NAME,
                          f"Emu Tracker keeps its settings in\n{missing}\nbut that folder isn't there.")
        box.setInformativeText("Is the drive connected, or the network share available?\n\n"
                               "Using this computer's settings is for this time only: next time Emu "
                               "Tracker looks for the folder again. To stop using it, choose "
                               "Settings > App data > This computer.")
        retry = box.addButton("Try again", QMessageBox.AcceptRole)
        local = box.addButton("Use this computer's settings", QMessageBox.ActionRole)
        box.addButton("Quit", QMessageBox.RejectRole)
        box.setDefaultButton(retry)
        box.exec()
        if box.clickedButton() is retry:
            continue
        if box.clickedButton() is local:
            T.DATA_FALLBACK = True
            _config.set_data_dirs()
            return True
        return False
    return True


def main():
    """Start the app: handle --version / --help / cli, pick the desktop's file dialogs, then build
    the window and run until it's closed."""
    args = sys.argv[1:]
    if args[:1] in (["--version"], ["-V"]):
        print(f"{_base.APP_NAME} {__version__}")
        return
    if args[:1] in (["--help"], ["-h"]):
        print(USAGE)
        return
    T.upgrade_app_dirs()                     # settings folders from before 1.7.0 (once)
    _config.set_data_dirs()                          # (the same paths; read again after the move)
    if args[:1] == ["cli"]:                  # the bundled builds can't run emutracker.py directly
        sys.argv = ["emutracker cli"] + args[1:]
        try:
            T.main()
        except KeyboardInterrupt:
            sys.exit(130)
        return
    # Use the desktop's own file dialogs instead of Qt's built-in one (see choose_platform_theme).
    _dialogs.choose_platform_theme()
    app = QApplication(sys.argv)
    app.setApplicationName(_base.APP_NAME)
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(_base.APP_ID)          # Wayland: match the window to emutracker.desktop
    icon = _base.resource("emutracker.png")
    if icon:
        app.setWindowIcon(QIcon(str(icon)))
    app.setStyle("Fusion")
    head, body = _theme.pick_font()

    def style_app():
        _theme.apply_theme(_config.Config().get("theme", _theme.DEFAULT_THEME))
        app.setPalette(_theme.light_palette())     # keep everything light, even under a dark system theme
        app.setStyleSheet(_theme.stylesheet(head, body))
    style_app()
    if not check_data_folder():
        return
    if T.DATA_FALLBACK:
        style_app()                         # this computer's settings may have another theme
    win = MainWindow(QFont(head))
    win.show()
    sys.exit(app.exec())


from . import bridge as _bridge, card as _card, config as _config, customdialog as _customdialog, dialogs as _dialogs, entry as _entry, followpage as _followpage, listpage as _listpage, notes as _notes, ondisk as _ondisk, panel as _panel, settings as _settings, store as _store, theme as _theme, worker as _worker  # noqa: E402,F401  (used inside functions; imported last)
