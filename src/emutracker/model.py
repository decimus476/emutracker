# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Data types: Asset (one file of a release) and Release."""
import os
from dataclasses import dataclass, field


# --------------------------------------------------------------------------
# Data types
# --------------------------------------------------------------------------
@dataclass
class Asset:
    """One downloadable file in a release.

    name: filename; url: where to get it; os: Windows / Linux / macOS / Android / iOS / Other;
    size: bytes (0 = unknown); digest: "sha256:..." or "md5:..." from the host, if given;
    sig: identifies this exact upload (digest, or upload time + size, or ETag), so an
    unchanged file is recognised even in a newer release; extra: extras category, or "".
    """
    name: str
    url: str
    os: str
    size: int = 0
    digest: str = ""          # e.g. "sha256:abcd..." when the host provides it
    sig: str = ""             # identifies this exact file (digest, timestamp+size, ETag...);
                              # an unchanged sig means the file on disk is still current
    extra: str = ""           # "" for the emulator itself, else an EXTRA_TYPES category


@dataclass
class Release:
    """What a fetcher returns for a source's latest release.

    version: label shown to you and used to name archived files; key: changes whenever
    the release changes (so the script knows it is new); assets: its files.
    """
    version: str              # human readable
    key: str                  # changes whenever the files change
    assets: list = field(default_factory=list)
    notes: str = ""           # release notes (Markdown on GitHub / Forgejo / GitLab), if the host gives any
    date: str = ""            # release date, YYYY-MM-DD, if known
    url: str = ""             # this release's own page, if known
    partial: bool = False     # True: some of its repositories / tags couldn't be read, so files
                              # may be missing from assets that are still current


NOTES_LIMIT = 20_000          # characters of release notes kept (some changelogs are huge)


def _notes(text):
    """Release notes, cut down to NOTES_LIMIT characters."""
    text = (text or "").strip().replace("\r\n", "\n")
    if len(text) > NOTES_LIMIT:
        text = text[:NOTES_LIMIT].rstrip() + "\n\n*(cut short - see the release page for the rest)*"
    return text
