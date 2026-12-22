# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""The command line: main() and what it runs."""
import argparse
import contextlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def add_custom_from_cli(ap, args, root):
    """--add-project NAME LINK, --add-github NAME OWNER/REPO, --add-link NAME URL [URL...];
    --add-as launcher / tool adds a launcher or tool instead of an emulator."""
    if args.add_project:
        name, text = args.add_project
        try:
            what, found = _custom.identify_link(text)
        except ValueError as e:
            ap.error(f"--add-project: {e}")
        if what == "file":
            args.add_link = [name, found]          # a plain download: as --add-link
            args.add_project = None
            return add_custom_from_cli(ap, args, root)
        cfg = {"name": name.strip(), **found}
        try:                                       # catch a typo now, not at the next run
            rel = _sources.fetch_release(cfg, False)
        except Exception as e:
            ap.error(f"--add-project: couldn't read the releases at {text}: {e}")
        if rel is not None:
            print(f"Found {rel.version} with {len(rel.assets)} file(s).")
    elif args.add_github:
        name, text = args.add_github
        repo = _custom.github_repo(text)
        if not repo:
            ap.error(f"--add-github: give the repository as owner/repo or its GitHub link, not {text!r}")
        cfg = {"name": name.strip(), "source": "github", "repo": repo}
    else:
        if len(args.add_link) < 2:
            ap.error("--add-link: give a name, then one or more download links")
        name, urls = args.add_link[0].strip(), []
        for url in args.add_link[1:]:
            if not re.match(r"https?://", url):
                ap.error(f"--add-link: not a web link: {url}")
            os_name = _classify.detect_os(urllib.parse.unquote(url.split("?")[0].rsplit("/", 1)[-1]))
            if not os_name:
                ap.error(f"--add-link: can't tell which OS this file is for: {url}\n"
                         f"(add it in the app instead, where you can choose the OS)")
            urls.append({"url": url, "os": os_name})
        cfg = {"name": name, "source": "static", "urls": urls}
    kind = args.add_as
    if not cfg["name"]:
        ap.error(f"give the {_custom.CUSTOM_WHAT[kind]} a name")
    try:
        key = _custom.add_custom_emulator(root, cfg, kind)
    except ValueError as e:
        ap.error(str(e))
    print(f"Added {cfg['name']} (key: {key}) to {root / _custom.CUSTOM_FILES[kind]}.\n"
          f"Download it with:  --only {key}   (or pick it with --select)")


def _best_names(rel):
    """--this-pc: the one file of a release that fits this computer best (or none)."""
    best = _thispc.best_for_this_pc(rel)
    return {best.name} if best else set()


def explain(cfg, nightly, oses, formats):
    """--explain: how each file of the latest release was sorted (OS, Linux package type, CPU,
    extras), whether a run with your settings would download it and if not why, and which one
    file fits this computer best. Downloads and changes nothing - for when a file lands in the
    wrong place or is missed, e.g. after a project renames its downloads."""
    pass  # (was: global DROPPED)
    label = cfg.get("nightly_label", "nightly") if nightly else "stable"
    print(f"\n== {cfg['name']} ({label}) ==")
    if cfg.get("retired") or cfg.get("manual"):
        print(f"  Nothing to sort: {cfg.get('retired') or cfg.get('manual')}")
        return
    _sources.DROPPED = []
    try:
        rel = _sources.fetch_release(cfg, nightly)
    finally:
        dropped, _sources.DROPPED = _sources.DROPPED, None
    if rel is None:
        print("  This source has nothing configured for that channel.")
        return
    print(f"  Latest: {rel.version}")
    why, fallbacks, _ = _process.choose_files(rel.assets, oses, formats, rel.partial)
    best = _thispc.best_for_this_pc(rel)
    for a in rel.assets:
        os_note = a.os
        if a.os != "Other" and _classify.detect_os(a.name) is None:
            os_note += " (the name doesn't say; this entry's default)"
        facts = [os_note]
        if a.os == "Linux":
            facts.append(f"type {_classify.linux_format(a.name)}")
        cpu = _classify.detect_cpu(a.name)
        facts.append(f"CPU {cpu}" if cpu else "CPU not in the name")
        if a.extra:
            facts.append(f"extra: {_classify.EXTRA_DIRS.get(a.extra, a.extra)}")
        verdict = "would download" if not why[id(a)] else f"skipped: {why[id(a)]}"
        print(f"  {a.name}\n      {', '.join(facts)} -> {verdict}"
              + ("  [best for this PC]" if a is best else ""))
    for os_name, names in fallbacks:
        print(f"  (no {'/'.join(_classify.SETTINGS['cpu'])} build for {os_name}, so all {len(names)} taken)")
    for name, reason in dropped:
        print(f"  {name}\n      dropped: {reason}")
    if best is None:
        print(f"  No file here runs on this computer ({_thispc.HOST_OS} {_thispc.HOST_CPU}).")


