# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Which files are wanted, old versions, and process(): one entry, step by step."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone


# --------------------------------------------------------------------------
# Old-version policy (ask / archive / delete)
# --------------------------------------------------------------------------
POLICY = {"mode": "ask"}   # sticky: choosing "A" or "D" at the prompt updates this


def resolve_prune(emu_name, old_version, new_version, existing):
    """Return True to delete old files, False to archive them. Asks the user if needed."""
    mode = POLICY["mode"]
    if mode == "delete":
        return True
    if mode == "archive":
        return False

    names = ", ".join(sorted(p.name for p in existing)[:4])
    more = f" (+{len(existing) - 4} more)" if len(existing) > 4 else ""
    print(f"\n  Older {emu_name} files are on disk ({old_version} -> {new_version}):")
    print(f"    {names}{more}")

    if not sys.stdin.isatty():
        print("  Non-interactive session: archiving old versions "
              "(use --old-versions delete to remove them instead).")
        return False

    print("    [a] Archive them (move to _archive/)    [d] Delete them")
    print("    [A] Archive, and don't ask again        [D] Delete, and don't ask again")
    while True:
        try:
            choice = input("  Choice [a]: ").strip() or "a"
        except EOFError:
            return False
        if choice in ("a", "A", "d", "D"):
            break
        print("  Please enter a, d, A or D.")
    if choice.isupper():
        POLICY["mode"] = "archive" if choice == "A" else "delete"
    return choice.lower() == "d"


# --------------------------------------------------------------------------
# Main logic
# --------------------------------------------------------------------------
def choose_files(assets, oses, formats, partial=False):
    """Step 4 of process(): which files of a release are wanted, going by the OSes, Linux
    package types, extras and CPU types you chose. On its own so that --explain and the
    tests use exactly the rules a real run does.

    First the OS / Linux type / extras filter puts each file in a slot (one OS + package
    type, or one extras category). Then the CPU filter runs per slot. When a slot has no
    build for your CPU types (e.g. only a 32-bit Windows build), everything in it is taken
    rather than nothing - x86 runs on x64 Windows, x64 runs on Apple Silicon via Rosetta.
    Not when partial (Release.partial: one of its repositories or tags couldn't be read):
    the build for your CPU type may only be missing for now, so that slot waits.

    Returns (why, fallbacks, not_wanted):
      why:        {id(asset): ""} for a wanted file, else why it isn't ("macOS not chosen"...)
      fallbacks:  [(OS, [file names])] - slots taken whole because no CPU type matched
      not_wanted: {extras category: number of files} for categories you didn't choose"""
    why, slots, not_wanted = {}, {}, {}
    for a in assets:
        fmt = _classify.linux_format(a.name) if a.os == "Linux" else ""
        if a.extra:                      # extra files: category chosen, OS chosen (or no OS)
            chosen = _classify.SETTINGS["retroarch_cores"] if a.extra == "cores" else a.extra in _classify.SETTINGS["extras"]
            if not chosen:
                not_wanted[a.extra] = not_wanted.get(a.extra, 0) + 1
                why[id(a)] = f"extra file ({_classify.EXTRA_DIRS.get(a.extra, a.extra)}) not chosen"
            elif a.os == "Other" or a.os in oses:
                slots.setdefault((a.os, "extras:" + a.extra), []).append(a)
            else:
                why[id(a)] = f"{a.os} not chosen"
        elif a.os not in oses:
            why[id(a)] = f"{a.os} not chosen"
        elif fmt and fmt not in formats:
            why[id(a)] = f"Linux type {fmt} not chosen"
        else:
            slots.setdefault((a.os, fmt), []).append(a)
    fallbacks = []
    for (os_name, _), items in slots.items():
        ok = {id(a) for a in items if _classify.cpu_wanted(a)}
        if not ok and partial:
            for a in items:
                why[id(a)] = (f"CPU type {_classify.detect_cpu(a.name)} not chosen, and part of the "
                              f"release couldn't be read")
            continue
        if not ok:
            ok = {id(a) for a in items}
            fallbacks.append((os_name, [a.name for a in items]))
        for a in items:
            why[id(a)] = "" if id(a) in ok else f"CPU type {_classify.detect_cpu(a.name)} not chosen"
    return why, fallbacks, not_wanted


