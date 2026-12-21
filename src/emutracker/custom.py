# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""Your own entries: custom_emulators.json, custom_launchers.json, custom_tools.json."""
import json
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


# --------------------------------------------------------------------------
# Custom emulators, launchers and tools - added from the app (+ Custom) or the CLI
# (--add-project / --add-github / --add-link), one file per kind in the emulators folder:
#   custom_emulators.json   custom_launchers.json   custom_tools.json
#   {"<key>": {"name": "...", "source": "github", "repo": "owner/repo", "systems": [...]},
#    "<key>": {"name": "...", "source": "gitlab", "host": "https://gitlab.com", "repo": "group/project"},
#    "<key>": {"name": "...", "source": "forgejo", "host": "https://codeberg.org", "repo": "owner/repo"},
#    "<key>": {"name": "...", "source": "sourceforge", "project": "name"},
#    "<key>": {"name": "...", "source": "static", "urls": [{"url": "...", "os": "Windows"}],
#              "version": "1.0"}}
# (gitlab / forgejo / sourceforge since 1.8.0. Versions before 1.8.0 skip those entries, and
# when they add or remove a custom entry they save the file without them; from 1.8.0 on,
# save_custom keeps entries it can't use, so newer kinds survive older versions.)
# Launchers and tools have "about" (one line) instead of "systems". Keys start with
# "custom_", which the online list may not use, so the two never clash.
# --------------------------------------------------------------------------
CUSTOM_FILES = {"emulator": "custom_emulators.json", "launcher": "custom_launchers.json",
                "tool": "custom_tools.json"}
CUSTOM_WHAT = {"emulator": "emulator", "launcher": "launcher", "tool": "tool"}   # in messages


# Names Windows keeps for devices: a folder can't be called this, with or without an extension.
_WINDOWS_DEVICES = {"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))}


def name_problem(name):
    """Why `name` can't be a custom entry's name - each one gets a folder named after it,
    which must work on Windows, macOS and Linux - or "" if it's fine."""
    if not name.strip():
        return "give it a name"
    bad = sorted(set(re.findall(r'[<>:"/\\|?*]', name)))
    if bad:
        return f"a name can't contain {' '.join(bad)} (it is used as a folder name)"
    if any(ord(c) < 32 for c in name):
        return "a name can't contain tabs or other control characters"
    if name.startswith("_"):
        return "a name can't start with _ (Emu Tracker's own folders, like _archive, do)"
    if name.endswith((".", " ")) or name.startswith(" "):
        return "a name can't start with a space or end with a space or a dot (Windows doesn't allow it)"
    if name.split(".")[0].strip().lower() in _WINDOWS_DEVICES:
        return f"{name} is a name Windows keeps for itself - pick another"
    return ""


def table_for(kind):
    """The definitions table of a kind: EMULATORS, LAUNCHERS or TOOLS."""
    return _lists.EMULATORS if kind == "emulator" else _folders.SIDE_LISTS[kind]["table"]


def load_custom(root, kind):
    """Merge one kind's custom file (custom_emulators.json...) into its table. Entries that
    can't be used are skipped. Returns the custom entries {key: cfg}."""
    path = Path(root) / CUSTOM_FILES[kind]
    try:
        data = _read_custom(path)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"!! couldn't read {path}: {e}. Your own {CUSTOM_WHAT[kind]} entries aren't shown until "
              f"that's put right.")
        return {}
    good = {}
    for key, cfg in data.items():
        if not _usable(cfg):
            continue
        cfg = dict(cfg, custom=True)
        if kind == "emulator":
            cfg["systems"] = list(cfg.get("systems") or [])
        else:                           # what the launcher / tool lists expect to find
            cfg.setdefault("about", "")
            cfg.setdefault("platforms", "")
            cfg.update(kind=kind, nightly_dir="pre-release", nightly_label="pre-release")
        good[key] = cfg
        table_for(kind)[key] = cfg
    return good


def _read_custom(path):
    """A custom file's entries. OSError if it can't be read, ValueError if it's damaged."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("it isn't a list of entries by name")
    return data


def _keep_damaged(path):
    """Copy a damaged custom file to <name>.damaged (.damaged2...), before it's written anew."""
    n = 1
    while (copy := path.with_name(f"{path.name}.damaged{n if n > 1 else ''}")).exists():
        n += 1
    shutil.copy2(path, copy)
    print(f"!! {path} is damaged: kept a copy as {copy.name}")


