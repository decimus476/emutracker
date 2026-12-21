# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Reference files in the emulators folder: emulators.txt and README.txt."""
import os
import textwrap
from datetime import datetime


# --------------------------------------------------------------------------
# Reference files in the root folder: emulators.txt and README.txt
# --------------------------------------------------------------------------
SYSTEMS_FILE = "emulators.txt"
OLD_SYSTEMS_FILE = "Emulators.txt"      # its name in earlier versions
README_FILE = "README.txt"
OLD_COMMANDS_FILE = "Commands.txt"      # what README.txt was called in older versions


def local_info(root, cfg):
    """(version text, OSes text) for what is on disk, from the emulator's manifest."""
    manifest = _manifest.load_manifest(root / cfg["name"])
    versions, oses = [], set()
    for channel in ("stable", "nightly"):
        if channel not in manifest:
            continue
        files = _manifest.channel_state(manifest, channel)["files"]
        if not files:
            continue
        oses |= {_manifest.record_os(rp, r) for rp, r in files.items()}
        v = ", ".join(sorted({r.get("version") or "?" for r in files.values()}))
        versions.append(v + (f" ({cfg.get('nightly_label', 'nightly')})" if channel == "nightly" else ""))
    return "; ".join(versions), ", ".join(o for o in _common.ALL_OSES if o in oses)


def _table_row(cells, widths, wrap_last):
    """One table row; the last column wraps onto extra lines."""
    head = "".join(f"{c:<{w}}" for c, w in zip(cells[:-1], widths))
    lines = textwrap.wrap(cells[-1], wrap_last) or [""]
    return [head + lines[0]] + [" " * len(head) + l for l in lines[1:]]


def _clip(text, width):
    """Shorten text to fit a column, ending in '...'."""
    return text if len(text) < width - 1 else text[:width - 4] + "..."


def write_systems_file(root, selected, sel):
    """<root>/emulators.txt - your emulators (version, OSes on disk, systems), the ones
    you could add, and which emulators cover each system."""
    width = 120
    mine = sorted(selected, key=lambda k: _lists.EMULATORS[k]["name"].lower())
    others = sorted((k for k in _lists.EMULATORS if k not in selected), key=lambda k: _lists.EMULATORS[k]["name"].lower())
    lines = ["Emulators, launchers and tools tracked by emutracker.py",
             f"Updated {datetime.now():%Y-%m-%d %H:%M}"]
    if sel:
        lines.append(f"Downloading for: {', '.join(sel['oses'])}"
                     + (f"   (Linux: {', '.join(sel['linux_formats'])})" if "Linux" in sel["oses"] else ""))
        lines.append(f"CPU types: {', '.join(sel['cpu'])}   |   "
                     f"Archive keeps: {sel['keep_archived'] or 'all'} old version(s)   |   "
                     f"Unpack downloads: {'yes' if sel['unpack'] else 'no'}")
        lines.append("Extra files: " + (", ".join(_classify.EXTRA_DIRS[e] for e in sel["extras"]) or "none")
                     + "   |   Folders: " + ("one per OS" if sel["layout"] == "by_os" else
                                             "all files together in each emulator's folder"))
        if "retroarch" in selected:
            lines.append(f"RetroArch cores bundle: {'yes' if sel['retroarch_cores'] else 'no'}")
    else:
        lines.append("No saved selection - every emulator is checked. Run with --select to choose.")

    bad = _health.failing_sources(root)
    if bad:
        lines += ["", "", f"!! SOURCES THAT KEEP FAILING ({len(bad)}) - failed {_health.FAIL_ALERT}+ runs in a row;"
                  " the download may have moved", ""]
        for nm, st in bad:
            lines += _table_row([nm, f"{st['fails']} runs since {st.get('since', '?')[:10]}",
                                 st.get("error", "?")], [20, 26], width - 46)

    w = [20, 26, 24]
    lines += ["", "", f"YOUR EMULATORS ({len(mine)})", ""]
    lines += _table_row(["Emulator", "Version", "Downloaded for", "Systems"], w, width - sum(w))
    lines += _table_row(["--------", "-------", "--------------", "-------"], w, width - sum(w))
    for k in mine:
        cfg = _lists.EMULATORS[k]
        version, oses = local_info(root, cfg)
        systems = ", ".join(cfg.get("systems") or ["?"]) + (f"  [{cfg['note']}]" if cfg.get("note") else "")
        lines += _table_row([cfg["name"], _clip(version or "not downloaded yet", w[1]),
                             _clip(oses or "-", w[2]), systems], w, width - sum(w))

    if others:
        lines += ["", "", f"ALSO AVAILABLE ({len(others)}) - run with --select to add", ""]
        lines += _table_row(["Emulator", "Systems"], w[:1], width - w[0])
        lines += _table_row(["--------", "-------"], w[:1], width - w[0])
        for k in others:
            cfg = _lists.EMULATORS[k]
            systems = ", ".join(cfg.get("systems") or ["?"]) + (f"  [{cfg['note']}]" if cfg.get("note") else "")
            lines += _table_row([cfg["name"], systems], w[:1], width - w[0])

    for kind, side in _folders.SIDE_LISTS.items():         # launchers, then tools
        lines += _side_tables(root, kind, side, (sel or {}).get(side["sel"]) or {}, width)

    by_system = {}
    for k in sorted(_lists.EMULATORS, key=lambda k: _lists.EMULATORS[k]["name"].lower()):
        for s in _lists.EMULATORS[k].get("systems") or []:
            by_system.setdefault(s, []).append(_lists.EMULATORS[k]["name"] + ("*" if k in selected else ""))
    col = max(len(s) for s in by_system) + 3
    lines += ["", "", "BY SYSTEM  (* = one of your emulators)", ""]
    lines += _table_row(["System", "Emulators"], [col], width - col)
    lines += _table_row(["------", "---------"], [col], width - col)
    for s in sorted(by_system):
        lines += _table_row([s, ", ".join(by_system[s])], [col], width - col)

    root.mkdir(parents=True, exist_ok=True)
    # Older versions wrote "Emulators.txt". Remove it first: on Windows and macOS file
    # names ignore case, so writing "emulators.txt" would keep the old capital E.
    if OLD_SYSTEMS_FILE in os.listdir(root):
        (root / OLD_SYSTEMS_FILE).unlink()
    _common.write_safely(root / SYSTEMS_FILE, "\n".join(lines) + "\n")