def run_jobs(args, root, keys, sides):
    """What a run checks, in order: (cfg, folder it goes in, nightly) for each emulator, then
    each launcher, then each tool, with each group's title (a str) before it.
    keys: emulators to check. sides: the launchers and tools to check,
    {"launcher": {key: "stable"|"prerelease"|"both"}, "tool": {...}}."""
    if getattr(args, "both_channels", False):     # data hoard: stable + nightly where there is one
        jobs = [(_lists.EMULATORS[k], root, n) for k in keys
                for n in ([False, True] if _lists.EMULATORS[k].get("source") in _sources.NIGHTLY_SOURCES else [False])]
    else:
        jobs = [(_lists.EMULATORS[k], root, args.nightly) for k in keys]
    for kind, side in _folders.SIDE_LISTS.items():         # then the launchers, then the tools
        chosen = sides.get(kind) or {}
        if chosen:
            jobs.append(side["title"])            # a heading between the groups
        for k, versions in chosen.items():
            cfg = side["table"][k]
            if cfg.get("manual") or cfg.get("source") not in _sources.NIGHTLY_SOURCES:
                versions = "stable"               # manual download, or a site with no pre-releases
            if versions in ("stable", "both"):
                jobs.append((cfg, _folders.folder_of(root, kind), False))
            if versions in ("prerelease", "both"):
                jobs.append((cfg, _folders.folder_of(root, kind), True))
    return jobs


def run_once(args, root, keys, oses, formats, sides):
    """Check and update everything in run_jobs() (the arguments are the same; see there)."""
    if not args.check:
        _logs.LOG.info(f"run started: {len(keys)} emulator(s), "
                 + "".join(f"{len(sides.get(kind) or {})} {side['one']}(s), " for kind, side in _folders.SIDE_LISTS.items())
                 + ", ".join(oses) + (" (nightly)" if args.nightly else ""))
    jobs = run_jobs(args, root, keys, sides)
    counts = {}
    for job in jobs:
        if isinstance(job, str):
            print(f"\n---- {job} ----")
            continue
        cfg, base, nightly = job
        error = ""
        try:
            if getattr(args, "this_pc", False):
                status = _process.process(cfg, base, _common.ALL_OSES, _classify.LINUX_FORMATS, nightly, args.force, args.check,
                                 pick=_best_names)
            else:
                status = _process.process(cfg, base, oses, formats, nightly, args.force, args.check)
        except Exception as e:
            print(f"  !! {cfg['name']} failed: {e}")
            if not args.check:
                _logs.LOG.error(f"{cfg['name']}: {e}")
            status, error = "failed", str(e)
        _health.record_status(root, cfg, nightly, status, error)
        counts[status] = counts.get(status, 0) + 1
    summary = ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
    print(f"\nSummary: {summary}")
    _health.report_failing(root, [(j[0], j[2]) for j in jobs if not isinstance(j, str)])
    if not args.check:
        _logs.LOG.info(f"run finished: {summary}")


