# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""FollowPage: the Follow tab - which projects you follow (and their channel), which systems,
Linux package types and CPU types Download all fetches, the collection mode and old versions.
Like the web UI's Follow page: change freely, then Save (or Discard changes) in the bar that
appears once something changed. The Emulators / Launchers / Tools tabs list what you follow."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QRadioButton, QScrollArea, QSpinBox,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from .. import tracker as T  # noqa: E402

KIND_TITLES = {"emulator": "Emulators", "launcher": "Launchers", "tool": "Tools"}
OS_HELP = {"Android": "Android apps (.apk)", "iOS": "iOS apps (.ipa, to sideload)"}
FORMAT_LABELS = {"appimage": "AppImage", "deb": ".deb", "rpm": ".rpm", "arch": "Arch packages",
                 "flatpak": "Flatpak", "archive": "Archives"}
FORMAT_HELP = {"appimage": "One portable file that runs on most distributions",
               "deb": "Packages for Debian, Ubuntu, Mint...",
               "rpm": "Packages for Fedora, openSUSE...",
               "arch": "Packages for Arch, CachyOS, EndeavourOS, Manjaro... (.pkg.tar.zst)",
               "flatpak": "Flathub installers (.flatpakref)",
               "archive": "tar / zip archives and plain programs (portable builds)"}
CPU_LABELS = {"x64": "x86-64", "arm64": "ARM64", "x86": "x86 32-bit", "arm32": "ARM 32-bit"}
CPU_HELP = {"x64": "64-bit Intel / AMD: most PCs and Intel Macs",
            "arm64": "64-bit ARM: Apple Silicon Macs, Snapdragon PCs, Raspberry Pi 4 / 5",
            "x86": "32-bit Intel / AMD: old PCs",
            "arm32": "32-bit ARM: older Raspberry Pi and similar boards"}
COLLECTION_TEXT = {"normal": ("Normal", "each project's chosen channel"),
                   "hoard_lite": ("Hoard lite", "stable and nightly for everything you follow"),
                   "hoard": ("Hoard", "both channels plus extras (source code, debug files...)")}
CHANNELS = ("stable", "nightly", "both")
COLS = ("", "Project", "Systems", "Status", "Channel", "")


