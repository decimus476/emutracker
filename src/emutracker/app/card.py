# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Card: one emulator, launcher or tool on its page."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

HERE = Path(__file__).resolve().parent.parent  # src/emutracker
PROJECT = HERE.parent.parent                    # the folder with emutracker_gui.py and assets/
from .. import tracker as T  # noqa: E402


# --------------------------------------------------------------------------
# One emulator card on the landing page
# --------------------------------------------------------------------------
CHANNEL_MODES = ["stable", "nightly", "both"]      # the card's Stable / Nightly / Both choices


class Card(QFrame):
    """One emulator, launcher or tool on its page. The header shows its icon,
    name, badges (HAVE / NEW / FAILING...), channel choice and buttons; clicking it opens the body,
    which lists every file of the latest release with Download / Update buttons."""
    def __init__(self, app, entry):
        super().__init__()
        self.app, self.entry = app, entry
        self.setObjectName("card")
        self.open = False
        self.icon_pm = _theme.letter_icon(entry.name)
        self.outdated = set()
        self.installed = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QWidget()
        head.setCursor(Qt.PointingHandCursor)
        head.mousePressEvent = lambda ev: self.toggle() if ev.button() == Qt.LeftButton else None
        head.setContextMenuPolicy(Qt.CustomContextMenu)
        head.customContextMenuRequested.connect(lambda pos, w=head: self.icon_menu(w.mapToGlobal(pos)))
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(10)
        self.arrow = QLabel("▶")
        self.arrow.setFixedWidth(14)
        self.icon = QLabel()
        self.icon.setFixedSize(44, 44)
        self.icon.setPixmap(self.icon_pm)
        self.icon.setToolTip("Right-click to use your own icon")
        names = QVBoxLayout()
        names.setSpacing(1)
        self.name_lab = QLabel(entry.name)
        self.name_lab.setObjectName("emuName")
        self.sub_lab = QLabel(entry.subtitle)
        self.sub_lab.setObjectName("muted")
        self.sub_lab.setToolTip(entry.subtitle)
        self.sub_lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        names.addWidget(self.name_lab)
        names.addWidget(self.sub_lab)
        self.badges = QHBoxLayout()
        self.badges.setSpacing(5)
        self.badges.setAlignment(Qt.AlignVCenter)

        self.channel = QComboBox()
        self.channel.addItems(["Stable", entry.nightly_label.capitalize(), "Both"])
        self.channel.setToolTip("Stable releases, development / pre-release builds, or both\n"
                                "(both: each is listed, downloaded and updated separately)")
        self.channel.setVisible(entry.nightly_ok)
        self.channel.setCurrentIndex(CHANNEL_MODES.index(self.app.cfg["channels"].get(entry.id, "stable"))
                                     if self.app.cfg["channels"].get(entry.id) in CHANNEL_MODES else 0)
        self.channel.currentIndexChanged.connect(self.channel_changed)

        self.update_btn = _theme.face(QPushButton("Update"), "purple")
        self.update_btn.setToolTip("Download the newer versions of the files you have")
        self.update_btn.clicked.connect(lambda: self.app.queue_update([self.entry]))
        self.update_btn.hide()
        self.folder_btn = _theme.flat(QPushButton("Folder"))
        self.folder_btn.setToolTip("Open this emulator's download folder")
        self.folder_btn.clicked.connect(self.open_folder)
        self.notes_btn = _theme.flat(QPushButton("Notes"))
        self.notes_btn.clicked.connect(self.show_notes)
        self.files_btn = _theme.flat(QPushButton("Files"))
        self.files_btn.setToolTip("The files you have: current and older versions (show in folder, delete)")
        self.files_btn.clicked.connect(self.show_files)

        hl.addWidget(self.arrow)
        hl.addWidget(self.icon)
        hl.addLayout(names, 1)
        hl.addLayout(self.badges)
        hl.addWidget(self.update_btn)          # Update (when one is waiting), left of the channel box
        hl.addWidget(self.channel)
        self.size_lab = QLabel("")
        self.size_lab.setObjectName("muted")
        hl.addWidget(self.size_lab)
        hl.addWidget(self.notes_btn)
        hl.addWidget(self.files_btn)
        hl.addWidget(self.folder_btn)
        self.unfollow_btn = _theme.flat(QPushButton("Unfollow"))
        self.unfollow_btn.setToolTip("Stop following it: it leaves this tab, and Update all / Download all "
                                     "leave it alone (follow it again on the Follow tab). Files are kept.")
        self.unfollow_btn.clicked.connect(lambda: self.app.set_followed(self.entry, False))
        hl.addWidget(self.unfollow_btn)
        if entry.cfg.get("custom"):
            rm = _theme.flat(QPushButton("Remove"))
            rm.setToolTip(f"Remove this custom {T.CUSTOM_WHAT[entry.kind]} from the list (downloaded files are kept)")
            rm.clicked.connect(lambda: self.app.remove_custom(self.entry))
            hl.addWidget(rm)
        outer.addWidget(head)

        self.body = QFrame()
        self.body.setObjectName("cardBody")
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(16, 8, 16, 10)
        self.body_lay.setSpacing(0)
        self.body.hide()
        outer.addWidget(self.body)

    @property
    def channels(self):
        """The channels this card follows: [False] stable, [True] nightly / pre-release, or
        [False, True] both."""
        if not self.entry.nightly_ok:
            return [False]
        mode = self.app.cfg["channels"].get(self.entry.id)
        return {"nightly": [True], "both": [False, True]}.get(mode, [False])

    @property
    def nightly(self):
        """The channel shown first (stable unless you follow only the nightly one)."""
        return self.channels == [True]

    @property
    def followed(self):
        ids = self.app.cfg.get("followed")
        return ids is None or self.entry.id in ids          # None: not chosen yet (first start)

    def set_icon(self, data):
        pm = _theme.scaled_icon(data)
        if pm:
            self.icon.setPixmap(pm)
            self.real_icon = True

    def clear_icon(self):
        """Back to the letter tile (e.g. your own icon removed and no other found yet)."""
        self.real_icon = False
        self.icon_pm = _theme.letter_icon(self.entry.name)
        self.icon.setPixmap(self.icon_pm)

    def icon_menu(self, at):
        """Right-click on the entry: use your own icon, or remove it."""
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.addAction("Use my own icon...", lambda: self.app.set_own_icon(self.entry))
        if _theme.own_icon_path(self.entry).exists():
            menu.addAction("Remove my own icon", lambda: self.app.remove_own_icon(self.entry))
        menu.exec(at)

    def recolor(self):
        """After a theme change: redraw what took its colours when it was made."""
        if not getattr(self, "real_icon", False):
            self.icon_pm = _theme.letter_icon(self.entry.name)
            self.icon.setPixmap(self.icon_pm)
        self.refresh()                          # badges and the open body

    def fetch_missing(self):
        for ch in self.channels:
            if self.app.store.get(self.entry.id, ch) is None:
                self.app.worker.fetch(self.entry, ch)

    def toggle(self):
        self.open = not self.open
        self.arrow.setText("▼" if self.open else "▶")
        self.setProperty("open", "true" if self.open else "false")
        _theme.repolish(self)
        self.body.setVisible(self.open)
        if self.open:
            self.fetch_missing()
            self.refresh()

    def channel_changed(self, idx):
        chans = self.app.cfg["channels"]
        mode = CHANNEL_MODES[idx]
        if mode == "stable":
            chans.pop(self.entry.id, None)
        else:
            chans[self.entry.id] = mode
        self.app.cfg.save()
        self.fetch_missing()
        self.refresh()
        if self.app.follow_page:                 # keep the Follow tab's Channel column in step
            self.app.follow_page.set_channel(self.entry.id, mode)

    def sync_channel(self):
        """Show the channel saved in the settings (after the Follow tab's Save)."""
        mode = self.app.cfg["channels"].get(self.entry.id, "stable")
        self.channel.blockSignals(True)
        self.channel.setCurrentIndex(CHANNEL_MODES.index(mode) if mode in CHANNEL_MODES else 0)
        self.channel.blockSignals(False)

    def set_usage(self, current, archived):
        """Show the space this emulator's folder uses (blank when nothing is downloaded)."""
        total = current + archived
        self.size_lab.setText(T.human(total) if total else "")
        self.size_lab.setToolTip(f"Space used: {T.human(total)}\nCurrent files: {T.human(current)}\n"
                                 f"Old versions (_archive): {T.human(archived)}" if total else "")

    def show_notes(self):
        """The release notes inside the app (one tab per channel), or the web page if the
        host gives no notes (download pages, SourceForge...)."""
        tabs = [(self.channel_name(ch), s["rel"]) for ch, s in self.state.items()
                if s["rel"] and s["rel"].notes]
        if tabs:
            _notes.NotesDialog(self.window(), self.entry, tabs).exec()
            return
        own = next((s["rel"].url for s in self.state.values() if s["rel"] and s["rel"].url), "")
        page = own or T.release_page(self.entry.cfg)
        if page:
            _dialogs.open_url(QUrl(page))

    def show_files(self):
        if self.app.ensure_root():
            _filesdialog.FilesDialog(self.app, self.entry).exec()

    def open_folder(self):
        root = self.app.cfg.root
        if not root:
            return
        target = self.entry.folder(root)
        _dialogs.open_url(QUrl.fromLocalFile(str(target if target.exists() else self.entry.base(root))))

    def channel_name(self, nightly):
        return self.entry.nightly_label.capitalize() if nightly else "Stable"

    def same_as_stable(self, nightly):
        """True if the nightly channel's newest release is just the stable one (many projects
        have no separate development builds)."""
        if not nightly:
            return False
        st, ni = (self.state.get(False) or {}).get("rel"), (self.state.get(True) or {}).get("rel")
        if st is None:
            cached = self.app.store.get(self.entry.id, False)
            st = cached and cached["rel"]
        return bool(st and ni and st.key == ni.key)

    # -- state --
    def refresh(self):
        """Work out the card's state again (latest release vs. what's on disk, per channel) and
        redraw the header: badges, buttons, tooltips. Also refills the body if it's open."""
        root = self.app.cfg.root
        self.state = {}
        for ch in self.channels:
            cached = self.app.store.get(self.entry.id, ch)
            rel = cached and cached["rel"]
            records = _ondisk.channel_records(self.entry, root, ch)
            outdated = _ondisk.outdated_names(self.entry, rel, records, ch) if rel and records else set()
            self.state[ch] = {"cached": cached, "rel": rel, "records": records, "outdated": outdated}
        self.installed = any(s["records"] for s in self.state.values())
        self.outdated = set().union(*(s["outdated"] for s in self.state.values()))
        both = len(self.channels) > 1

        _theme.clear_layout(self.badges)
        if self.entry.cfg.get("custom"):
            self.badges.addWidget(_theme.chip("CUSTOM", _theme.C["purple"]))
        if both:
            self.badges.addWidget(_theme.chip(f"STABLE + {self.entry.nightly_label.upper()}", _theme.C["blue"]))
        elif self.nightly:
            self.badges.addWidget(_theme.chip(self.entry.nightly_label.upper(), _theme.C["blue"]))
        if self.app.worker.project(self.entry.id).get("archived"):
            b = _theme.chip("ARCHIVED", _theme.C["dpad"])
            b.setToolTip("The project's repository is archived (read-only): it won't get new releases.\n"
                         "The files you have still work; look for a successor if you need updates.")
            self.badges.addWidget(b)
        else:
            dates = [s["rel"].date for s in self.state.values() if s["rel"] and s["rel"].date]
            age = T.days_since(max(dates)) if dates else None
            if age is not None and age > T.INACTIVE_DAYS:
                b = _theme.chip(f"QUIET {age // 365}Y+", _theme.C["muted"])
                b.setToolTip(f"No new release since {max(dates)} (over {age // 365} years).\n"
                             "It may be finished, paused or abandoned - check the project page.")
                self.badges.addWidget(b)
        health = "\n\n".join(h for h in (self.app.health(self.entry, ch) for ch in self.channels) if h)
        if health:
            b = _theme.chip("⚠ FAILING", _theme.C["yellow"], _theme.C["on_yellow"])
            b.setToolTip(health)
            self.badges.addWidget(b)
        for ch, s in self.state.items():
            if s["records"]:
                vers = sorted({r.get("version") or "?" for r in s["records"].values()})
                prefix = f"HAVE {self.entry.nightly_label.upper()} " if both and ch else "HAVE "
                b = _theme.chip(prefix + _short(", ".join(vers), 22), _theme.C["green"])
                b.setToolTip(f"On disk ({self.channel_name(ch).lower()}): " + ", ".join(vers))
                self.badges.addWidget(b)
        for ch, s in self.state.items():
            if s["outdated"]:
                label = f"NEW {self.entry.nightly_label.upper()} " if both and ch else "NEW "
                b = _theme.chip(label + _short(s["rel"].version, 18), _theme.C["red"])
                b.setToolTip(f"Newer {self.channel_name(ch).lower()} version available: {s['rel'].version}"
                             + (f" (released {s['rel'].date})" if s['rel'].date else "") + "\n"
                             + "\n".join(sorted(s["outdated"])))
                self.badges.addWidget(b)
        if not self.installed:
            rel = next((s["rel"] for s in self.state.values() if s["rel"]), None)
            if rel:
                self.badges.addWidget(_theme.chip(_short(rel.version, 22), _theme.C["edge"]))
        self.update_btn.setVisible(bool(self.outdated))
        self.folder_btn.setEnabled(bool(root))
        page = T.release_page(self.entry.cfg)
        noted = [s["rel"] for s in self.state.values() if s["rel"] and s["rel"].notes]
        if noted:
            self.notes_btn.setToolTip("What's new in " + " / ".join(
                r.version + (f" ({r.date})" if r.date else "") for r in noted))
        else:
            self.notes_btn.setToolTip(f"Release notes / downloads page\n{page}" if page else "No release page known")
        self.notes_btn.setEnabled(bool(noted or page))
        if self.open:
            self.fill_body()

    def fill_body(self):
        """Fill the open card: one section per followed channel (stable / nightly)."""
        _theme.clear_layout(self.body_lay)
        both = len(self.channels) > 1
        for i, ch in enumerate(self.channels):
            if both:
                if i:
                    self.body_lay.addSpacing(12)
                head = QLabel(self.channel_name(ch).upper())
                head.setObjectName("h2")
                self.body_lay.addWidget(head)
                self.body_lay.addSpacing(4)
                if self.same_as_stable(ch):
                    note = QLabel(f"The newest {self.entry.nightly_label} release is the stable one "
                                  f"({_esc(self.state[ch]['rel'].version)}) - this project has no separate "
                                  f"development builds right now, so there's nothing extra to get.")
                    note.setObjectName("muted")
                    note.setWordWrap(True)
                    self.body_lay.addWidget(note)
                    continue
            self.fill_channel(ch)

    def fill_channel(self, nightly):
        """One channel's part of the open card: the release version, "Get for this PC", and every
        file grouped by operating system, each with its state (have / new / download)."""
        s = self.state[nightly]
        cached, rel, records, outdated = s["cached"], s["rel"], s["records"], s["outdated"]
        root = self.app.cfg.root
        if (self.entry.id, nightly) in self.app.worker.fetching or cached is None:
            self.body_lay.addWidget(QLabel("Checking the latest release..."))
            return
        if not rel:
            lab = QLabel(f"Couldn't get the latest release:\n{cached.get('error') or 'unknown error'}")
            lab.setWordWrap(True)
            lab.setStyleSheet(f"color:{_theme.C['red']}; font-weight:bold;")
            self.body_lay.addWidget(lab)
            retry = _theme.face(QPushButton("Try again"), "blue")
            retry.clicked.connect(lambda: (self.app.worker.fetch(self.entry, nightly), self.refresh()))
            row = QHBoxLayout()
            row.addWidget(retry)
            row.addStretch()
            self.body_lay.addLayout(row)
            return
        top = QHBoxLayout()
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(cached["fetched"]))
        info = QLabel(f"Latest: <b>{_esc(rel.version)}</b>   <span style='color:{_theme.C['muted']}'>checked {when}</span>")
        top.addWidget(info, 1)
        files, size, _ = self.app.download_estimate(self.entry, nightly, rel, records)
        get_all = _theme.small(_theme.face(QPushButton("Download all"), "green"))
        mode = self.app.cfg.get("collection", "normal")
        what = {"normal": "Every build for the systems, Linux formats and CPU types on the Follow tab - "
                          "no extra files.",
                "hoard_lite": "Data hoard lite: every stable and nightly build for the systems, Linux "
                              "formats and CPU types on the Follow tab - no extra files.",
                "hoard": "Data hoard: every stable and nightly build for the systems, Linux formats and "
                         "CPU types on the Follow tab, plus extra files."}[mode]
        with_nightly = mode != "normal" and self.entry.nightly_ok and not nightly
        if files or with_nightly:                # (nightly builds may be missing even if this is complete)
            this = (f"{files} file(s) to download in this release" + (f", about {T.human(size)}" if size else "")
                    if files else "This release is complete")
            get_all.setToolTip(f"{what}\n{this}" + ("; the nightly builds are checked too." if with_nightly else "."))
            get_all.clicked.connect(lambda: self.app.download_all([self.entry], confirm=False,
                                                                  channels=None if mode != "normal" else [nightly]))
        else:
            get_all.setEnabled(False)
            get_all.setToolTip("You have every build for the systems chosen on the Follow tab.")
        top.addWidget(get_all)
        top.addSpacing(6)
        refresh = _theme.small(_theme.flat(QPushButton("Re-check")))
        refresh.clicked.connect(lambda: (self.app.worker.fetch(self.entry, nightly), self.refresh()))
        top.addWidget(refresh)
        self.body_lay.addLayout(top)
        if cached["error"]:
            lab = QLabel(f"The last check failed, so this is the release found before it: {cached['error']}")
            lab.setTextFormat(Qt.PlainText)
            lab.setWordWrap(True)
            lab.setStyleSheet(f"color:{_theme.C['red']};")
            self.body_lay.addWidget(lab)
        self.body_lay.addSpacing(6)

        # one click: the build that fits this computer
        best = _config.best_for_this_pc(rel)
        pc = QHBoxLayout()
        where = f"{_config.linux_distro()[0] if _config.HOST_OS == 'Linux' else _config.HOST_OS} {_config.HOST_CPU}"
        if best is None:
            other = sorted({T.linux_format(a.name) for a in rel.assets if a.os == _config.HOST_OS and not a.extra}
                           if _config.HOST_OS == "Linux" else set())
            if other:
                lab = QLabel(f"No package for {where} in this release - only "
                             + ", ".join(_followpage.FORMAT_LABELS.get(t, t) for t in other)
                             + " (listed below if you want one anyway).")
            else:
                lab = QLabel(f"No build for this computer ({where}) in this release.")
            lab.setObjectName("muted")
            pc.addWidget(lab, 1)
        else:
            state = _ondisk.asset_state(self.entry, rel, best, records, root, nightly)[0] if root else ""
            if state == "have":
                btn = _theme.small(_theme.flat(QPushButton("✓ Have the build for this PC")))
                btn.setEnabled(False)
            else:
                btn = _theme.small(_theme.face(QPushButton("Update for this PC" if state == "old" else "Get for this PC"),
                                                     "purple" if state == "old" else "green"))
                btn.clicked.connect(lambda: self.app.queue_files(self.entry, nightly, [best]))
            btn.setToolTip(f"Best match for this computer ({where}):\n{best.name}")
            lab = QLabel(f"{_esc(best.name)}  <span style='color:{_theme.C['muted']}'>({where})</span>")
            lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            lab.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            pc.setSpacing(16)
            pc.addWidget(btn, 0, Qt.AlignVCenter)
            pc.addWidget(lab, 1)
        self.body_lay.addLayout(pc)
        self.body_lay.addSpacing(8)

        shown_oses = set(self.app.cfg["show_oses"])
        extras = self.app.cfg["show_extras"]
        order = {o: i for i, o in enumerate(T.ALL_OSES + ["Other"])}
        assets = [a for a in rel.assets
                  if (a.os in shown_oses or (a.os == "Other" and extras)) and (extras or not a.extra)]
        assets.sort(key=lambda a: (order.get(a.os, 99), bool(a.extra), a.name.lower()))
        if not assets:
            hidden = len(rel.assets)
            msg = "No files for the operating systems you show" if hidden else "This release has no files"
            if hidden:
                msg += f" ({hidden} not listed - choose the systems on the Follow tab)."
            self.body_lay.addWidget(QLabel(msg))
            return
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        last_os = None
        for row, a in enumerate(assets):
            os_chip = _theme.chip(a.os, _theme.OS_COLORS.get(a.os, _theme.C["edge"]), _theme.C["on_yellow"] if a.os == "Linux" else "white")
            os_chip.setVisible(a.os != last_os)
            os_chip.setFixedWidth(78)
            os_chip.setAlignment(Qt.AlignCenter)
            last_os = a.os
            desc = a.name
            if a.extra:
                desc += f"   [{T.EXTRA_DIRS.get(a.extra, a.extra)}]"
            elif a.os == "Linux":
                desc += f"   [{T.linux_format(a.name)}]"
            name = QLabel(desc)
            name.setToolTip(f"{a.name}\n{a.url}")
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            name.setTextInteractionFlags(Qt.TextSelectableByMouse)
            size = QLabel(T.human(a.size) if a.size else "")
            size.setObjectName("muted")
            state, ver = _ondisk.asset_state(self.entry, rel, a, records, root, nightly) if root else ("", "")
            if state == "old" and a.name not in outdated:
                state = ""                    # only the file that replaces yours says "OLD"
            if state == "have":
                st = _theme.chip("✓ HAVE", _theme.C["green"])
            elif state == "old":
                st = _theme.chip(f"OLD {_short(ver, 12)}", _theme.C["red"])
                st.setToolTip(f"You have {ver}; this file is {rel.version}")
            else:
                st = QLabel("")
            if state == "have":
                btn = _theme.flat(QPushButton("Download"))
                btn.setEnabled(False)
                btn.setToolTip("Already downloaded and up to date")
            else:
                btn = _theme.face(QPushButton("Update" if state == "old" else "Download"), "purple" if state == "old" else "green")
                btn.clicked.connect(lambda _=False, a=a: self.app.queue_files(self.entry, nightly, [a]))
            grid.addWidget(os_chip, row, 0)
            grid.addWidget(name, row, 1)
            grid.addWidget(size, row, 2, Qt.AlignRight)
            grid.addWidget(st, row, 3)
            grid.addWidget(btn, row, 4)
        self.body_lay.addLayout(grid)
        hidden = len(rel.assets) - len(assets)
        if hidden:
            note = QLabel(f"{hidden} more file(s) not listed: other systems (Follow tab) or extra files (Settings).")
            note.setObjectName("muted")
            self.body_lay.addSpacing(4)
            self.body_lay.addWidget(note)


def _short(text, n):
    return text if len(text) <= n else text[: n - 1] + "…"


def _esc(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


from . import config as _config, dialogs as _dialogs, filesdialog as _filesdialog, followpage as _followpage, notes as _notes, ondisk as _ondisk, theme as _theme  # noqa: E402,F401  (used inside functions; imported last)
