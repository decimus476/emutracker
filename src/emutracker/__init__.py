# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Emu Tracker: downloads the newest releases of emulators, launchers and tools from their
official release pages and archives old versions (the download files; it installs nothing).

    tracker   everything but the window: the emulator list, sources, downloads, folders, the
              command line (standard library only)
    gui       the desktop app (PySide6)

Start them with emutracker.py / emutracker_gui.py in the project folder."""

__version__ = "1.12.1"        # the one place the version is set (packaging/release.sh changes it)