def _usable(cfg):
    """Can this version use a custom entry as saved in the file?"""
    return isinstance(cfg, dict) and isinstance(cfg.get("name"), str) and not name_problem(cfg["name"]) \
        and not source_problem(cfg)


def load_custom_emulators(root):
    """Load the custom emulators, launchers and tools into their tables.
    Returns {kind: {key: cfg}}."""
    return {kind: load_custom(root, kind) for kind in CUSTOM_FILES}


def add_custom_emulator(root, cfg, kind="emulator"):
    """Add a custom emulator / launcher / tool ({"name", "source": "github", "repo"} or
    {"name", "source": "static", "urls"}) to its custom file. Returns its key; ValueError if
    the name is already used or can't be a folder name (each one gets a folder named after it)."""
    problem = name_problem(cfg["name"]) or source_problem(cfg)
    if problem:
        raise ValueError(problem)
    clash = [c["name"].lower() for t in (_lists.EMULATORS, _lists.LAUNCHERS, _lists.TOOLS) for c in t.values()]
    if cfg["name"].lower() in clash:
        raise ValueError(f"there is already an entry called {cfg['name']} - pick another name")
    custom = load_custom(root, kind)
    base = "custom_" + (re.sub(r"\W+", "_", cfg["name"].lower()).strip("_") or "entry")
    key, n = base, 2
    while _folders.kind_of(key)[0]:              # keys are shared by every kind (--only)
        key, n = f"{base}_{n}", n + 1
    custom[key] = dict(cfg, systems=list(cfg.get("systems") or [])) if kind == "emulator" else dict(cfg)
    save_custom(root, kind, custom)
    load_custom(root, kind)
    return key


def github_repo(text):
    """owner/repo from "owner/repo" or a GitHub link, or None."""
    text = text.strip().removesuffix(".git").rstrip("/")
    m = re.search(r"github\.com/([\w.-]+/[\w.-]+)", text) or re.fullmatch(r"([\w.-]+/[\w.-]+)", text)
    return m.group(1).removesuffix(".git") if m else None


# --------------------------------------------------------------------------
# Where a custom entry's releases come from
# --------------------------------------------------------------------------
CUSTOM_SOURCES = ("github", "gitlab", "forgejo", "sourceforge", "static")
_PART = r"[\w.-]+"
_HOST_RE = re.compile(r"https?://[A-Za-z0-9.-]+(:\d+)?")
# Forgejo / Gitea sites known without asking (others are recognised by asking the site)
FORGEJO_HOSTS = ("codeberg.org", "gitea.com")
# A link ending like this is a file to download, not a project page
_FILE_RE = re.compile(r"\.(zip|7z|rar|exe|msi|msix|appx|appimage|flatpak|deb|rpm|dmg|pkg|apk|ipa|"
                      r"tar|gz|tgz|xz|zst|bz2|txz|jar|iso|bin)$", re.I)


def source_problem(cfg):
    """Why a custom entry's source can't be used, or "" if it's fine."""
    src = cfg.get("source")
    if src not in CUSTOM_SOURCES:
        return f"unknown source {src!r}"
    repo = cfg.get("repo")
    repo = repo if isinstance(repo, str) else ""
    if any(part.strip(".") == "" for part in repo.split("/")) and src != "sourceforge" and repo:
        return "a repository name can't be only dots"
    if src in ("gitlab", "forgejo"):
        host = cfg.get("host")
        if not isinstance(host, str) or not _HOST_RE.fullmatch(host.rstrip("/")):
            return "the site's address must look like https://example.org"
    if src in ("github", "forgejo") and not re.fullmatch(f"{_PART}/{_PART}", repo):
        return "the repository must look like owner/repo"
    if src == "gitlab" and not re.fullmatch(f"{_PART}(/{_PART})+", repo):
        return "the project must look like group/project"
    if src == "sourceforge" and not re.fullmatch(_PART, str(cfg.get("project", ""))):
        return "give the SourceForge project's name"
    if src == "static" and not cfg.get("urls"):
        return "give at least one download link"
    return ""