def delete_files(args, root, sel, interactive):
    """--delete-files KEY...: show what each entry has, ask once, delete (T.delete_all)."""
    todo = []
    for key in dict.fromkeys(args.delete_files):
        kind, cfg = _folders.kind_of(key)
        folder = _folders.folder_of(root, kind) / cfg["name"]
        listing = _delete.stored_files(folder)
        print(f"{cfg['name']} ({folder}):")
        if listing.empty:
            print("  nothing downloaded")
            continue
        for channel, files in listing.current:
            label = "Current version" if channel == "stable" else \
                f"Current {cfg.get('nightly_label', 'nightly')} build"
            print(f"  {label} {files[0].version}: {len(files)} file(s), {_files.human(sum(f.size for f in files))}")
        if listing.older:
            files = [f for _, fs in listing.older for f in fs]
            print(f"  Older versions {', '.join(v or '(unknown)' for v, _ in listing.older)}: "
                  f"{len(files)} file(s), {_files.human(sum(f.size for f in files))}")
        todo.append((key, kind, cfg, folder, listing))
    if not todo:
        print("Nothing to delete.")
        return
    total = sum(x[4].size for x in todo)
    if args.check:
        print(f"Would delete {sum(len(x[4].files) for x in todo)} file(s), freeing {_files.human(total)}.")
        return
    if not args.yes:
        if not interactive:
            sys.exit("--delete-files: add --yes to delete without being asked (no keyboard to ask on)")
        answer = _selection._ask(f"Delete them for good? This frees {_files.human(total)} and can't be undone. [y/N] ")
        if answer.lower() not in ("y", "yes"):
            print("Nothing deleted.")
            return
    try:
        with _lock.COLLECTION_LOCK.hold(root):
            for key, kind, cfg, folder, _listing in todo:
                gone = _delete.delete_all(root, folder)
                print(f"Deleted {len(gone.files)} file(s) of {cfg['name']}, freed {_files.human(gone.size)}.")
                if sel is None:                  # no saved choices: a run checks every emulator
                    followed = kind == "emulator"
                elif kind == "emulator":
                    followed = key in sel["emulators"]
                else:
                    followed = key in (sel.get(_folders.SIDE_LISTS[kind]["sel"]) or {})
                if followed:
                    print(f"  ({cfg['name']} is still selected, so the next run downloads it again. "
                          f"To stop that, untick it with --select.)")
    except _lock.FolderBusy as e:
        sys.exit(f"--delete-files: {e}")