def _name_old_builds(emu_dir, records, key):
    """Decide the name each older build gets in _archive, before any of its files goes there:
    its version, or, when _archive already holds another build of that name (a rolling
    "latest" built twice in a day), its version and time. One name for all its files, noted in
    their records ("archive_as") so that a run that was paused goes on with it: the
    keep-last-N limit counts each name as a version, and would delete part of a build that
    had two."""
    builds, taken = {}, set()
    for rp, r in records.items():
        if r.get("key") != key and not r.get("archive_as"):
            builds.setdefault((r.get("key"), r.get("version") or "old"), []).append(rp)
    for rp in records:
        arch = (emu_dir / rp).parent / "_archive"
        if arch.is_dir():
            taken.update(p.name.split("__", 1)[0] for p in arch.iterdir() if "__" in p.name)
    taken.update(_files.safe_name(r["archive_as"]) for r in records.values() if r.get("archive_as"))
    for (_, version), rps in builds.items():
        name = version
        if _files.safe_name(name) in taken:
            times = [(emu_dir / rp).stat().st_mtime for rp in rps if (emu_dir / rp).exists()]
            when = datetime.fromtimestamp(min(times)) if times else datetime.now()
            name, n = f"{version}_{when:%Y-%m-%d_%H%M%S}", 1
            while _files.safe_name(name) in taken:
                n += 1
                name = f"{version}_{when:%Y-%m-%d_%H%M%S}-{n}"
        taken.add(_files.safe_name(name))
        for rp in rps:
            records[rp]["archive_as"] = name