# Path parts (after a project's own name) that mean a download, not a page: GitHub / Forgejo
# releases/download/..., GitLab /-/package_files/.../download, /-/raw/..., /uploads/...,
# SourceForge /files/.../download, Forgejo /attachments/<id>
_DOWNLOAD_PARTS = {"download", "downloads", "package_files", "raw", "uploads", "artifacts", "archive",
                   "attachments"}
# SourceForge's own subdomains (name.sourceforge.net is otherwise a project's own site)
_SOURCEFORGE_SITES = {"downloads", "prdownloads", "master", "web", "www", "sf", "svn", "git", "hg"}
CHECK_TIMEOUT = 8          # seconds per question when asking an unknown site what it is


def _sourceforge_subdomain(host):
    return host.count(".") == 2 and host.endswith((".sourceforge.net", ".sourceforge.io"))


def _is_download(host, path):
    """True if a link's path points at a file on a project site rather than at the project."""
    parts = [p for p in urllib.parse.unquote(path).split("/") if p]
    if not parts:
        return False
    is_file = bool(_FILE_RE.search(parts[-1]))
    if _sourceforge_subdomain(host):              # name.sourceforge.net: the project is the host
        return is_file or any(p in _DOWNLOAD_PARTS for p in parts)
    if parts[0] == "attachments":                 # Forgejo / Gitea: /attachments/<id>
        return True
    if "-" in parts:                              # GitLab: what follows /-/ says what it is
        after = parts[parts.index("-") + 1:]
        return bool(after) and (is_file or any(p in _DOWNLOAD_PARTS for p in after))
    if host == "gitlab.com":                      # group / subgroup names can be any word
        return len(parts) > 2 and is_file
    tail = parts[2:]                              # after owner/repo
    return bool(tail) and (is_file or any(p in _DOWNLOAD_PARTS for p in tail))


# Pages of a GitLab project linked without the "/-/" marker (GitLab still answers these)
_GITLAB_PAGES = {"tree", "blob", "releases", "tags", "issues", "merge_requests", "commits", "commit",
                 "wikis", "pipelines", "packages", "raw", "uploads"}


def _path_parts(path, gitlab=False):
    """A link's path as parts, without what follows a GitLab "/-/" or Forgejo "/releases"..."""
    parts = [p for p in urllib.parse.unquote(path).split("/") if p]
    if "-" in parts:                                   # gitlab.com/group/project/-/releases
        parts = parts[:parts.index("-")]
    elif gitlab:                                       # gitlab.com/group/project/releases
        cut = next((i for i, p in enumerate(parts) if i >= 2 and p in _GITLAB_PAGES), None)
        parts = parts[:cut] if cut is not None else parts
    if parts:
        parts[-1] = parts[-1].removesuffix(".git")
    return parts


def project_link(text):
    """A pasted project link -> a custom entry's source ({"source": ..., ...}), for the sites
    known without asking: GitHub (also plain owner/repo), gitlab.com, Codeberg, SourceForge.
    None for anything else (see identify_link)."""
    text = text.strip()
    if not re.match(r"https?://", text, re.I):
        if re.match(r"[\w.-]+\.[a-z]{2,}/", text, re.I):   # a link pasted without https://
            text = "https://" + text                       # (GitHub names have no dots)
        elif re.fullmatch(f"{_PART}/{_PART}", text.rstrip("/")):
            return {"source": "github", "repo": github_repo(text)}
        else:
            return None
    url = urllib.parse.urlsplit(text)
    host = (url.hostname or "").lower().removeprefix("www.")
    if _is_download(host, url.path):
        return None                     # a file on the project's site: identify_link says "file"
    parts = _path_parts(url.path, gitlab=host == "gitlab.com")
    if host == "github.com" and len(parts) >= 2:
        return {"source": "github", "repo": f"{parts[0]}/{parts[1]}"}
    if host == "gitlab.com" and len(parts) >= 2:
        return {"source": "gitlab", "host": "https://gitlab.com", "repo": "/".join(parts)}
    if host in FORGEJO_HOSTS and len(parts) >= 2:
        return {"source": "forgejo", "host": f"https://{host}", "repo": f"{parts[0]}/{parts[1]}"}
    if host == "sourceforge.net" and len(parts) >= 2 and parts[0] in ("projects", "p"):
        return {"source": "sourceforge", "project": parts[1]}
    if _sourceforge_subdomain(host) and host.split(".")[0] not in _SOURCEFORGE_SITES:
        return {"source": "sourceforge", "project": host.split(".")[0]}    # name.sourceforge.net
    return None


