# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""What's on disk compared with the latest release."""
from __future__ import annotations

import threading
from pathlib import Path


HERE = Path(__file__).resolve().parent.parent  # src/emutracker
PROJECT = HERE.parent.parent                    # the folder with emutracker_gui.py and assets/
from .. import tracker as T  # noqa: E402


# --------------------------------------------------------------------------
# What's on disk vs. the latest release
# --------------------------------------------------------------------------
_CPU_LOCK = threading.Lock()


def channel_records(entry, root, nightly):
    if not root:
        return {}
    manifest = T.load_manifest(entry.folder(root))
    return T.channel_state(manifest, "nightly" if nightly else "stable")["files"]


def _current(rec, rel, a=None):
    sigs = {a.sig} if a is not None else {x.sig for x in rel.assets}
    return rec.get("key") == rel.key or (rec.get("sig") and rec.get("sig") in sigs - {""})


def asset_state(entry, rel, a, records, root, nightly):
    """("have", version) / ("old", version) / ("", "") for one file of the latest release."""
    rp = T.asset_rel_path(entry.cfg, a, nightly)
    rec = records.get(rp)
    if rec and (entry.folder(root) / rp).exists() and _current(rec, rel, a):
        return "have", rec.get("version", "")
    slot, cpu = T.file_group(rp, a.os), T.detect_cpu(a.name)
    for p, r in records.items():
        if T.file_group(p, T.record_os(p, r)) == slot and not _current(r, rel) \
                and T.detect_cpu(p.rsplit("/", 1)[-1]) == cpu:
            return "old", r.get("version", "")
    return "", ""


ALL_FILES = "*all*"          # queue "names" meaning: every build of the latest release
ALL_WITH_EXTRAS = "*all+extras*"   # ... plus the extra files (data hoard mode)


def wanted_names(rel, cfg, extras=False):
    """The files "every build" (Download all, data hoards) means with the Follow tab's choices:
    its operating systems, Linux package types and CPU types, by the command line's rules
    (T.choose_files: a system with no build for your CPU types gets the builds it has).
    extras: also the extra files (source code, debug symbols...) for those systems, and
    the ones not tied to one."""
    oses = list(cfg["show_oses"])
    plain = [a for a in rel.assets if not a.extra]
    with _CPU_LOCK:                        # choose_files reads the CPU types from T.SETTINGS
        T.SETTINGS["cpu"] = list(cfg.get("cpu") or T.CPU_TYPES)
        why, _, _ = T.choose_files(plain, oses, list(cfg.get("formats") or T.LINUX_FORMATS),
                                    rel.partial)
    names = {a.name for a in plain if not why.get(id(a))}
    if extras:
        names |= {a.name for a in rel.assets if a.extra and (a.os in oses or a.os == "Other")}
    return names


def _cpu_fits(old, new):
    """Whether a build for CPU type `new` can replace one for `old` (T.detect_cpu's answers): the
    same type, or a name that doesn't say, or a macOS build for both (universal)."""
    return old == new or None in (old, new) \
        or "universal" in (old, new) and {old, new} <= {"universal", "x64", "arm64"}


def outdated_names(entry, rel, records, nightly):
    """Files of the latest release that replace older files on disk (one per old file). Never
    one for another CPU type: a release without a build for yours has no update for it."""
    names = set()
    for rp, rec in records.items():
        if _current(rec, rel):
            continue
        os_name = T.record_os(rp, rec)
        slot = T.file_group(rp, os_name)
        old_name = rp.rsplit("/", 1)[-1]
        old_cpu, old_ext = T.detect_cpu(old_name), old_name.lower().rsplit(".", 1)[-1]
        cands = [a for a in rel.assets
                 if a.os == os_name and T.file_group(T.asset_rel_path(entry.cfg, a, nightly), a.os) == slot
                 and _cpu_fits(old_cpu, T.detect_cpu(a.name))]
        if not cands:
            continue

        def score(a):
            return ((T.asset_rel_path(entry.cfg, a, nightly) == rp) * 4
                    + (T.detect_cpu(a.name) == old_cpu) * 2
                    + (a.name.lower().rsplit(".", 1)[-1] == old_ext))
        names.add(max(cands, key=score).name)
    return names