def process(cfg, root, oses, formats, nightly, force, dry_run, rel=None, only=None, progress_cls=None,
            pick=None):
    """Check one emulator (or launcher / tool) for a new release and bring its folder
    up to date.

    cfg:      its entry from EMULATORS / LAUNCHERS / TOOLS
    root:     the folder its own folder goes in (folder_of(): emulators/, launchers/ or
              tools/)
    oses, formats:  the OSes and Linux package types to download
    nightly:  True for the nightly / pre-release channel
    force:    download again even if already up to date
    dry_run:  --check - report only, change nothing
    rel:      an already-fetched release (from fetch_release) - skips asking the source
    pick:     function(release) -> set of filenames, used as `only` (e.g. --this-pc)
    only:     set of asset filenames: download exactly these (OS / format / CPU filters
              are skipped - used by the GUI when you pick a file)
    progress_cls: replaces the terminal Progress bars (the GUI passes its own)

    Returns a status word for the run summary: "updated", "up to date", "update available"
    (dry run), "skipped", "failed" or "no disk space".

    The steps, in order (marked "Step N" below):
      1. Read what is on disk (manifest.json).
      2. Move files saved under the other folder layout.
      3. Ask the download source for its latest release.
      4. Choose the wanted files: OS, Linux format, extras, CPU type.
      5. Compare with what's on disk: which files are current, which to download, and
         which old files the new release replaces.
      6. Nothing new: finish here (unpacking anything still packed). Dry run: report.
      7. Check there is room on the drive.
      8. Ask whether replaced versions are archived or deleted.
      9. Download (several at once); each finished file is moved into place.
     10. If any download failed: keep the old version, stop.
     11. Retire the old version's files and save the manifest.
    The manifest is saved after every finished file, so an interrupted run loses nothing."""
    # Step 1: read what is on disk. The manifest records every file the script saved,
    # per channel: which release it came from, its SHA-256, its OS, where it was unpacked.
    channel = "nightly" if nightly else "stable"
    name = cfg["name"]
    emu_dir = root / name
    manifest = _manifest.load_manifest(emu_dir)
    state = _manifest.channel_state(manifest, channel)
    records = state["files"]                 # rel path -> {"key", "version", "sig", "unpacked"}

    print(f"\n== {name} ({cfg.get('nightly_label', 'nightly') if nightly else channel}) ==")
    # Step 2: files saved under the other folder layout ("in OS folders" vs "all together")
    # are moved first, and the manifest saved straight away.
    before = set(records)
    pending_moves = _manifest.relayout(emu_dir, records, _classify.SETTINGS["layout"], dry_run)
    if not dry_run and set(records) != before:
        manifest[channel] = state
        _manifest.save_manifest(emu_dir, manifest)
    # Step 3: ask the download source for its latest release (the fetcher for cfg["source"]
    # returns a Release: version label, change key, and the list of files).
    if cfg.get("retired"):
        print(f"  No longer available: {cfg['retired']}")
        return "skipped"
    if cfg.get("manual"):
        print(f"  Manual download: {cfg['manual']}")
        return "skipped"
    if rel is None:
        rel = _sources.fetch_release(cfg, nightly)
    if rel is None:
        return "skipped"
    if pick is not None:                 # e.g. --this-pc: choose the files once the release is known
        only = pick(rel)
        if not only:
            print(f"  No build of {rel.version} for this computer ({_thispc.HOST_OS} {_thispc.HOST_CPU})")
            return "skipped"
        print(f"  For this computer: {', '.join(sorted(only))}")
    stable = _manifest.channel_state(manifest, "stable")
    if nightly and (cfg.get("kind") in _folders.SIDE_LISTS or _classify.SETTINGS.get("hoard")) \
            and stable.get("key") == rel.key and stable["files"]:
        # the newest release is the stable one you already have: don't save it twice
        # (launchers and tools; and every emulator in data hoard mode, where both
        # channels are kept)
        print(f"  Newest release is the stable one ({rel.version}) - nothing extra to download")
        return "up to date"

    # Step 4: choose the wanted files.
    def rel_path(a):   # where a file goes, relative to the emulator folder, always with "/"
        return _sources.asset_rel_path(cfg, a, nightly)

    if only is not None:                 # picked by hand: exactly these files
        keep_ids = {id(a) for a in rel.assets if a.name in only}
    else:                                # OS, Linux type, extras, CPU (see choose_files)
        why, fallbacks, not_wanted = choose_files(rel.assets, oses, formats, rel.partial)
        if not_wanted:
            print("    (extra files not selected: "
                  + ", ".join(f"{n} in {_classify.EXTRA_DIRS[c]}" for c, n in not_wanted.items())
                  + " - add them with --select)")
        for os_name, names in fallbacks:
            print(f"    (no {'/'.join(_classify.SETTINGS['cpu'])} build for {os_name}; taking {', '.join(names)})")
        keep_ids = {id(a) for a in rel.assets if not why[id(a)]}

    wanted, seen = [], set()
    for a in rel.assets:
        if id(a) not in keep_ids:
            continue
        rp = rel_path(a)
        if rp not in seen:           # never download two assets to the same path
            seen.add(rp)
            wanted.append((a, rp))
        else:
            print(f"    (skipping {a.name} for {a.os}: a file with the same name is already "
                  f"going to {rp})")
    if not wanted:
        print(f"  Latest {rel.version}: nothing available for {', '.join(oses)}")
        return "skipped"

    # Step 5: compare with what's on disk.
    # Forget files that were removed from disk by hand (they will be downloaded again).
    def on_disk(rp):
        """True if the file is there (or, in a dry run, waiting to be moved there)."""
        return (emu_dir / rp).exists() or (rp in pending_moves and (emu_dir / pending_moves[rp]).exists())
    for rp in [rp for rp in records if not on_disk(rp)]:
        del records[rp]

    # Which wanted files are already current? Same release key, or the very same upload
    # (matching sig) carried over into a newer release - e.g. one RPCS3 platform repo
    # updated but the others didn't. Those just get their record refreshed.
    todo = []
    for a, rp in wanted:
        r = records.get(rp)
        current = r is not None and (r.get("key") == rel.key or (a.sig and r.get("sig") == a.sig))
        if current and _download.saved_web_page(emu_dir / rp):
            # e.g. PPSSPP files saved by older versions of this script, which got
            # SourceForge's "download will start shortly" page instead of the file
            print(f"    ({rp} on disk is a web page, not the real file - downloading it again)")
            _logs.LOG.warning(f"{name}: {rp} on disk was a web page; downloading again")
            current = False
            r.pop("unpacked", None)
        if current and not force:
            records[rp] = dict(r, key=rel.key, version=rel.version, sig=a.sig, os=a.os)   # keeps "sha256"
            records[rp].pop("archive_as", None)      # (part of the new release now)
        else:
            todo.append((a, rp))

    # Old files: from another release, in a slot (OS / Linux format) this release delivers to.
    groups = {_manifest.file_group(rp, a.os) for a, rp in wanted}
    old = [rp for rp, r in records.items()
           if r.get("key") != rel.key and _manifest.file_group(rp, _manifest.record_os(rp, r)) in groups]
    if only is not None or rel.partial:
        # Hand-picked files only replace older files of the same CPU type in their slot,
        # e.g. downloading the arm64 build leaves your older x64 build alone. The same when
        # part of the release couldn't be read (one of RPCS3's repositories): the x64 build
        # may be missing from the list, not replaced.
        picked = {(_manifest.file_group(rp, a.os), _classify.detect_cpu(a.name)) for a, rp in wanted}
        old = [rp for rp in old
               if (_manifest.file_group(rp, _manifest.record_os(rp, records[rp])), _classify.detect_cpu(rp.rsplit("/", 1)[-1])) in picked]

    # Current downloads that still need unpacking (unpacking was just switched on, or the
    # unpacked folder was removed).
    todo_rps = {rp for _, rp in todo}
    to_unpack = [rp for _, rp in wanted
                 if _classify.SETTINGS["unpack"] and rp not in todo_rps and _unpack.archive_stem(rp)
                 and not _manifest.file_group(rp)[1].startswith("extras:")
                 and not (records[rp].get("unpacked") and (emu_dir / records[rp]["unpacked"]).exists())]

    def write_state():
        """Save this channel's state (release, files, time of check) to manifest.json."""
        manifest[channel] = {"version": rel.version, "key": rel.key, "files": records,
                             "checked": datetime.now(timezone.utc).isoformat()}
        _manifest.save_manifest(emu_dir, manifest)

    def try_unpack(rp):
        """Unpack a downloaded archive next to it; a failure is reported, not fatal."""
        try:
            folder = _unpack.unpack(emu_dir / rp)
        except Exception as e:
            print(f"    (couldn't unpack {rp.rsplit('/', 1)[-1]}: {e})")
            _logs.LOG.warning(f"{name}: couldn't unpack {rp}: {e}")
            return
        records[rp]["unpacked"] = folder.relative_to(emu_dir).as_posix()
        print(f"    unpacked -> {records[rp]['unpacked']}/")

    # Step 6: nothing new to download and nothing to retire: up to date.
    if not todo and not old:
        if to_unpack and not dry_run:
            for rp in to_unpack:
                try_unpack(rp)
        elif to_unpack:
            print(f"    (would unpack {len(to_unpack)} file(s))")
        print(f"  Up to date: {rel.version}")
        if not dry_run:
            write_state()
        return "up to date"

    # Something to do. A dry run (--check) reports it and stops here.
    old_versions = sorted({records[rp].get("version") or "old" for rp in old})
    old_label = ", ".join(old_versions) or "none"
    print(f"  {'Available' if dry_run else 'Updating'}: {old_label} -> {rel.version}")
    for a, _ in todo:
        print(f"    [{a.os}] {a.name}")
    if dry_run:
        if old:
            print(f"    (would retire {len(old)} older file(s))")
        room = _files.check_disk_space(emu_dir, todo)
        if room:
            print(f"    !! {room}")
        return "update available"

    # Step 7: make sure the downloads fit on the disk before starting any of them.
    room = _files.check_disk_space(emu_dir, todo)
    if room:
        print(f"  !! {room} - skipped. Free up space and run again.")
        _logs.LOG.error(f"{name}: {room}")
        return "no disk space"

    # Step 8: archive or delete the versions being replaced? (asks, unless decided already)
    prune = resolve_prune(name, old_label, rel.version, [emu_dir / rp for rp in old]) \
        if old else False
    if not prune:
        _name_old_builds(emu_dir, records, rel.key)

    def finish(a, rp, part):
        """Move a finished download into place (retiring the file it replaces, if it has
        the same name), record it in the manifest with its SHA-256, and unpack it."""
        prev = records.get(rp)
        prev_ver = (prev or {}).get("archive_as") or (prev or {}).get("version") or "old"
        part, sha256 = part
        # The same release downloaded again (--force): its unpacked folder is this very
        # version, and may hold saves and settings (portable emulators), so it stays as it
        # is - not retired to _archive as if it were older. (To unpack afresh, delete it.)
        keep_unpacked = prev and prev.get("key") == rel.key and prev.get("unpacked") \
            and (emu_dir / prev["unpacked"]).exists()
        if prev and prev.get("unpacked") and not keep_unpacked:
            _files.archive_or_delete(emu_dir / prev["unpacked"], prev_ver, prune)
        final = emu_dir / rp
        if prev is not None and prev.get("key") != rel.key and final.exists():
            _files.archive_or_delete(final, prev_ver, prune, prev.get("sha256"))   # same filename as the old version
        part.replace(final)
        if a.os == "Linux" and os.name != "nt" and not a.extra and \
                (final.name.lower().endswith(".appimage") or "." not in final.name):
            final.chmod(0o755)               # AppImages / bare Linux programs: make them runnable
        records[rp] = {"key": rel.key, "version": rel.version, "sig": a.sig, "os": a.os,
                       "sha256": sha256}
        _logs.LOG.info(f"{name}: downloaded {rp} ({rel.version})")
        if keep_unpacked:
            records[rp]["unpacked"] = prev["unpacked"]
            print(f"    (kept the unpacked folder {prev['unpacked']}/ - delete it to unpack afresh)")
        elif _classify.SETTINGS["unpack"] and _unpack.archive_stem(rp) and not a.extra:
            try_unpack(rp)
        write_state()                # progress is saved after every file

    # Step 9: download. Each file goes to <name>.part first and is verified there
    # (download_part); finish() then moves it into place.
    failed = 0
    jobs = max(1, min(_classify.SETTINGS["jobs"], len(todo)))
    with (progress_cls or _download.Progress)([a.size for a, _ in todo]) as progress:
        if jobs == 1:
            for a, rp in todo:
                try:
                    finish(a, rp, _download.download_part(a, (emu_dir / rp).parent, progress))
                except Exception as e:
                    failed += 1
                    print(f"    !! failed {a.name}: {e}")
                    _logs.LOG.error(f"{name}: failed {rp}: {e}")
        else:
            # Downloads run in parallel; everything that touches the folders or the
            # manifest (finish) runs here, one file at a time.
            with ThreadPoolExecutor(jobs) as pool:
                futures = {pool.submit(_download.download_part, a, (emu_dir / rp).parent, progress): (a, rp)
                           for a, rp in todo}
                for fut in as_completed(futures):
                    a, rp = futures[fut]
                    try:
                        finish(a, rp, fut.result())
                    except Exception as e:
                        failed += 1
                        print(f"    !! failed {a.name}: {e}")
                        _logs.LOG.error(f"{name}: failed {rp}: {e}")

    for rp in to_unpack:
        try_unpack(rp)

    # Step 10: if anything failed, the old version stays: a half-updated emulator is
    # worse than an old one. The next run retries (and resumes partial downloads).
    if failed:
        print(f"  {failed} file(s) failed. Older files were kept; run again to retry.")
        write_state()
        return "failed"

    # Step 11: everything for the new release is in place: now retire the old version.
    for rp in old:
        r = records.get(rp)
        if r is not None and r.get("key") != rel.key:      # not replaced in place above
            ver = r.get("archive_as") or r.get("version") or "old"
            if r.get("unpacked"):
                _files.archive_or_delete(emu_dir / r["unpacked"], ver, prune)
            _files.archive_or_delete(emu_dir / rp, ver, prune, r.get("sha256"))
            del records[rp]
    write_state()
    print(f"  Done: {rel.version} ({len(wanted)} file(s))")
    _logs.LOG.info(f"{name} ({channel}): updated {old_label} -> {rel.version}, "
             f"{len(todo)} file(s) downloaded")
    return "updated"


from . import classify as _classify, download as _download, files as _files, folders as _folders, logs as _logs, manifest as _manifest, sources as _sources, thispc as _thispc, unpack as _unpack  # noqa: E402,F401  (used inside functions; imported last)