def _side_tables(root, kind, side, chosen, width):
    """emulators.txt lines for the launchers or tools: the ones you chose (version on
    disk, OSes, which releases you follow), then the ones you could add."""
    table, title = side["table"], side["what"].upper()         # e.g. ROM TOOLS
    column = side["one"][0].upper() + side["one"][1:]         # e.g. tool
    by_name = sorted(table, key=lambda k: table[k]["name"].lower())
    base = _folders.folder_of(root, kind)
    lw = [20, 26, 24]
    lines = ["", "", f"YOUR {title} ({len(chosen)})  - in {side['dir']}/", ""]
    if chosen:
        lines += _table_row([column, "Version", "Downloaded for", "About"], lw, width - sum(lw))
        lines += _table_row(["-" * len(column), "-------", "--------------", "-----"], lw, width - sum(lw))
        for k in (k for k in by_name if k in chosen):
            cfg = table[k]
            version, oses = local_info(base, cfg)
            if not version:
                version = "manual download" if cfg.get("manual") else "not downloaded yet"
            about = f"{cfg['about']}  [{cfg['platforms']}; versions: {chosen[k]}]"
            lines += _table_row([cfg["name"], _clip(version, lw[1]), _clip(oses or "-", lw[2]), about],
                                lw, width - sum(lw))
    else:
        lines.append("None selected - run with --select to add some.")
    others = [k for k in by_name if k not in chosen]
    if others:
        lines += ["", "", f"{title} ALSO AVAILABLE ({len(others)}) - run with --select to add", ""]
        lines += _table_row([column, "Runs on", "About"], [20, 26], width - 46)
        lines += _table_row(["-" * len(column), "-------", "-----"], [20, 26], width - 46)
        for k in others:
            cfg = table[k]
            lines += _table_row([cfg["name"], cfg["platforms"], cfg["about"]
                                 + ("  (manual download)" if cfg.get("manual") else "")], [20, 26], width - 46)
    return lines


