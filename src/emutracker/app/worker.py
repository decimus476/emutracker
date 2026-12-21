# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Worker: release checks, downloads, icons and disk use, in the background."""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from itertools import count
from pathlib import Path

from PySide6.QtGui import QImage

HERE = Path(__file__).resolve().parent.parent  # src/emutracker
PROJECT = HERE.parent.parent                    # the folder with emutracker_gui.py and assets/
from .. import tracker as T  # noqa: E402


# --------------------------------------------------------------------------
# Background work: release checks, downloads, icons
# --------------------------------------------------------------------------
class Worker:
    """Everything that runs in the background: release checks, downloads (a queue of jobs),
    icons, disk usage, app-update checks. Results go back to the window through
    the Bridge signals; nothing here touches widgets."""
    def __init__(self, cfg, store, bridge):
        self.cfg, self.store, self.bridge = cfg, store, bridge
        self.fetch_pool = ThreadPoolExecutor(4, thread_name_prefix="fetch")
        self.job_pool = ThreadPoolExecutor(2, thread_name_prefix="job")
        self.icon_pool = ThreadPoolExecutor(4, thread_name_prefix="icon")
        self.locks, self.locks_lock = {}, threading.Lock()
        self.status_lock = threading.Lock()
        self.job_ids = count(1)
        self.fetching = set()
        self.flags = {}          # job id -> "pause" / "cancel"
        self.jobs_info = {}      # job id -> (entry, nightly, names, label, exact), for Resume
        self.part_keys = {}      # job id -> partial-download paths it started
        self.projects_lock = threading.Lock()
        try:
            self.projects = json.loads(_config.PROJECT_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.projects = {}

    def project(self, eid):
        """What's known about a project's repository: {"archived": True/False} or {}."""
        with self.projects_lock:
            return dict(self.projects.get(eid) or {})

    def check_project(self, entry):
        """Find out (at most weekly) whether the repository is archived. Runs in a fetch thread;
        an error just keeps what was known before."""
        if self.project(entry.id).get("checked", 0) > time.time() - _config.PROJECT_RECHECK:
            return
        try:
            archived = T.project_archived(entry.cfg)
        except Exception:
            return
        with self.projects_lock:
            self.projects[entry.id] = {"archived": archived, "checked": time.time()}
            snapshot = json.dumps(self.projects)
        try:
            T.write_safely(_config.PROJECT_CACHE, snapshot)
        except OSError:
            pass

    # -- disk usage --
    def measure(self, entries):
        """Work out how much space each emulator's folder uses (in the background - on a
        network share, walking every folder takes a moment)."""
        root = self.cfg.root
        if not root:
            return

        def run():
            out = {}
            for e in entries:
                folder = e.folder(root)
                out[e.id] = T.folder_usage(folder) if folder.is_dir() else (0, 0)
            self.bridge.usage_ready.emit(out)
        self.fetch_pool.submit(run)

    def move_folder(self, kind, old, new):
        """Move everything in an emulators / launchers / tools folder to the new folder
        chosen for them (in the background: across drives it's a copy). Anything already in
        the new folder is left alone, and the old folder is removed if that empties it.
        Holds the collection lock, so the command line doesn't work on the folder meanwhile
        (for the emulators, the lock in the old folder: that's the one it would take)."""
        root = old if kind == "emulator" else self.cfg.root

        def run():
            moved, problems = 0, []
            try:
                with T.COLLECTION_LOCK.hold(root):
                    new.mkdir(parents=True, exist_ok=True)
                    for item in sorted(old.iterdir()):
                        if item.name == T.LOCK_FILE:         # each folder has its own
                            continue
                        if (new / item.name).exists():
                            # (the log is restarted in the new folder: the old one just stays)
                            if not item.name.startswith(T.LOG_FILE):
                                problems.append(f"{item.name}: already in {new} - left in {old}")
                            continue
                        try:
                            shutil.move(str(item), str(new / item.name))
                            moved += 1
                        except OSError as e:
                            problems.append(f"{item.name}: {e}")
                if not any(p.name != T.LOCK_FILE for p in old.iterdir()):
                    (old / T.LOCK_FILE).unlink(missing_ok=True)
                    old.rmdir()
            except (OSError, T.FolderBusy) as e:
                problems.append(str(e))
            for line in problems:
                print(f"  !! moving {old} -> {new}: {line}")
            self.bridge.move_done.emit(kind, moved, problems)
        self.job_pool.submit(run)

    def trim(self, keep):
        """Apply the keep-last-N limit to every _archive folder (in the background)."""
        root = self.cfg.root

        def run():
            try:
                with T.COLLECTION_LOCK.hold(root):
                    n, freed = T.trim_archives(root, keep)
            except Exception as e:
                print(f"  !! trimming old versions: {e}")
                n, freed = -1, 0
            self.bridge.trim_done.emit(n, freed)
        self.job_pool.submit(run)

    # -- release checks --
    def fetch(self, entry, nightly):
        k = (entry.id, nightly)
        if k in self.fetching:
            return
        self.fetching.add(k)
        self.fetch_pool.submit(self._fetch, entry, nightly)

    def _fetch(self, entry, nightly):
        try:
            self.fetch_now(entry, nightly)
        finally:
            self.fetching.discard((entry.id, nightly))
            self.bridge.release_ready.emit(entry.id, nightly)

    def fetch_now(self, entry, nightly):
        """Check one entry's latest release now (in the calling thread), save the result in the
        release cache and the download folder's source health record, and return
        (release or None, error text)."""
        cfg = entry.cfg
        rel, err, failed = None, "", False
        if cfg.get("retired"):
            err = f"No longer available: {cfg['retired']}"
        elif cfg.get("manual"):
            err = f"Manual download: {cfg['manual']}"
        else:
            print(f"== Checking {entry.name}" + (f" ({entry.nightly_label})" if nightly else "") + " ==")
            try:
                rel = T.fetch_release(cfg, nightly)
                if rel is None:
                    err = "No download links configured"
            except Exception as e:
                failed = True
                err = T.github_error(cfg.get("repo", ""), e) if cfg.get("source") == "github" else str(e)
                print(f"  !! {entry.name}: {err}")
            root = self.cfg.root
            if root:
                with self.status_lock:
                    T.record_status(root, cfg, nightly, "failed" if err else "checked", err)
        self.store.put(entry.id, nightly, rel, err, keep_last=failed)
        if rel and not nightly:
            self.check_project(entry)
        return rel, err

    # -- downloads --
    def enqueue(self, entry, nightly, names, label, exact=False):
        """Queue a download. names: asset filenames, None = "update what I have", or
        ALL_FILES = every build of the latest release (for the Follow tab's systems, Linux formats and CPU types).
        exact: only these files from the cached listing, never re-matched to newer ones
        (used to unpack files already on disk)."""
        job_id = next(self.job_ids)
        self.jobs_info[job_id] = (entry, nightly, names, label, exact)
        self.bridge.job_state.emit(job_id, "queued", f"{entry.name}|{label}")
        self.job_pool.submit(self._job, job_id, entry, nightly, names, exact)
        return job_id

    def stop(self, job_id, how):
        """Pause or cancel a queued / running job. A running download stops at its next
        block of data."""
        self.flags[job_id] = how

    def resume(self, job_id):
        entry, nightly, names, label, exact = self.jobs_info[job_id]
        return self.enqueue(entry, nightly, names, label, exact)

    def discard_partial(self, job_id):
        """Cancel of a paused job: delete the partial downloads it left behind."""
        for key in self.part_keys.pop(job_id, ()):
            for path in (Path(key), Path(key + ".json")):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _job(self, job_id, entry, nightly, names, exact=False):
        """Run one download job: the chosen files of one entry and channel, through tracker's
        process(). One job per emulator at a time (a lock each); reports its state to the
        Downloads panel, and handles pause / cancel."""
        with self.locks_lock:
            lock = self.locks.setdefault(entry.id, threading.Lock())
        with lock:
            if self.flags.get(job_id):               # paused / cancelled while queued
                self.bridge.job_state.emit(job_id, "paused" if self.flags[job_id] == "pause" else "cancelled", "")
                return
            self.bridge.job_state.emit(job_id, "running", "")
            root, status, err = self.cfg.root, "failed", ""
            busy = False                         # another copy has the collection: not the source's fault
            try:
                if root is None:
                    raise RuntimeError("no download location set")
                cached = self.store.get(entry.id, nightly)
                rel = cached and cached["rel"]
                stale = not rel or cached["error"] or time.time() - cached["fetched"] > _config.FRESH_FOR_DOWNLOAD
                if not rel or (stale and not exact) or names is None:
                    rel, err = self.fetch_now(entry, nightly)
                    self.bridge.release_ready.emit(entry.id, nightly)
                    if rel is None:
                        raise RuntimeError(err)
                if names in (_ondisk.ALL_FILES, _ondisk.ALL_WITH_EXTRAS) and nightly:
                    # Many projects have no separate development builds: the "nightly" channel is
                    # then just the newest release - the stable one. Don't keep it twice.
                    st = self.store.get(entry.id, False)
                    stable_rel = (st or {}).get("rel")
                    if stable_rel is None or st["error"] or time.time() - st["fetched"] > _config.FRESH_FOR_DOWNLOAD:
                        stable_rel, _ = self.fetch_now(entry, False)
                    if stable_rel is not None and stable_rel.key == rel.key:
                        print(f"  {entry.name}: the newest {entry.nightly_label} release is the stable one "
                              f"({rel.version}) - nothing extra to download")
                        names = set()
                if names in (_ondisk.ALL_FILES, _ondisk.ALL_WITH_EXTRAS):   # every build (worked out after the check)
                    names = _ondisk.wanted_names(rel, self.cfg, extras=names == _ondisk.ALL_WITH_EXTRAS)
                elif names is None:                    # "update": whatever replaces old files
                    names = _ondisk.outdated_names(entry, rel, _ondisk.channel_records(entry, root, nightly), nightly)
                elif exact:
                    names = {n for n in names if any(a.name == n for a in rel.assets)}
                else:                                  # files picked from a possibly older listing
                    names = {n for n in names if any(a.name == n for a in rel.assets)} or \
                        self._remap(entry, rel, names, nightly)
                if not names:
                    status = "up to date"
                else:
                    print(f"\n== {entry.name}: {'unpacking' if exact else 'downloading'} {len(names)} file(s) ==")
                    # (files you already have that are current are skipped by process())
                    with T.COLLECTION_LOCK.hold(root):      # T.FolderBusy if the command line is busy here
                        status = T.process(entry.cfg, entry.base(root), T.ALL_OSES, T.LINUX_FORMATS,
                                           nightly, False, False, rel=rel, only=set(names),
                                           progress_cls=_bridge.make_progress_cls(self.bridge, job_id, self))
                    if exact and status == "up to date":
                        status = "unpacked"
            except Exception as e:
                err, busy = str(e), isinstance(e, T.FolderBusy)
                print(f"  !! {entry.name} failed: {err}")
                T.LOG.error(f"{entry.name}: {err}")
            flag = self.flags.get(job_id)
            if status in ("updated", "up to date", "unpacked"):
                flag = None                          # finished before the button took effect
            if flag:                                 # stopped by you, not the source's fault
                status, err = ("paused" if flag == "pause" else "cancelled"), ""
                if flag == "cancel":
                    self.discard_partial(job_id)
            elif root and not busy:
                with self.status_lock:
                    T.record_status(root, entry.cfg, nightly, status, err)
            self.bridge.job_state.emit(job_id, status, err)
            self.bridge.entry_changed.emit(entry.id)

    @staticmethod
    def _remap(entry, rel, names, nightly):
        """A file picked from an older listing: take the new file in the same slot / CPU."""
        out = set()
        for n in names:
            fake = T.Asset(n, "", T.detect_os(n, entry.cfg.get("default_os")) or "Other")
            slot = T.file_group(T.asset_rel_path(entry.cfg, fake, nightly), fake.os)
            for a in rel.assets:
                if T.file_group(T.asset_rel_path(entry.cfg, a, nightly), a.os) == slot \
                        and T.detect_cpu(a.name) == T.detect_cpu(n):
                    out.add(a.name)
                    break
        return out

    # -- verify / token --
    def verify(self, kind):
        """Check one tab's downloaded and archived files against their checksums (kind:
        "emulator", "launcher" or "tool"), in the background."""
        def run():
            root = self.cfg.root
            ok, error = False, ""
            try:
                ok = T.verify_all(root, [kind])
            except Exception as e:                   # e.g. T.FolderBusy: the command line is busy here
                error = str(e)
                print(f"!! verify failed: {e}")
            self.bridge.verify_done.emit(kind, ok, error)
        self.fetch_pool.submit(run)

    def check_app_update(self, repo):
        def run():
            try:
                with T.quiet():
                    data = T.get_json(f"https://api.github.com/repos/{repo}/releases?per_page=30")
                self.bridge.app_update.emit(T.app_releases(data), "")
            except Exception as e:
                self.bridge.app_update.emit([], str(e))
        self.fetch_pool.submit(run)

    def fetch_definitions(self, repo):
        def run():
            try:
                raw = _get(f"https://raw.githubusercontent.com/{repo}/main/definitions/emulators.json", 4_000_000)
                self.bridge.definitions.emit(json.loads(raw), "")
            except Exception as e:
                self.bridge.definitions.emit(None, str(e))
        self.fetch_pool.submit(run)

    def check_token(self):
        def run():
            ok, msg = T.check_github_token()
            self.bridge.token_checked.emit(ok, msg)
        self.fetch_pool.submit(run)

    # -- icons --
    def icon(self, entry):
        """The icon's bytes, or None - then it is fetched in the background and arrives
        later through bridge.icon_ready. Order: your own file in the settings folder's
        icons/ (always wins), the cache, then a download (the entry's "icon" link first,
        else Flathub / a Forgejo repository's own picture / the site's favicon; never the
        owner's profile picture). Nothing found, or an "icon" of "": the letter tile is shown."""
        fname = re.sub(r"[^\w.-]", "_", entry.id) + ".png"
        own = _theme.own_icon_path(entry)
        if own.exists():
            try:
                return own.read_bytes()
            except OSError:
                pass
        want = entry.cfg.get("icon")
        if want == "":
            return None
        path = _config.ICON_DIR / fname
        miss, src = path.with_suffix(".none"), path.with_suffix(".src")
        # what the cached file was made from. "auto2": the sources _icon_urls tries now (icons
        # cached as "auto" may be an owner's profile picture, which is no longer used)
        tag = want or "auto2"
        try:
            cached_tag = src.read_text(encoding="utf-8").strip() if src.exists() else "auto"
        except OSError:
            cached_tag = "auto"
        if cached_tag == tag:
            if path.exists():
                try:
                    return path.read_bytes()
                except OSError:
                    pass
            # (a "no icon" marker without a .src file is from an older version, which also
            # wrote one after network errors - try those again)
            if miss.exists() and src.exists() and time.time() - miss.stat().st_mtime < 7 * 86400:
                return None
        self.icon_pool.submit(self._icon, entry, path, miss, src, tag)
        return None

    def _icon(self, entry, path, miss, src, tag):
        """Download an entry's icon (trying each possible source in turn), save it in the icon
        cache and send it to its card. A source that has no icon is remembered for a week."""
        data, transient = b"", False
        for url in self._icon_urls(entry.cfg):
            try:
                data = _get(url() if callable(url) else url, 4_000_000, plain_ua=True)
            except urllib.error.HTTPError:
                data = b""                       # e.g. 404: there really is nothing there
            except Exception:
                data, transient = b"", True      # offline / timeout: try again next start
            if data and not QImage.fromData(data).isNull():
                break
            data = b""
        try:
            _config.ICON_DIR.mkdir(parents=True, exist_ok=True)
            if data:
                path.write_bytes(data)
                miss.unlink(missing_ok=True)
                T.write_safely(src, tag)
                self.bridge.icon_ready.emit(entry.id, data)
            elif not transient:
                path.unlink(missing_ok=True)
                miss.touch()
                T.write_safely(src, tag)
        except OSError:
            pass

    @staticmethod
    def _icon_urls(cfg):
        """Where an entry's icon may come from, best first: its own "icon" link, else Flathub,
        a Forgejo repository's own picture, or the website's favicon. Not the GitHub / Forgejo
        owner's profile picture: that's a person or organisation, often not the project. Some
        are functions, called only when needed (they cost a request)."""
        if cfg.get("icon"):
            return [cfg["icon"]]
        urls = []
        if cfg.get("flathub"):
            def flathub(app=cfg["flathub"]):
                info = json.loads(_get(f"https://flathub.org/api/v2/appstream/{app}", 2_000_000))
                return info.get("icon") or ""
            urls.append(flathub)
        repo = cfg.get("repo") or (cfg.get("repos") or [""])[0]
        if cfg.get("source") == "forgejo":
            def forgejo(host=cfg["host"].rstrip("/"), repo=repo):
                info = json.loads(_get(f"{host}/api/v1/repos/{repo}", 2_000_000))
                return info.get("avatar_url") or ""        # the repository's picture, if it has one
            urls.append(forgejo)
        elif cfg.get("source") not in ("static", "sourceforge", "github", "nightly_link"):
            page = T.release_page(cfg)
            if page:
                u = urllib.parse.urlsplit(page)
                urls.append(f"{u.scheme}://{u.netloc}/favicon.ico")
        return urls


def _get(url, limit, plain_ua=False):
    """Download up to `limit` bytes (https only). plain_ua: identify as a script rather
    than a browser - some forges answer browser user agents with a bot-check page."""
    if not url.startswith("https://"):
        raise ValueError("https only")
    req = urllib.request.Request(url, headers={"User-Agent": T.PLAIN_UA if plain_ua else T.UA})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(limit)


from . import bridge as _bridge, config as _config, ondisk as _ondisk, theme as _theme  # noqa: E402,F401  (used inside functions; imported last)