def main():
    """Read the command line, ask any questions that are due (GitHub token first, then
    the picker or new settings), apply the settings for this run, then check every
    selected emulator, launcher and tool - once, or every N hours with --watch.
    """
    _lists.load_cached_definitions()
    ap = argparse.ArgumentParser(description="Download and update emulators, launchers and tools.")
    ap.add_argument("--dir", help=f"download folder, holding {_folders.EMULATORS_DIR}/, {_folders.LAUNCHERS_DIR}/ and "
                                  f"{_folders.TOOLS_DIR}/ (default: the one set in the app, else the current folder)")
    ap.add_argument("--select", action="store_true",
                    help="change your saved choices (emulators, OSes, Linux formats, CPU types, "
                         "archive limit, unpacking, extras, launchers, tools)")
    ap.add_argument("--only", nargs="+", metavar="KEY",
                    help="this run only: limit to these emulators / launchers / tools (keys as "
                         "--list-keys shows, e.g. dolphin pcsx2 igir)")
    ap.add_argument("--list-keys", action="store_true",
                    help="show every emulator / launcher / tool key (for --only) and exit")
    ap.add_argument("--launcher-versions", choices=list(_lists.SIDE_VERSIONS),
                    help="this run only: launcher versions to check (stable, prerelease or both)")
    ap.add_argument("--tool-versions", choices=list(_lists.SIDE_VERSIONS),
                    help="this run only: tool versions to check (stable, prerelease or both)")
    ap.add_argument("--emulators-dir", metavar="DIR",
                    help=f"keep the emulators in DIR instead of in the download folder's {_folders.EMULATORS_DIR}/")
    ap.add_argument("--launchers-dir", metavar="DIR",
                    help=f"keep the launchers in DIR instead of in the download folder's {_folders.LAUNCHERS_DIR}/")
    ap.add_argument("--tools-dir", metavar="DIR",
                    help=f"keep the tools in DIR instead of in the download folder's {_folders.TOOLS_DIR}/")
    ap.add_argument("--no-launchers", action="store_true", help="this run only: skip the launchers")
    ap.add_argument("--no-tools", action="store_true", help="this run only: skip the tools")
    ap.add_argument("--os", nargs="+", choices=[o.lower() for o in _common.ALL_OSES],
                    help="this run only: limit to these operating systems")
    ap.add_argument("--linux-formats", nargs="+", choices=_classify.LINUX_FORMATS,
                    help="this run only: Linux package types to download")
    ap.add_argument("--cpu", nargs="+", choices=_classify.CPU_TYPES,
                    help="this run only: CPU types to download (Windows / Linux / macOS)")
    ap.add_argument("--keep", type=int, metavar="N",
                    help="this run only: keep the last N versions in each _archive folder (0 = all)")
    ap.add_argument("--unpack", action=argparse.BooleanOptionalAction, default=None,
                    help="this run only: unpack (or don't unpack) .zip/.7z/.tar downloads")
    ap.add_argument("--extras", nargs="+", choices=_classify.EXTRA_TYPES + ["all", "none"],
                    help="this run only: extra file types to download as well")
    ap.add_argument("--retroarch-cores", action=argparse.BooleanOptionalAction, default=None,
                    help="this run only: download (or don't) RetroArch's cores bundle")
    ap.add_argument("--jobs", type=int, default=3, metavar="N",
                    help="files to download at the same time (default 3)")
    ap.add_argument("--no-progress", action="store_true",
                    help="plain text output instead of live progress bars")
    ap.add_argument("--nightly", action="store_true", help="use dev/nightly builds where available")
    ap.add_argument("--check", "--dry-run", action="store_true",
                    help="dry run - report only, download (or delete) nothing")
    ap.add_argument("--force", action="store_true", help="re-download even if up to date")
    ap.add_argument("--old-versions", choices=["ask", "archive", "delete"], default="ask",
                    help="what to do with older versions when an update arrives "
                         "(default: ask; non-interactive runs archive)")
    ap.add_argument("--prune", action="store_true", help="shortcut for --old-versions delete")
    ap.add_argument("--explain", action="store_true",
                    help="show how each file of the latest release is sorted and whether it would be "
                         "downloaded, and why; downloads nothing")
    ap.add_argument("--this-pc", action="store_true",
                    help="download only the one build of each emulator that fits this computer best "
                         "(as 'Get for this PC' in the app)")
    ap.add_argument("--offline", action="store_true",
                    help="don't check online for an updated emulator list or a new Emu Tracker")
    ap.add_argument("--add-project", nargs=2, metavar=("NAME", "LINK"),
                    help="add your own emulator from a project link: GitHub, GitLab, Codeberg / Forgejo / "
                         "Gitea, SourceForge, or a direct download link (saved; the app shows it too), then exit")
    ap.add_argument("--add-github", nargs=2, metavar=("NAME", "OWNER/REPO"),
                    help="add your own emulator from a GitHub repository (saved; the app shows it too), then exit")
    ap.add_argument("--add-link", nargs="+", metavar=("NAME", "URL"),
                    help="add your own emulator from direct download links (NAME URL [URL...]), then exit")
    ap.add_argument("--add-as", choices=list(_custom.CUSTOM_FILES), default="emulator",
                    help="with --add-project / --add-github / --add-link: add a launcher or tool instead of an emulator")
    ap.add_argument("--list", action="store_true", help="show locally installed versions and exit")
    ap.add_argument("--usage", action="store_true",
                    help="show the space each emulator uses (current files / old versions) and exit")
    ap.add_argument("--trim", action="store_true",
                    help="apply the 'keep N old versions' limit (--keep or your saved setting) to every "
                         "_archive folder now, then exit; with --check, only say what it would free")
    ap.add_argument("--delete-files", nargs="+", metavar="KEY",
                    help="delete every downloaded file of these emulators / launchers / tools, current and "
                         "older versions, then exit (asks first; with --check, only says what would go)")
    ap.add_argument("--yes", action="store_true",
                    help="with --delete-files: don't ask, delete (for scripts)")
    ap.add_argument("--verify", action="store_true",
                    help="check every downloaded and archived file against its recorded checksum, then exit")
    ap.add_argument("--watch", type=float, metavar="HOURS", help="keep running, re-check every N hours")
    hoard = ap.add_mutually_exclusive_group()
    hoard.add_argument("--hoard-lite", action="store_true",
                       help="data hoard: every emulator, launcher and tool, stable AND nightly builds, every CPU "
                            "type and Linux package type (for your selected OSes, or --os); no extras")
    hoard.add_argument("--hoard", action="store_true",
                       help="like --hoard-lite, plus all extra files (source code, debug symbols, "
                            "checksums, libretro cores, servers...)")
    args = ap.parse_args()
    _appdata.upgrade_app_dirs()                       # settings folders from before 1.7.0 (once)

    if (missing := _appdata.data_folder_missing()):          # the app's data is on a drive that isn't there
        ap.error(f"the app's data folder {missing} isn't there (is the drive connected?). Connect it, "
                 f"or in the app choose Settings > App data > This computer.")
    _process.POLICY["mode"] = "delete" if args.prune else args.old_versions
    # The download folder you chose holds emulators/, launchers/ and tools/.
    # `root` is the emulators folder inside it (see "Folder layout" near the top).
    if args.dir:
        chosen = Path(args.dir).expanduser().resolve()
    elif (app_root := _appdata.app_download_folder()):
        if not app_root.is_dir():                    # e.g. a drive that isn't mounted
            ap.error(f"the app's download folder {app_root} isn't there (is the drive connected?). "
                     f"Connect it, or choose a folder with --dir.")
        chosen = app_root.resolve()
        print(f"Download folder: {chosen} (set in the app; use --dir for another)")
    elif _folders.is_emulators_folder("Emulators"):           # where versions before 1.3.0 saved by default
        chosen = Path("Emulators").resolve()
    else:
        chosen = Path.cwd()
    # Folders of their own: from the command line, else (when the app's download folder is
    # used) from the app's settings, else the defaults inside the download folder.
    own = {}
    for kind, given in (("emulator", args.emulators_dir), ("launcher", args.launchers_dir),
                        ("tool", args.tools_dir)):
        path = Path(given).expanduser().resolve() if given else \
            None if args.dir else _appdata.app_folder_setting(_folders.FOLDER_SETTINGS[kind])
        if path and not given and not path.is_dir():     # set in the app; e.g. a drive that isn't mounted
            ap.error(f"the app's {kind}s folder {path} isn't there (is the drive connected?). "
                     f"Connect it, or choose a folder with --{kind}s-dir.")
        if path:
            own[kind] = path
            print(f"{({'emulator': 'Emulators', 'launcher': 'Launchers', 'tool': 'Tools'})[kind]} folder: {path}")
    root = _folders.set_folders(chosen, own)
    interactive = sys.stdin.isatty()
    _thispc.prefer_ipv4()
    _logs.setup_log(root)
    _folders.upgrade_layout(root)
    _custom.load_custom_emulators(root)
    token_source = _tokens.load_github_token()
    if (root / _common.TOKEN_FILE).exists():
        print(f"Note: {root / _common.TOKEN_FILE} is no longer used. The GitHub token is now kept in\n"
              f"      {_tokens.token_file()} (private to you). Move it there and delete the old file.")

    if args.add_project or args.add_github or args.add_link:
        add_custom_from_cli(ap, args, root)
        return
    if args.list_keys:
        for title, table in [("Emulators", _lists.EMULATORS)] + [(s["title"], s["table"]) for s in _folders.SIDE_LISTS.values()]:
            print(f"{title}:")
            for k, c in sorted(table.items()):
                print(f"  {k:<20} {c['name']}" + ("  (custom)" if c.get("custom") else ""))
        return
    for opt, given in (("--only", args.only), ("--delete-files", args.delete_files)):
        unknown = [k for k in given or [] if _folders.kind_of(k)[0] is None]
        if unknown:
            ap.error(f"{opt}: unknown key(s) {', '.join(unknown)} - see --list-keys")

    sel = _selection.load_selection(root)
    if args.select and not interactive:
        ap.error("--select needs an interactive terminal")
    # The GitHub token comes first: if there's none and someone is at the keyboard,
    # wait while they add one, before any other question and before anything is
    # checked with GitHub's low limit. Scheduled runs never wait.
    never_ask_token = False
    quick = args.list or args.verify or args.usage or args.trim or args.delete_files  # look at / tidy the folder only
    if not token_source and interactive and not quick and (sel is None or sel["ask_github_token"]):
        token_source = _tokens.ask_for_github_token(root, sel)
        never_ask_token = _tokens._TOKEN_NEVER["set"]
    if args.select or (sel is None and interactive and not quick and not args.only):
        sel = _selection.run_picker(root, sel)
    elif sel and sel["_missing"] and interactive and not quick:
        _selection.ask_missing_settings(root, sel)
    if never_ask_token and sel is not None:      # "don't ask again" on the very first run
        sel["ask_github_token"] = False
        _selection.save_selection(root, sel)

    selected = sel["emulators"] if sel else list(_lists.EMULATORS)
    _folders.write_reference_files(root, selected, sel)
    if args.list:
        _health.list_local(root)
        return
    if args.verify:
        try:
            sys.exit(0 if _verify.verify_all(root) else 1)
        except _lock.FolderBusy as e:
            sys.exit(f"--verify: {e}")
    if args.usage:
        _files.show_usage(root)
        return
    if args.trim:
        keep = max(0, args.keep) if args.keep is not None else (sel["keep_archived"] if sel else 0)
        if not keep:
            sys.exit("--trim: the number of old versions to keep is 'all'. Give one with --keep N "
                     "(or set it with --select / in the app).")
        try:
            with contextlib.nullcontext() if args.check else _lock.COLLECTION_LOCK.hold(root):
                n, freed = _files.trim_archives(root, keep, dry_run=args.check)
        except _lock.FolderBusy as e:
            sys.exit(f"--trim: {e}")
        if args.check:
            print(f"Would remove {n} old version(s), freeing {_files.human(freed)} (keeping the last {keep} of each).")
        else:
            print(f"Removed {n} old version(s), freed {_files.human(freed)} (kept the last {keep} of each).")
        return
    if args.delete_files:
        delete_files(args, root, sel, interactive)
        return
    if not args.offline:
        _lists.check_online()
    if sel is None and not args.only:
        print("No saved selection: checking every emulator. Run with --select to choose.")

    # The launchers and tools for this run: {"launcher": {key: versions}, "tool": {...}}
    saved = {kind: (sel or {}).get(side["sel"]) or {} for kind, side in _folders.SIDE_LISTS.items()}
    if args.only:
        keys = [k for k in args.only if k in _lists.EMULATORS]
        sides = {kind: {k: saved[kind].get(k, "stable") for k in args.only if k in side["table"]}
                 for kind, side in _folders.SIDE_LISTS.items()}
    else:
        keys, sides = selected, {kind: dict(chosen) for kind, chosen in saved.items()}
    for kind, skip, versions in (("launcher", args.no_launchers, args.launcher_versions),
                                 ("tool", args.no_tools, args.tool_versions)):
        if skip:
            sides[kind] = {}
        elif versions:
            sides[kind] = {k: versions for k in sides[kind]}
    oses = [o for o in _common.ALL_OSES if o.lower() in args.os] if args.os else (sel["oses"] if sel else _common.ALL_OSES)
    formats = args.linux_formats or (sel["linux_formats"] if sel else _classify.LINUX_FORMATS)
    _classify.SETTINGS["cpu"] = args.cpu or (sel["cpu"] if sel else list(_classify.CPU_TYPES))
    _classify.SETTINGS["keep_archived"] = max(0, args.keep) if args.keep is not None else \
        (sel["keep_archived"] if sel else 0)
    _classify.SETTINGS["unpack"] = args.unpack if args.unpack is not None else bool(sel and sel["unpack"])
    _classify.SETTINGS["jobs"] = max(1, args.jobs)
    _classify.SETTINGS["layout"] = sel["layout"] if sel else "by_os"
    if args.no_progress:
        _download.PROGRESS["enabled"] = False
    if args.extras:
        _classify.SETTINGS["extras"] = [] if "none" in args.extras else \
            list(_classify.EXTRA_TYPES) if "all" in args.extras else args.extras
    else:
        _classify.SETTINGS["extras"] = sel["extras"] if sel else []
    _classify.SETTINGS["retroarch_cores"] = args.retroarch_cores if args.retroarch_cores is not None else \
        bool(sel and sel["retroarch_cores"])

    # Data hoard: everything (but only your OSes), both channels
    if args.hoard or args.hoard_lite:
        if not args.only:
            keys = [k for k, c in _lists.EMULATORS.items() if not c.get("retired") and not c.get("manual")]
            sides = {kind: {k: "both" for k, c in side["table"].items() if not c.get("manual")}
                     for kind, side in _folders.SIDE_LISTS.items()}
        else:
            sides = {kind: {k: "both" for k in chosen} for kind, chosen in sides.items()}
        formats = list(_classify.LINUX_FORMATS)
        _classify.SETTINGS["cpu"] = list(_classify.CPU_TYPES)
        _classify.SETTINGS["extras"] = list(_classify.EXTRA_TYPES) if args.hoard else []
        _classify.SETTINGS["retroarch_cores"] = bool(args.hoard)
        _classify.SETTINGS["hoard"] = True
        args.both_channels = True
        print(f"DATA HOARD{'' if args.hoard else ' LITE'}: {len(keys)} emulator(s), {len(sides['launcher'])} "
              f"launcher(s) and {len(sides['tool'])} tool(s), stable + nightly, {', '.join(oses)}"
              + (", with extras" if args.hoard else ", no extras"))

    if args.explain:                  # look only: no lock needed, nothing is written
        for job in run_jobs(args, root, keys, sides):
            if isinstance(job, str):
                print(f"\n---- {job} ----")
                continue
            cfg, _base, nightly = job
            try:
                explain(cfg, nightly, oses, formats)
            except Exception as e:
                print(f"  !! {cfg['name']}: {e}")
        return

    while True:
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Checking {len(keys)} emulator(s)"
              + "".join(f", {len(sides[kind])} {side['one']}(s)" for kind, side in _folders.SIDE_LISTS.items()
                        if sides[kind])
              + f" for {', '.join(oses)} -> {root.parent}")
        print(f"GitHub token: found in {token_source}" if token_source else
              f"GitHub token: none - GitHub allows 60 checks an hour (paste one into {_tokens.token_file()})")
        if not args.check:
            _logs.LOG.info(f"GitHub token: {'found' if token_source else 'none'}")
        try:
            with contextlib.nullcontext() if args.check else _lock.COLLECTION_LOCK.hold(root):
                run_once(args, root, keys, oses, formats, sides)
        except _lock.FolderBusy as e:
            print(f"Skipped this run: {e}.")
            _logs.LOG.warning(f"run skipped: {e}")
            if not args.watch:
                sys.exit(1)
        _folders.write_reference_files(root, selected, sel)
        if not args.watch:
            break
        print(f"\nSleeping {args.watch} hour(s)... (Ctrl+C to stop)")
        try:
            time.sleep(args.watch * 3600)
        except KeyboardInterrupt:
            break


from . import appdata as _appdata, classify as _classify, common as _common, custom as _custom, delete as _delete, download as _download, files as _files, folders as _folders, health as _health, lists as _lists, lock as _lock, logs as _logs, process as _process, selection as _selection, sources as _sources, thispc as _thispc, tokens as _tokens, verify as _verify  # noqa: E402,F401  (used inside functions; imported last)