def readme_text():
    """The text of README.txt: what the script does and every command and option."""
    keys = sorted(_lists.EMULATORS, key=lambda k: _lists.EMULATORS[k]["name"].lower())
    key_lines = [f"    {k:<18} {_lists.EMULATORS[k]['name']}" for k in keys]

    def side_lines(table):
        """'key  Name  runs on' for each launcher / tool, for the --only lists."""
        return "\n".join(f"    {k:<18} {table[k]['name']:<17} {table[k]['platforms']}"
                         + ("  (manual download)" if table[k].get("manual") else "")
                         for k in sorted(table, key=lambda k: table[k]["name"].lower()))
    return f"""emutracker.py: read me
======================

emutracker.py downloads the newest releases of emulators (and launchers / frontends, and tools)
from their official release pages as they come out. It collects the download files; it doesn't
install or update the programs themselves. When a new version comes out, the version
it replaces is moved to an _archive folder (or deleted, if you prefer), so you build
up an archive of every version you have downloaded.

This file lists every command and option. It is rewritten each time the script runs.


HOW TO RUN IT
-------------
Run these from the folder that contains emutracker.py. On Windows use "py" or
"python" instead of "python3" if that is how Python is installed.

The first time you run the script it asks which emulators, operating systems and
Linux package types you want, and saves your answers in {_folders.EMULATORS_DIR}/{_selection.SELECTION_FILE}.
Later runs use that selection without asking.


EVERYDAY USE
------------
  python3 emutracker.py
      Check every selected emulator and download anything new.

  python3 emutracker.py --check
      Dry run: show what is new without downloading anything.

  python3 emutracker.py --list
      Show which versions you have on disk, and any download source that has
      been failing.

  python3 emutracker.py --verify
      Check every downloaded and archived file against the SHA-256 checksum
      recorded when it was downloaded. Reports files that are MISSING or whose
      contents CHANGED (disk errors, accidental edits). Files that have no
      checksum yet get one recorded, so they are checked from then on.
      Downloads nothing. Worth running every few months on an archive.

  python3 emutracker.py --usage
      Show how much space each emulator uses: current files and old versions.

  python3 emutracker.py --trim --keep 3
      Remove all but the last 3 old versions from every _archive folder now
      (the limit otherwise applies only when another version is archived).
      Add --check to see how much it would free first.

  python3 emutracker.py --this-pc
      Download only the one build of each emulator that fits this computer
      (its OS, CPU and, on Linux, your distribution's package type).

  python3 emutracker.py --explain --only pcsx2
      Show how each file of PCSX2's latest release is sorted (OS, Linux package
      type, CPU type, extras) and whether a run would download it - and if not,
      why. Marks the one file that fits this computer best. Downloads nothing.
      Useful when a file is missed or lands in the wrong folder.

  python3 emutracker.py --add-github "My Emulator" owner/repo
  python3 emutracker.py --add-link "My Emulator" <download link> [<link> ...]
      Add your own emulator (saved in custom_emulators.json; the app shows it
      too). Then download it with --only custom_my_emulator (--list-keys shows
      every name). Add --add-as launcher or --add-as tool to add a launcher or
      tool instead (custom_launchers.json / custom_tools.json).

  python3 emutracker.py --select
      Change your saved choices: emulators, OSes, Linux package types, CPU types,
      folder layout (one folder per OS, or all files together), how many archived
      versions to keep, whether to unpack downloads, and which extra files to keep
      (libretro cores, servers, source code, debug symbols...), whether to
      download RetroArch's cores bundle (asked when RetroArch is selected), and which
      launchers / frontends and tools to keep (and whether stable,
      pre-release or both).
      Changing the folder layout moves the files you already have.
      Emulators, launchers or tools you deselect: you are asked to keep, archive
      or delete their folders.


ONE-OFF CHOICES (do not change your saved selection)
-----------------------------------------------------
  --only <name> [<name> ...]
      Only these emulators / launchers / tools this run,
      e.g.  --only pcsx2 dolphin es_de igir
      (names are listed at the bottom of this file).

  --os <os> [<os> ...]
      Only these operating systems this run: windows linux macos android ios
      e.g.  --os windows linux

  --linux-formats <type> [<type> ...]
      Only these Linux package types this run:
      appimage deb rpm arch flatpak archive
      ("arch" = .pkg.tar.zst packages; "archive" = tar / zip archives and plain programs)
      e.g.  --os linux --linux-formats appimage

  --nightly
      Use development / nightly builds where the emulator has them.
      They go in <Emulator>/<OS>/nightly/ and are tracked separately from stable.
      Launchers and tools are not affected: they use the versions chosen in
      --select.

  --launcher-versions stable|prerelease|both
  --tool-versions stable|prerelease|both
      Which launcher (or tool) versions to check this run, for every one.
      Pre-releases go in {_folders.LAUNCHERS_DIR}/<Launcher>/<OS>/pre-release/
      ({_folders.TOOLS_DIR}/<Tool>/<OS>/pre-release/).

  --no-launchers
  --no-tools
      Skip the launchers (or the tools) this run.

  --offline
      Don't check online for an updated emulator list or a new Emu Tracker
      (otherwise checked once a day).

  --cpu <type> [<type> ...]
      Only these CPU types this run: x64 arm64 x86 arm32
      e.g.  --cpu x64      (Android / iOS files are never filtered by CPU)

  --keep <N>
      Keep only the last N versions in each _archive folder this run (0 = all).

  --unpack / --no-unpack
      Unpack (or don't unpack) .zip / .7z / .tar downloads this run.

  --extras <type> [<type> ...]
      Extra files to download as well this run:
      libretro server aab source debug checksums unsorted  (or: all / none)
      e.g.  --extras all

  --retroarch-cores / --no-retroarch-cores
      Download (or don't download) RetroArch's all-cores bundle this run.

  --force
      Download again even if you already have the latest version.

  --jobs <N>
      How many files to download at the same time (default 3; 1 = one at a time).

  --no-progress
      Plain text lines instead of live progress bars. (Bars switch off by
      themselves when the output goes to a file or a scheduled task.)
      The bars are blue, and the Overall bar green; to keep the bars but drop
      the colors, set the NO_COLOR environment variable.


DOWNLOADS: SAFETY CHECKS
------------------------
  - Every file is checked when it arrives: not a web page, the full size,
    the host's checksum when it gives one, and archives open correctly.
  - Its SHA-256 is recorded (in manifest.json, and in _archive/checksums.sha256
    once it is archived) - see --verify. Each emulator folder also has a
    checksums.sha256 for its current files, so a copy can be checked anywhere
    without this tool:  cd <emulator folder> && sha256sum -c checksums.sha256
  - Interrupted downloads resume: a dropped connection carries on from where it
    stopped. If it still can't finish, the partial file (<name>.part) is kept
    and the next run continues it - as long as the host still offers that same
    file; otherwise it starts again.
  - Before downloading, the script checks there is room on the drive (plus
    500 MB spare; unpacking counts double). If not, that emulator is skipped.
  - A download source that fails {_health.FAIL_ALERT} runs in a row is flagged at the end
    of the run, in emulators.txt and in --list: the project may have moved its
    downloads or changed its website.


OLD VERSIONS
------------
When an update arrives, the files it replaces are handled like this:
  (default)                 ask each time: archive or delete
  --old-versions archive    always move them to <Emulator>/<OS>/_archive/
  --old-versions delete     always delete them
  --prune                   same as --old-versions delete
When nobody is at the keyboard (scheduled task), old versions are archived.
Only the OS folders an update actually downloads into are touched.
If you chose a limit (see --select or --keep), only the newest N archived versions
are kept in each _archive folder; older ones are deleted.
Unpacked folders are archived or deleted together with their download, so keep
saves and settings outside them, or back them up.


RUNNING ON A SCHEDULE
---------------------
  python3 emutracker.py --watch 6
      Keep running and check every 6 hours (Ctrl+C to stop).

  python3 emutracker.py --old-versions archive
      Good for Task Scheduler / cron: never stops to ask a question.


OTHER OPTIONS
-------------
  --dir <folder>
      Use a different download folder. It holds {_folders.EMULATORS_DIR}/, {_folders.LAUNCHERS_DIR}/ and
      {_folders.TOOLS_DIR}/. Without it, the folder chosen in the app (Settings > Download
      location) is used, or the current folder if none is set.

  --emulators-dir <folder>
  --launchers-dir <folder>
  --tools-dir <folder>
      Keep the emulators (or launchers, or tools) in a folder of their own,
      e.g. on another drive, instead of in {_folders.EMULATORS_DIR}/, {_folders.LAUNCHERS_DIR}/ or
      {_folders.TOOLS_DIR}/ in the download folder. Without these, the folders chosen in
      the app (Settings > Download location) are used when the app's download
      folder is. Files already in the old place are not moved.

  GitHub token
      Without one, GitHub allows 60 checks an hour - not enough for a full run.
      With one it allows 5,000. To make one: github.com > Settings > Developer
      settings > Personal access tokens > Fine-grained tokens > Generate new token.
      Repository access: "Public repositories (read-only)"; no permissions needed.

      Paste the token into {_tokens.token_file()}
      on its own line (the script creates the file with these instructions; lines
      starting with # are ignored). The app's Settings > GitHub API token uses the
      same file. It is never kept in the download folder, which may be shared. While there is no token, the script waits at the start of each run
      for you to paste one, then checks it with GitHub before downloading anything.
      This is the first question the script asks. Answer s to skip that run, or n
      to stop being asked (saved in {_selection.SELECTION_FILE}).
      Scheduled runs never wait. Each run says whether a token was found (never
      the token itself).
      Keep that file private. If the token is ever shared, revoke it on
      GitHub and make a new one.


EXAMPLES
--------
  python3 emutracker.py --only rpcs3 --os windows --check
  python3 emutracker.py --os linux --linux-formats appimage flatpak
  python3 emutracker.py --nightly --only eden ryubing
  python3 emutracker.py --watch 12 --old-versions delete


FOLDERS
-------
The download folder you chose holds three folders, laid out the same way inside:
  {_folders.EMULATORS_DIR + "/":<16} the emulators, and the files listed below
  {_folders.LAUNCHERS_DIR + "/":<16} launchers / frontends, one folder per launcher
                   ({_folders.LAUNCHERS_DIR}/_archive/ = launchers you deselected and archived)
  {_folders.TOOLS_DIR + "/":<16} tools, one folder per tool
                   ({_folders.TOOLS_DIR}/_archive/ = tools you deselected and archived)


FILES IN THIS FOLDER ({_folders.EMULATORS_DIR}/)
--------------------------------------
  {SYSTEMS_FILE:<16} your emulators, launchers and tools, their versions, and
                   which systems each emulator covers
  {README_FILE:<16} this file
  {_selection.SELECTION_FILE:<16} your saved selection (change it with --select)
  {_logs.LOG_FILE:<16} what each run downloaded, archived, deleted or failed on
                   (older logs: {_logs.LOG_FILE}.1, .2, .3)
  {_health.STATUS_FILE:<16} when each download source last worked, and how many runs
                   in a row it has failed
  _archive/        emulator folders you archived when deselecting them
  <Emulator>/      downloads, one folder per emulator. Inside it, depending on
                   the folder layout you chose:
                     one per OS:     <OS>/<file>, <OS>/extras/<type>/<file>,
                                     Other/extras/<type>/<file> (no specific OS)
                     all together:   <file>, extras/<type>/<file>
                   _archive/ holds older versions, next to the files they replaced,
                   with checksums.sha256 listing each one's checksum.


EMULATOR NAMES FOR --only
-------------------------
""" + "\n".join(key_lines) + """


LAUNCHER NAMES FOR --only
-------------------------
""" + side_lines(_lists.LAUNCHERS) + """


ROM TOOL NAMES FOR --only
-------------------------
""" + side_lines(_lists.TOOLS) + "\n"


from . import classify as _classify, common as _common, folders as _folders, health as _health, lists as _lists, logs as _logs, manifest as _manifest, selection as _selection, tokens as _tokens  # noqa: E402,F401  (used inside functions; imported last)
