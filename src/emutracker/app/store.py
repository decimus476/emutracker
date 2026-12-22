# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""ReleaseStore: the latest release of every entry, cached (releases.json)."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict
from pathlib import Path


HERE = Path(__file__).resolve().parent.parent  # src/emutracker
PROJECT = HERE.parent.parent                    # the folder with emutracker_gui.py and assets/
from .. import tracker as T  # noqa: E402


# --------------------------------------------------------------------------
# Cached release data (~/.cache/emutracker/releases.json)
# --------------------------------------------------------------------------
class ReleaseStore:
    """The latest release of every entry and channel, as last checked - kept in memory and saved
    to releases.json in the cache folder, so the app shows them at once on the next start."""
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {}           # "<entry id>|<channel>" -> {"rel", "error", "fetched"}
        try:
            raw = json.loads(_config.RELEASE_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        for k, v in raw.items():
            try:
                r = v.get("rel")
                rel = T.Release(r["version"], r["key"], [T.Asset(**a) for a in r["assets"]],
                                notes=r.get("notes", ""), date=r.get("date", ""),
                                url=r.get("url", ""), partial=bool(r.get("partial"))) if r else None
                # saved by a version without release notes / dates: check it again at start-up
                fetched = v.get("fetched", 0) if not r or "notes" in r else 0
                self.data[k] = {"rel": rel, "error": v.get("error", ""), "fetched": fetched}
            except (KeyError, TypeError):
                continue

    @staticmethod
    def _k(eid, nightly):
        return f"{eid}|{'nightly' if nightly else 'stable'}"

    def get(self, eid, nightly):
        with self.lock:
            return self.data.get(self._k(eid, nightly))

    def put(self, eid, nightly, rel, error, keep_last=False):
        """Remember a check's result (release or error) and save the whole cache to disk.
        keep_last: the check failed, so the release found before (if any) is still the latest
        known; it stays, with the error beside it."""
        with self.lock:
            if rel is None and keep_last:
                rel = (self.data.get(self._k(eid, nightly)) or {}).get("rel")
            self.data[self._k(eid, nightly)] = {"rel": rel, "error": error, "fetched": time.time()}
            snapshot = {k: {"rel": asdict(v["rel"]) if v["rel"] else None, "error": v["error"],
                            "fetched": v["fetched"]} for k, v in self.data.items()}
        try:
            T.write_safely(_config.RELEASE_CACHE, json.dumps(snapshot))   # (a temporary file per thread)
        except OSError:
            pass

    def oldest(self, pairs):
        """The oldest check time among (entry, nightly) pairs (0 = never checked)."""
        ages = [(self.get(e.id, n) or {}).get("fetched", 0) for e, n in pairs]
        return min(ages, default=0)


from . import config as _config  # noqa: E402,F401  (used inside functions; imported last)