class FollowPage(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("page")
        self.loading = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 6)

        head = QLabel("CHOOSE WHAT TO FOLLOW")
        head.setObjectName("h2")
        outer.addWidget(head)
        intro = QLabel("Pick the projects to keep up to date and which builds to keep. The Emulators, "
                       "Launchers and Tools tabs list what you follow; Update all and Download all "
                       "follow these choices.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        row = QHBoxLayout()
        row.setSpacing(12)
        outer.addLayout(row, 1)

        # -- the projects --
        left = QFrame()
        left.setObjectName("section")
        lv = QVBoxLayout(left)
        lv.setContentsMargins(12, 10, 12, 10)
        top = QHBoxLayout()
        self.kind_btns = QButtonGroup(self)
        self.kind_btns.setExclusive(True)
        for i, (kind, title) in enumerate(KIND_TITLES.items()):
            b = _theme.small(_theme.flat(QPushButton(title)))
            b.setCheckable(True)
            b.setProperty("kind", kind)
            self.kind_btns.addButton(b, i)
            top.addWidget(b)
        self.kind_btns.button(0).setChecked(True)
        self.kind_btns.idClicked.connect(self.show_kind)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_search)
        top.addWidget(self.search, 1)
        self.count = QLabel()
        self.count.setObjectName("muted")
        top.addWidget(self.count)
        self.add_btn = _theme.small(_theme.face(QPushButton("+ Add your own"), "yellow"))
        self.add_btn.clicked.connect(lambda: self.app.add_custom(self.kind))
        top.addWidget(self.add_btn)
        lv.addLayout(top)
        tick_row = QHBoxLayout()
        self.all_box = QCheckBox("Follow all")
        self.all_box.setToolTip("Tick or untick every project on this list (only the ones the search shows)")
        self.all_box.clicked.connect(self.tick_all)
        tick_row.addWidget(self.all_box)
        tick_row.addStretch()
        lv.addLayout(tick_row)
        self.stack = QStackedWidget()
        lv.addWidget(self.stack, 1)
        self.tables = {}
        for kind in KIND_TITLES:
            t = QTableWidget(0, len(COLS))
            t.setHorizontalHeaderLabels([c if not (c == "Systems" and kind != "emulator") else "About"
                                         for c in COLS])
            t.verticalHeader().hide()
            t.setSelectionMode(QAbstractItemView.NoSelection)
            t.setEditTriggers(QAbstractItemView.NoEditTriggers)
            t.setFocusPolicy(Qt.NoFocus)
            t.setShowGrid(False)
            t.setWordWrap(False)
            h = t.horizontalHeader()
            for col, mode in enumerate((QHeaderView.ResizeToContents, QHeaderView.ResizeToContents,
                                        QHeaderView.Stretch, QHeaderView.ResizeToContents,
                                        QHeaderView.ResizeToContents, QHeaderView.ResizeToContents)):
                h.setSectionResizeMode(col, mode)
            t.itemChanged.connect(lambda _item: self.changed())
            t.cellClicked.connect(lambda r, c, t=t: self.row_clicked(t, r, c))
            self.tables[kind] = t
            self.stack.addWidget(t)
        row.addWidget(left, 1)

        # -- what's downloaded --
        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 4, 0)
        sv.setSpacing(10)

        def box(title, help_text=""):
            f = QFrame()
            f.setObjectName("section")
            v = QVBoxLayout(f)
            v.setContentsMargins(12, 8, 12, 10)
            h = QLabel(title)
            h.setObjectName("h2")
            v.addWidget(h)
            if help_text:
                t = QLabel(help_text)
                t.setObjectName("muted")
                t.setWordWrap(True)
                v.addWidget(t)
            sv.addWidget(f)
            return v

        def ticks(v, items, help_texts):
            grid = QGridLayout()
            boxes = {}
            for i, (key, label) in enumerate(items):
                cb = QCheckBox(label)
                if help_texts.get(key):
                    cb.setToolTip(help_texts[key])
                cb.toggled.connect(self.changed)
                grid.addWidget(cb, i // 2, i % 2)
                boxes[key] = cb
            v.addLayout(grid)
            return boxes

        v = box("SYSTEMS TO DOWNLOAD FOR", "Also what's listed when you open a card.")
        self.os_boxes = ticks(v, [(o, o) for o in T.ALL_OSES], OS_HELP)
        v = box("LINUX FORMATS")
        self.format_boxes = ticks(v, list(FORMAT_LABELS.items()), FORMAT_HELP)
        v = box("CPU TYPES")
        self.cpu_boxes = ticks(v, list(CPU_LABELS.items()), CPU_HELP)
        note = QLabel("A system with no build for these gets the builds it has.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        v.addWidget(note)

        v = box("COLLECTION")
        self.collection = {}
        group = QButtonGroup(self)
        for key, (label, text) in COLLECTION_TEXT.items():
            rb = QRadioButton(label)
            rb.setToolTip(_config.COLLECTIONS[key][2])
            rb.toggled.connect(self.changed)
            group.addButton(rb)
            v.addWidget(rb)
            about = QLabel(text)
            about.setObjectName("muted")
            about.setWordWrap(True)
            about.setContentsMargins(24, 0, 0, 4)
            v.addWidget(about)
            self.collection[key] = rb
        keep_row = QHBoxLayout()
        keep_row.addWidget(QLabel("Keep old versions"))
        self.keep = QSpinBox()
        self.keep.setRange(0, 999)
        self.keep.setSpecialValueText("All")
        self.keep.setFixedWidth(90)
        self.keep.setToolTip("How many old versions to keep in each _archive folder (All = never remove)")
        self.keep.valueChanged.connect(self.changed)
        keep_row.addWidget(self.keep)
        self.trim_btn = _theme.small(_theme.flat(QPushButton("Trim now")))
        self.trim_btn.setToolTip("The limit normally applies when another old version is archived.\n"
                                 "This applies it to every emulator now (it says how much it frees first).")
        self.trim_btn.clicked.connect(lambda: self.app.trim_archives())
        keep_row.addWidget(self.trim_btn)
        keep_row.addStretch()
        v.addLayout(keep_row)
        rep_row = QHBoxLayout()
        rep_row.addWidget(QLabel("Replaced versions"))
        self.policy = QComboBox()
        self.policy.addItems(["Archive them", "Delete them"])
        self.policy.setToolTip("When a newer version is downloaded, the one it replaces is moved to an "
                               "_archive folder next to it, or deleted")
        self.policy.currentIndexChanged.connect(self.changed)
        rep_row.addWidget(self.policy)
        rep_row.addStretch()
        v.addLayout(rep_row)
        sv.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(side)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(400)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        row.addWidget(scroll)

        # -- the save bar (only while something has changed) --
        self.bar = QFrame()
        self.bar.setObjectName("section")
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(12, 6, 12, 6)
        self.bar_note = QLabel("Changes take effect when you save.")
        bl.addWidget(self.bar_note, 1)
        self.discard_btn = _theme.flat(QPushButton("Discard changes"))
        self.discard_btn.clicked.connect(self.load)
        bl.addWidget(self.discard_btn)
        self.save_btn = _theme.face(QPushButton("Save"), "green")
        self.save_btn.clicked.connect(self.save)
        bl.addWidget(self.save_btn)
        self.bar.hide()
        outer.addWidget(self.bar)

        self.kind = "emulator"
        self.load()

    # -- filling --
    def entries(self, kind):
        page = self.app.pages[kind]
        return sorted((c.entry for c in page.cards.values()),
                      key=lambda e: (bool(e.cfg.get("custom")), e.name.lower()))

    def fill_table(self, kind, follow):
        t = self.tables[kind]
        self.loading = True
        t.setRowCount(0)
        for e in self.entries(kind):
            r = t.rowCount()
            t.insertRow(r)
            tick = QTableWidgetItem()
            tick.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            tick.setCheckState(Qt.Checked if e.id in follow else Qt.Unchecked)
            tick.setData(Qt.UserRole, e.id)
            t.setItem(r, 0, tick)
            name = QTableWidgetItem(e.name + ("   CUSTOM" if e.cfg.get("custom") else ""))
            name.setData(Qt.UserRole, e.search_text())
            t.setItem(r, 1, name)
            about = QTableWidgetItem(e.subtitle)
            about.setToolTip(e.subtitle)
            t.setItem(r, 2, about)
            t.setCellWidget(r, 3, self.status_chip(e))
            if e.nightly_ok:
                combo = QComboBox()
                combo.addItems(["Stable", e.nightly_label.capitalize(), "Both"])
                mode = follow.get(e.id) or self.app.cfg["channels"].get(e.id, "stable")
                combo.setCurrentIndex(CHANNELS.index(mode) if mode in CHANNELS else 0)
                combo.currentIndexChanged.connect(self.changed)
                t.setCellWidget(r, 4, combo)
            else:
                lab = QLabel("Stable")
                lab.setObjectName("muted")
                lab.setToolTip("This project has no nightly or pre-release builds")
                t.setCellWidget(r, 4, lab)
            if e.cfg.get("custom"):
                rm = _theme.small(_theme.flat(QPushButton("Remove")))
                rm.clicked.connect(lambda _=False, e=e: self.app.remove_custom(e))
                t.setCellWidget(r, 5, rm)
        self.loading = False
        self.apply_search()

    def status_chip(self, e):
        """The Status column: what's known without asking the internet."""
        C = _theme.C
        if e.cfg.get("retired"):
            text, color, tip = "RETIRED", C["edge"], f"No longer available: {e.cfg['retired']}"
        elif e.cfg.get("manual"):
            text, color, tip = "MANUAL", C["edge"], f"Manual download: {e.cfg['manual']}"
        elif self.app.worker.project(e.id).get("archived"):
            text, color, tip = "ARCHIVED", C["dpad"], "The project's repository is archived: no new releases."
        else:
            dates = [c["rel"].date for n in (False, True)
                     if (c := self.app.store.get(e.id, n)) and c["rel"] and c["rel"].date]
            health = self.app.health(e, False)
            age = T.days_since(max(dates)) if dates else None
            if health:
                text, color, tip = "⚠ FAILING", C["yellow"], health
            elif age is not None and age > T.INACTIVE_DAYS:
                text, color, tip = f"QUIET {age // 365}Y+", C["muted"], f"No new release since {max(dates)}."
            elif dates:
                text, color, tip = "ACTIVE", C["green"], f"Latest release {max(dates)}"
            else:
                lab = QLabel("–")
                lab.setObjectName("muted")
                lab.setToolTip("Checked once you follow it")
                return lab
        chip = _theme.chip(text, color, C["on_yellow"] if color == C["yellow"] else "white")
        chip.setToolTip(tip)
        wrap = QWidget()
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(4, 0, 4, 0)
        lay.addWidget(chip)
        return wrap

    def update_status(self, eid):
        """A release check finished: redraw that project's Status cell."""
        for kind, t in self.tables.items():
            for r in range(t.rowCount()):
                if t.item(r, 0).data(Qt.UserRole) == eid:
                    entry = next((e for e in self.entries(kind) if e.id == eid), None)
                    if entry:
                        t.setCellWidget(r, 3, self.status_chip(entry))
                    return

    def recolor(self):
        """A new theme: the Status chips took their colours when they were made."""
        for kind, t in self.tables.items():
            by_id = {e.id: e for e in self.entries(kind)}
            for r in range(t.rowCount()):
                entry = by_id.get(t.item(r, 0).data(Qt.UserRole))
                if entry:
                    t.setCellWidget(r, 3, self.status_chip(entry))

    def load(self):
        """Show the saved choices (also Discard changes)."""
        cfg = self.app.cfg
        follow = {eid: cfg["channels"].get(eid, "stable") for eid in self.app.followed}
        self.loading = True
        for kind in KIND_TITLES:
            self.fill_table(kind, follow)
        self.loading = True
        for o, cb in self.os_boxes.items():
            cb.setChecked(o in cfg["show_oses"])
        for f, cb in self.format_boxes.items():
            cb.setChecked(f in (cfg.get("formats") or T.LINUX_FORMATS))
        for c, cb in self.cpu_boxes.items():
            cb.setChecked(c in (cfg.get("cpu") or T.CPU_TYPES))
        self.collection.get(cfg.get("collection", "normal"), self.collection["normal"]).setChecked(True)
        self.keep.setValue(int(cfg["keep_archived"]))
        self.policy.setCurrentIndex(1 if cfg["old_versions"] == "delete" else 0)
        self.loading = False
        self.saved = self.values()
        self.changed()

    def rebuild(self):
        """The list changed (your own entry added or removed, a new emulator list): redraw the
        tables, keeping ticks not saved yet."""
        follow = self.values()["follow"]
        for kind in KIND_TITLES:
            self.fill_table(kind, follow)
        self.changed()

    # -- reading --
    def values(self):
        follow = {}
        for t in self.tables.values():
            for r in range(t.rowCount()):
                item = t.item(r, 0)
                if item.checkState() == Qt.Checked:
                    combo = t.cellWidget(r, 4)
                    follow[item.data(Qt.UserRole)] = CHANNELS[combo.currentIndex()] \
                        if isinstance(combo, QComboBox) else "stable"
        return {"follow": follow,
                "show_oses": [o for o, cb in self.os_boxes.items() if cb.isChecked()],
                "formats": [f for f, cb in self.format_boxes.items() if cb.isChecked()],
                "cpu": [c for c, cb in self.cpu_boxes.items() if cb.isChecked()],
                "collection": next((k for k, rb in self.collection.items() if rb.isChecked()), "normal"),
                "keep_archived": self.keep.value(),
                "old_versions": "delete" if self.policy.currentIndex() else "archive"}

    @property
    def dirty(self):
        return self.values() != self.saved

    def problems(self):
        v = self.values()
        out = []
        if not v["show_oses"]:
            out.append("Tick at least one system to download for.")
        if "Linux" in v["show_oses"] and not v["formats"]:
            out.append("Tick at least one Linux format (or untick Linux).")
        if not v["cpu"]:
            out.append("Tick at least one CPU type.")
        return out

    # -- reacting --
    def changed(self, *_):
        if self.loading:
            return
        self.update_count()
        dirty = self.dirty
        self.bar.setVisible(dirty)
        if dirty:
            self.bar_note.setText("Changes take effect when you save.")

    def show_kind(self, i):
        self.kind = list(KIND_TITLES)[i]
        self.stack.setCurrentIndex(i)
        self.add_btn.setToolTip(f"Add your own {T.CUSTOM_WHAT[self.kind]} from a project or download link")
        self.apply_search()

    def apply_search(self):
        t = self.tables[self.kind]
        words = self.search.text().lower().split()
        for r in range(t.rowCount()):
            text = t.item(r, 1).data(Qt.UserRole) or ""
            t.setRowHidden(r, not all(w in text for w in words))
        self.update_count()

    def update_count(self):
        t = self.tables[self.kind]
        ticked = sum(t.item(r, 0).checkState() == Qt.Checked for r in range(t.rowCount()))
        self.count.setText(f"{ticked} of {t.rowCount()} followed")
        shown = [r for r in range(t.rowCount()) if not t.isRowHidden(r)]
        self.all_box.setChecked(bool(shown) and all(t.item(r, 0).checkState() == Qt.Checked for r in shown))

    def tick_all(self, on):
        t = self.tables[self.kind]
        self.loading = True
        for r in range(t.rowCount()):
            if not t.isRowHidden(r):
                t.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.loading = False
        self.changed()

    def row_clicked(self, t, r, c):
        """A click on a project's name or systems ticks it too (like the web's labels)."""
        if c in (1, 2):
            item = t.item(r, 0)
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def set_followed(self, eid, on):
        """Follow / unfollow from elsewhere (a card's Unfollow): tick the row, and count it as
        saved (pending changes elsewhere on the page stay pending)."""
        for t in self.tables.values():
            for r in range(t.rowCount()):
                item = t.item(r, 0)
                if item.data(Qt.UserRole) == eid:
                    self.loading = True
                    item.setCheckState(Qt.Checked if on else Qt.Unchecked)
                    self.loading = False
        follow = dict(self.saved["follow"])
        if on:
            follow[eid] = self.app.cfg["channels"].get(eid, "stable")
        else:
            follow.pop(eid, None)
        self.saved = dict(self.saved, follow=follow)
        self.changed()

    def set_channel(self, eid, mode):
        """A card's channel was changed (saved already): show it in that project's row, and count
        it as saved (pending changes elsewhere on the page stay pending)."""
        for t in self.tables.values():
            for r in range(t.rowCount()):
                combo = t.cellWidget(r, 4)
                if t.item(r, 0).data(Qt.UserRole) == eid and isinstance(combo, QComboBox):
                    self.loading = True
                    combo.setCurrentIndex(CHANNELS.index(mode))
                    self.loading = False
        if eid in self.saved["follow"]:
            self.saved = dict(self.saved, follow=dict(self.saved["follow"], **{eid: mode}))
        self.changed()

    def save(self):
        problems = self.problems()
        if problems:
            self.bar_note.setText("Not saved: " + " ".join(problems))
            QMessageBox.warning(self, _base.APP_NAME, "Not saved yet:\n\n" + "\n".join(problems))
            return
        self.app.apply_follow(self.values())
        self.saved = self.values()
        self.changed()
        n = len(self.saved["follow"])
        self.app.statusBar().showMessage(f"Saved: {n} entr{'y' if n == 1 else 'ies'} followed. "
                                         "Update all and Download all use these choices.", 8000)


from . import base as _base, config as _config, theme as _theme  # noqa: E402,F401  (used inside functions; imported last)
