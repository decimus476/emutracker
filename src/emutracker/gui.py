#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
# Emu Tracker is free software under the GNU General Public License, version 3 or later;
# it comes with NO WARRANTY. See the LICENSE file for details.
"""Emu Tracker's retro (SNES-styled) desktop app: the index of its modules in app/.

Run it:
    python3 emutracker_gui.py    (from the project folder, after: pip install PySide6;
                                  optional: certifi, py7zr)
    nix run .                    (NixOS / Nix, from the project folder)
    emutracker                   (when installed from a package)

Every name the modules define can be reached here (gui.MainWindow, gui.pick_file...), always
live: reading gui.X reads it from the module that owns it, and setting gui.X (as the tests do)
sets it there. tracker (the backend, as T) does all the real work.

    app/base         names, resources (assets/), bundled-build helpers, open_url
    app/dialogs      file and folder pickers (the desktop's own where possible)
    app/config       where the app keeps its files; Config (gui.json) and its defaults
    app/entry        Entry: one emulator, launcher or tool as the app sees it
    app/store        ReleaseStore: the latest release of everything, cached
    app/ondisk       what's on disk compared with the latest release
    app/bridge       Bridge (signals from worker threads), the Activity log stream, progress
    app/worker       Worker: release checks, downloads, icons, disk use, in the background
    app/theme        colours and themes, the stylesheet, icons, small widget helpers, Banner, StatusBar
    app/card         Card: one entry on its page
    app/listpage     ListPage: the Emulators / Launchers / Tools tabs
    app/settings     SettingsPage
    app/panel        BottomPanel: the download queue and Activity log
    app/notes        NotesDialog: release notes; AppNotesDialog: Emu Tracker's own
    app/filesdialog  FilesDialog: an entry's files (Files), deleting them
    app/customdialog CustomDialog: + Custom
    app/window       MainWindow, check_data_folder, main()
"""
import importlib
import types

# The standard library, as the code before the split imported it (tests reach some of it
# through here, e.g. tracker.subprocess.run)

import contextlib
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from itertools import count
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl, QVariantAnimation, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QImage,
                           QImageReader, QPainter, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter,
                               QStackedWidget, QTableWidget, QTabWidget, QTextBrowser, QVBoxLayout,
                               QWidget)

HERE = Path(__file__).resolve().parent         # src/emutracker
PROJECT = HERE.parent.parent                    # the folder with emutracker_gui.py and assets/
from . import __version__  # noqa: E402
from . import tracker as T  # noqa: E402

for _m in "base, dialogs, config, entry, store, ondisk, bridge, worker, theme, card, listpage, settings, panel, notes, filesdialog, customdialog, window".split(", "):
    importlib.import_module(f"{__package__}.app.{_m}")