def identify_link(text, ask=True):
    """What a pasted link is, asking the site when needed:
        ("project", {"source": ..., ...})  a project whose releases Emu Tracker can follow
        ("file", url)                      a direct download (followed by watching the file)
    ValueError (the message says why) when it's neither, e.g. an ordinary web page.
    ask=False: don't ask an unknown site whether it's a Forgejo / GitLab (quicker, for links
    that are meant to be files)."""
    found = project_link(text)
    if found:
        return "project", found
    url = text.strip()
    if not re.match(r"https?://", url, re.I):
        raise ValueError(f"not a web link: {url}")
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        raise ValueError(f"not a valid web link: {url}") from None
    site = f"{parts.scheme.lower()}://{host}" + (f":{port}" if port else "")   # no user:password@
    path = _path_parts(parts.path)
    if ask and len(path) >= 2 and not _FILE_RE.search(path[-1]) and not _is_download(host, parts.path) \
            and _HOST_RE.fullmatch(site):
        # A self-hosted Forgejo / Gitea or GitLab? Ask the site the way each one answers
        # (once each, briefly: a site that doesn't answer isn't one).
        for source, api, key in (
                ("forgejo", f"{site}/api/v1/repos/{path[0]}/{path[1]}", "full_name"),
                ("gitlab", f"{site}/api/v4/projects/{urllib.parse.quote('/'.join(path), safe='')}",
                 "path_with_namespace")):
            info = _ask(api)
            if isinstance(info, dict) and isinstance(info.get(key), str):
                return "project", {"source": source, "host": site, "repo": info[key]}
    # Not a project: is it a file?
    agent = _net.PLAIN_UA if any(host == h or host.endswith("." + h) for h in _net.PLAIN_UA_HOSTS) \
        else _common.UA                 # SourceForge answers browsers with a "please wait" page
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": agent})
        with urllib.request.urlopen(req, timeout=CHECK_TIMEOUT * 2) as r:
            kind = r.headers.get_content_type()
            disposition = r.headers.get("Content-Disposition", "")
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise ValueError(f"nothing found at {url} (the site says {e.code} {e.reason})") from None
        return "file", url                         # some sites refuse HEAD; let the download try
    except Exception as e:
        raise ValueError(f"couldn't reach {url}: {e}") from None
    if kind in ("text/html", "application/xhtml+xml") and "attachment" not in disposition.lower():
        raise ValueError(f"{url} is a web page, not a download or a project whose releases Emu Tracker "
                         f"can follow (GitHub, GitLab, Codeberg / Forgejo / Gitea, SourceForge). "
                         f"Paste the link of the file itself instead.")
    return "file", url


def _ask(api):
    """One quick question to a site's API: its JSON answer, or None."""
    try:
        with _net.http_open(api, retries=1, timeout=CHECK_TIMEOUT) as r:
            return json.loads(r.read())
    except Exception:
        return None


# What load_custom adds to a launcher / tool: not saved
_CUSTOM_ADDED = {"custom", "kind", "nightly_dir", "nightly_label"}


def save_custom(root, kind, custom):
    """Write one kind's custom file (what load_custom added is not saved). Entries in the file
    that this version can't use (e.g. a kind of source added by a newer version) are kept as
    they are: saving here must never delete them. A damaged file is copied first; one that
    can't be read for now raises OSError and stays as it is."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / CUSTOM_FILES[kind]
    clean = {k: {kk: vv for kk, vv in v.items() if kk not in _CUSTOM_ADDED} for k, v in custom.items()}
    try:
        on_disk = _read_custom(path)
    except FileNotFoundError:
        on_disk = {}
    except ValueError:
        _keep_damaged(path)
        on_disk = {}
    for k, v in on_disk.items():
        if k not in clean and not _usable(v):
            clean[k] = v
    _common.write_safely(path, json.dumps(clean, indent=2))


from . import common as _common, folders as _folders, lists as _lists, net as _net  # noqa: E402,F401  (used inside functions; imported last)