_OWNER = {
    'ALL_FILES': 'ondisk',
    'ALL_WITH_EXTRAS': 'ondisk',
    'APP_ID': 'base',
    'APP_NAME': 'base',
    'APP_REPO': 'base',
    'AUTO_CHECK_AFTER': 'config',
    'AppNotesDialog': 'notes',
    'Banner': 'theme',
    'BottomPanel': 'panel',
    'Bridge': 'bridge',
    'C': 'theme',
    'CACHE_DIR': 'config',
    'CHANGELOG_HEADING': 'notes',
    'CHANNEL_MODES': 'card',
    'COLLECTIONS': 'config',
    'CONFIG_DIR': 'config',
    'CONFIG_FILE': 'config',
    'CURRENT_THEME': 'theme',
    'Card': 'card',
    'Config': 'config',
    'CustomDialog': 'customdialog',
    'DEFAULTS': 'config',
    'DEFAULT_THEME': 'theme',
    'DEFS_CACHE': 'config',
    'Entry': 'entry',
    'FACE_COLORS': 'theme',
    'FOLDER_DIRS': 'config',
    'FOLDER_TITLES': 'config',
    'FOLDER_WHAT': 'config',
    'FRESH_FOR_DOWNLOAD': 'config',
    'FROZEN': 'base',
    'GTK_DESKTOPS': 'dialogs',
    'GuiStream': 'bridge',
    'HOST_CPU': 'config',
    'HOST_OS': 'config',
    'ICON_DIR': 'config',
    'JobCancelled': 'bridge',
    'JobRow': 'panel',
    'ListPage': 'listpage',
    'MainWindow': 'window',
    'NATIVE_DIALOG_THEMES': 'dialogs',
    'FilesDialog': 'filesdialog',
    'NotesDialog': 'notes',
    'OLD_APP_IDS': 'base',
    'OS_COLORS': 'theme',
    'OWN_ICON_HELP': 'theme',
    'OWN_ICON_MIN': 'theme',
    'OWN_ICON_SIZE': 'theme',
    'PROJECT_CACHE': 'config',
    'PROJECT_RECHECK': 'config',
    'RELEASE_CACHE': 'config',
    'REMOTE_CHECK_EVERY': 'config',
    'ReleaseStore': 'store',
    'SNES': 'theme',
    'SettingsPage': 'settings',
    'StatusBar': 'theme',
    'THEMES': 'theme',
    'TITLE_FONT': 'theme',
    'TRIVIA_EVERY': 'theme',
    'USAGE': 'window',
    'USER_ICON_DIR': 'config',
    'Worker': 'worker',
    '_clean_process_env': 'dialogs',
    '_current': 'ondisk',
    '_dialog_tool': 'dialogs',
    '_esc': 'card',
    '_get': 'worker',
    '_html_to_markdown': 'notes',
    '_native_dialogs': 'dialogs',
    '_portal_has_file_chooser': 'dialogs',
    '_rgb': 'theme',
    '_run_dialog_tool': 'dialogs',
    '_short': 'card',
    '_theme_keys': 'dialogs',
    '_use_bundled_certs': 'base',
    'app_repo': 'config',
    'apply_theme': 'theme',
    'asset_state': 'ondisk',
    'best_for_this_pc': 'config',
    'build_theme': 'theme',
    'channel_records': 'ondisk',
    'check_data_folder': 'window',
    'chip': 'theme',
    'choose_platform_theme': 'dialogs',
    'clear_layout': 'theme',
    'config_dirs': 'config',
    'face': 'theme',
    'flat': 'theme',
    'image_patterns': 'theme',
    'largest_frame': 'theme',
    'letter_icon': 'theme',
    'light_palette': 'theme',
    'linux_distro': 'config',
    'linux_order': 'config',
    'load_title_font': 'theme',
    'load_trivia': 'theme',
    'main': 'window',
    'make_arrows': 'theme',
    'make_own_icon': 'theme',
    'make_progress_cls': 'bridge',
    'mix': 'theme',
    'notes_markdown': 'notes',
    'open_url': 'dialogs',
    'outdated_names': 'ondisk',
    'own_icon_path': 'theme',
    'pick_directory': 'dialogs',
    'pick_file': 'dialogs',
    'pick_font': 'theme',
    'pick_json_file': 'dialogs',
    'repolish': 'theme',
    'resource': 'base',
    'scaled_icon': 'theme',
    'scroll_to_changelog': 'notes',
    'set_data_dirs': 'config',
    'show_in_folder': 'filesdialog',
    'small': 'theme',
    'stylesheet': 'theme',
    'version_tuple': 'config',
    'wanted_names': 'ondisk',
}


class _Index(types.ModuleType):
    """Reads, writes and deletes of a name go to the module that owns it."""
    def __getattr__(self, name):
        if name in _OWNER:
            return getattr(sys.modules[f"{__package__}.app.{_OWNER[name]}"], name)
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name in _OWNER:
            setattr(sys.modules[f"{__package__}.app.{_OWNER[name]}"], name, value)
        else:
            super().__setattr__(name, value)

    def __delattr__(self, name):
        if name in _OWNER:
            delattr(sys.modules[f"{__package__}.app.{_OWNER[name]}"], name)
        else:
            super().__delattr__(name)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(_OWNER))


sys.modules[__name__].__class__ = _Index


if __name__ == "__main__":                 # python3 -m emutracker.gui
    importlib.import_module(f"{__package__}.app.window").main()
