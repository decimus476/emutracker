# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""One fetcher per kind of download site (FETCHERS), release notes, project status."""
import hashlib
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------
# --explain sets this to a list; build_assets then adds (file name, why it was dropped)
# for each file it leaves out, which would otherwise vanish without a word.
DROPPED = None


def build_assets(cfg, items):
    """Filter raw {name,url,size,digest,sig} items into classified Assets."""
    exclude = re.compile(cfg["exclude"], re.I) if cfg.get("exclude") else None
    seen, assets = set(), []
    for it in items:
        name = it["name"]
        if name in seen:
            continue
        if exclude and exclude.search(name):
            if DROPPED is not None:
                DROPPED.append((name, "left out by this entry's exclude pattern"))
            continue
        seen.add(name)
        extra = _classify.extra_category(name)
        if not extra:                        # per-emulator rules, e.g. VICE's vice-3.10.tar.gz is source
            extra = next((cat for cat, rx in cfg.get("extra_re", []) if re.search(rx, name, re.I)), "")
        if not extra and _classify.ALWAYS_SKIP_RE.search(name):
            if DROPPED is not None:
                DROPPED.append((name, "never downloaded (.txt, .json, .torrent, update files...)"))
            continue
        os_name = _classify.detect_os(name, it.get("default_os") or cfg.get("default_os"))
        if not os_name:
            os_name = "Linux" if name.lower().endswith(".dockerimage") else "Other"
            extra = extra or "unsorted"      # no OS and no category: keep it as unsorted
        digest = it.get("digest") or ""
        assets.append(_model.Asset(name, it["url"], os_name, it.get("size", 0), digest,
                            it.get("sig") or digest, extra))
    return assets


def _gh_release(repo, nightly, tag=None, tag_re=None):
    """One GitHub release as JSON: a pinned tag, the newest release of any kind
    (nightly), or the one GitHub marks "latest" (stable), falling back to the newest
    non-draft release when a project only publishes pre-releases.
    tag_re: only releases whose tag matches count - for a repository that also publishes
    other things as releases (Provenance's PPSSPP engine builds, marked "latest").
    """
    api = f"https://api.github.com/repos/{repo}/releases"
    if tag:
        return _net.get_json(f"{api}/tags/{tag}")
    if tag_re:
        fits = [r for r in _net.get_json(f"{api}?per_page=30")
                if not r.get("draft") and re.search(tag_re, r.get("tag_name", ""))]
        rel = next((r for r in fits if nightly or not r.get("prerelease")), None) \
            or (fits[0] if fits and not nightly else None)     # (only pre-releases: the newest)
        if rel is None:
            raise RuntimeError(f"no release in {repo} has a tag matching {tag_re}")
        return rel
    if not nightly:
        try:
            return _net.get_json(f"{api}/latest")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            # /latest is also 404 when every release is a pre-release: fall through and
            # take the newest release of any kind (after checking the repository exists).
            print(f"    (no release marked 'latest' in {repo}; looking at all releases)")
    rel = next((r for r in _net.get_json(f"{api}?per_page=10") if not r.get("draft")), None)
    if rel is None:
        raise RuntimeError(f"no releases published in {repo} (source-only project?)")
    return rel


def github_error(repo, e):
    """Turn a GitHub HTTP error into a message that says what actually happened."""
    if not isinstance(e, urllib.error.HTTPError):
        return str(e)
    if e.code == 451:
        return ("blocked by GitHub for legal reasons (HTTP 451 - usually a DMCA takedown); "
                "the downloads are no longer available there")
    if e.code == 404:
        try:                              # is the repository itself gone, or just the release/tag?
            _net.get_json(f"https://api.github.com/repos/{repo}")
            return "the release or tag was not found (renamed or removed?)"
        except urllib.error.HTTPError as e2:
            if e2.code == 451:
                return github_error(repo, e2)
            if e2.code == 404:
                return "the repository no longer exists (deleted, renamed or made private)"
        except Exception:
            pass
        return "not found (HTTP 404)"
    if e.code == 401:
        return (f"GitHub rejected the token from {_common.GITHUB['source'] or 'your settings'} (HTTP 401) - "
                "it is mistyped, expired or revoked; make a new one (see README.txt)")
    headers = e.headers or {}
    if e.code == 429 or (e.code == 403 and (headers.get("X-RateLimit-Remaining") == "0"
                                            or headers.get("Retry-After"))):
        if _common.GITHUB["token"]:
            return (f"{_common.RATE_LIMITED} - GitHub's limit of 5,000 checks an hour with your "
                    "token; it resets within the hour")
        return (f"{_common.RATE_LIMITED} - GitHub's limit of 60 checks an hour without a token; "
                "add a GitHub token to raise it (see README.txt)")
    if e.code == 403:
        if _common.GITHUB["token"]:
            return "HTTP 403 - GitHub refused the request even with your token (it lacks access?)"
        return "HTTP 403 - GitHub refused the request"
    return str(e)


def fetch_github(cfg, nightly):
    """Latest release from GitHub (one or several repositories, optionally pinned tags).
    A rolling tag ("latest", "nightly", "release"...) gets its build date in the version
    label, so each build is archived under its own name.
    """
    repos = cfg.get("repos") or [cfg["repo"]]
    if nightly and cfg.get("nightly_repo"):
        repos = [cfg["nightly_repo"]]

    # "tag" pins one release; "tags" pins several (e.g. one per platform); "tag_os" says which
    # OS an untagged-looking filename belongs to for each pinned tag.
    pinned = cfg.get("tags") or ([cfg["tag"]] if cfg.get("tag") else [None])
    items, tags, stamps, errors, found = [], [], [], [], []
    for repo in repos:
        for want in pinned:
            label = f"{repo}@{want}" if want else repo
            try:
                rel = _gh_release(repo, nightly, want, None if want else cfg.get("tag_re"))
            except Exception as e:       # tolerate one missing repo/tag when several are configured
                e = github_error(repo, e)
                errors.append(f"{label}: {e}")
                print(f"    (skipping {label}: {e})")
                continue
            tags.append(rel["tag_name"])
            found.append(rel)
            tag_default = (cfg.get("tag_os") or {}).get(want)
            for a in rel.get("assets", []):
                stamps.append(a.get("updated_at") or "")
                items.append({"name": a["name"], "url": a["browser_download_url"],
                              "size": a.get("size", 0), "digest": a.get("digest"),
                              # identifies this exact upload, so an untouched file in a
                              # multi-repo / rolling release isn't treated as new
                              "sig": a.get("digest") or f"{a.get('updated_at')}|{a.get('size')}",
                              "default_os": tag_default})
    if not tags:
        raise RuntimeError("; ".join(errors) or "no releases found")

    assets = build_assets(cfg, items)
    if not assets and cfg.get("fallback_repo") and cfg["fallback_repo"] not in repos:
        print(f"    (no binaries in {repos[0]}; falling back to {cfg['fallback_repo']})")
        return fetch_github(dict(cfg, repo=cfg["fallback_repo"], repos=None, fallback_repo=None), nightly)

    version = ", ".join(dict.fromkeys(tags))
    # Rolling tags reuse a name, so include asset timestamps in the change key.
    key = f"{version}|{max(stamps, default='')}"
    if not any(re.search(r"\d", t) for t in tags) and max(stamps, default=""):
        # a rolling tag ("latest", "nightly", "release"...): show the build date, so each
        # build gets its own name in _archive instead of all being called "latest"
        version = f"{version} {max(stamps)[:10]}"
    # notes: one release's as they are; several (multi-repo / pinned tags) each under its tag
    bodies = [(r["tag_name"], (r.get("body") or "").strip()) for r in found]
    bodies = [(t, b) for t, b in dict(bodies).items() if b]
    notes = bodies[0][1] if len(bodies) == 1 else "\n\n".join(f"## {t}\n\n{b}" for t, b in bodies)
    # newest of publish dates and file uploads (a rolling tag keeps its 2021 date while
    # its files are replaced with new builds)
    date = max([r.get("published_at") or "" for r in found] + stamps)[:10]
    return _model.Release(version, key, assets, notes=_model._notes(notes), date=date,
                          url=found[0].get("html_url", ""), partial=bool(errors))


def fetch_forgejo(cfg, nightly):
    """Forgejo/Gitea hosts (Eden, Ryubing). Uses the Gitea-compatible /api/v1."""
    host = cfg["host"].rstrip("/")
    repo = cfg["nightly_repo"] if nightly and cfg.get("nightly_repo") else cfg["repo"]
    base = f"{host}/api/v1/repos/{repo}/releases"
    if nightly:
        rel = next((r for r in _net.get_json(f"{base}?limit=10") if not r.get("draft")), None)
        if rel is None:
            raise RuntimeError(f"no releases found in {repo}")
    else:
        rel = _net.get_json(f"{base}/latest")

    items = [{"name": a["name"], "url": a["browser_download_url"], "size": a.get("size", 0)}
             for a in rel.get("assets", [])]
    if not items:   # some projects only list files as links in the release notes (https only)
        urls = re.findall(r"https://[^\s)\]\"'<>]+\.(?:AppImage|deb|rpm|zip|7z|dmg|apk|tar\.(?:gz|xz|zst))",
                          rel.get("body") or "")
        items = [{"name": urllib.parse.unquote(u.rsplit("/", 1)[-1]), "url": u} for u in dict.fromkeys(urls)]

    assets = build_assets(cfg, items)
    if not assets:
        raise RuntimeError("release has no downloadable binaries")
    stamp = rel.get("published_at") or rel.get("created_at") or ""
    return _model.Release(rel["tag_name"], f"{rel['tag_name']}|{stamp}", assets,
                   notes=_model._notes(rel.get("body")), date=stamp[:10], url=rel.get("html_url", ""))


def fetch_gitlab(cfg, nightly):
    """Latest release from a GitLab project (release links and uploaded files)."""
    host = cfg["host"].rstrip("/")
    project = urllib.parse.quote(cfg["repo"], safe="")
    rels = _net.get_json(f"{host}/api/v4/projects/{project}/releases?per_page=5")
    if not rels:
        raise RuntimeError("no releases found")
    rel = rels[0]
    links = (rel.get("assets") or {}).get("links", [])
    items = []
    for l in links:
        url = l.get("direct_asset_url") or l.get("url")
        if url:
            items.append({"name": urllib.parse.unquote(url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]),
                          "url": url})
    assets = build_assets(cfg, items)
    if not assets:
        raise RuntimeError("release has no downloadable binaries")
    stamp = rel.get("released_at") or rel.get("created_at") or ""
    return _model.Release(rel["tag_name"], f"{rel['tag_name']}|{stamp}", assets,
                   notes=_model._notes(rel.get("description")), date=stamp[:10],
                   url=(rel.get("_links") or {}).get("self", ""))


def fetch_sourceforge(cfg, nightly):
    """SourceForge project file feed (PPSSPP publishes binaries here, not on GitHub).
    By default each version has its own folder (/1.19.3/file). Projects that keep files
    in fixed folders (VICE: /releases/binaries/windows/GTK3VICE-3.10-win64.zip) set
    "sf_path" (only files under this folder) and "sf_version_re" (version in the filename)."""
    project = cfg["project"]
    xml = _net.get_text(f"https://sourceforge.net/projects/{project}/rss?path=/&limit=100")
    media = "{http://video.search.yahoo.com/mrss/}"
    entries, meta = [], {}
    for item in ET.fromstring(xml).iter("item"):
        title = (item.findtext("title") or "").strip()
        if cfg.get("sf_version_re"):
            if not title.startswith(cfg.get("sf_path", "/")):
                continue
            folder, _, fname = title.rpartition("/")
            mv = re.search(cfg["sf_version_re"], fname)
            m = mv and (mv.group(1), folder.lstrip("/"), fname)
        else:
            m = re.match(r"^/?(v?\d+(?:\.\d+)+)/([^/]+)$", title)
            m = m and (m.group(1), m.group(1), m.group(2))
        if m:
            vtext, sub, fname = m
            ver = tuple(int(x) for x in vtext.lstrip("v").split("."))
            entries.append((ver, sub, fname, vtext))
            # The feed gives each file's size and MD5 checksum; used to verify the download.
            content = item.find(f"{media}content")
            if content is not None:
                h = content.find(f"{media}hash")
                algo = (h.get("algo") or "").lower() if h is not None else ""
                size = content.get("filesize") or "0"
                meta[(sub, fname)] = {
                    "size": int(size) if size.isdigit() else 0,
                    "digest": f"{algo}:{h.text.strip().lower()}" if algo and h.text else ""}
    if not entries:
        raise RuntimeError("no versioned files found in the SourceForge feed")
    latest = max(e[0] for e in entries)
    version = next(e[3] for e in entries if e[0] == latest)
    items = [dict({"name": n, "url": f"https://downloads.sourceforge.net/project/{project}/"
                                    f"{urllib.parse.quote(f)}/{urllib.parse.quote(n)}"}, **meta.get((f, n), {}))
             for v, f, n, _ in entries if v == latest]
    assets = build_assets(cfg, items)
    if not assets:
        raise RuntimeError("no binaries in the latest folder")
    return _model.Release(version, f"{version}|" + ",".join(sorted(a.name for a in assets)), assets)


def fetch_dolphin(cfg, nightly):
    """Dolphin: try the updater JSON endpoint, fall back to scraping the download page."""
    branch = "dev" if nightly else "beta"
    assets, version = [], None

    try:
        data = _net.get_json(f"https://dolphin-emu.org/update/latest/{branch}")
        version = data.get("shortrev") or data.get("version")
        for art in data.get("artifacts", []):
            url = art.get("url", "")
            name = url.rsplit("/", 1)[-1]
            os_name = dolphin_os(name, art.get("name", ""))
            if url and os_name:
                assets.append(_model.Asset(name, url, os_name))
    except Exception as e:
        print(f"    (dolphin update API failed: {e}; scraping download page)")

    if not assets:
        html = _net.get_text("https://dolphin-emu.org/download/")
        kind = "builds" if nightly else "releases"
        urls = re.findall(
            rf"https://dl\.dolphin-emu\.org/{kind}/[^\"'\s<>]+\.(?:7z|zip|dmg|apk)", html)
        if not urls:
            raise RuntimeError("couldn't find any Dolphin download links")
        first_dir = urls[0].rsplit("/", 1)[0]          # newest group is listed first
        for url in dict.fromkeys(urls):
            if url.rsplit("/", 1)[0] != first_dir:
                continue
            name = url.rsplit("/", 1)[-1]
            os_name = dolphin_os(name, "")
            if os_name:
                assets.append(_model.Asset(name, url, os_name))
        m = re.search(r"dolphin-(?:master-)?([\w.\-]+?)-(?:x64|ARM64|universal)", urls[0], re.I)
        version = version or (m.group(1) if m else first_dir.rsplit("/", 1)[-1])

    if not assets:
        raise RuntimeError("no Dolphin assets found")
    return _model.Release(str(version), str(version) + "|" + ",".join(sorted(a.name for a in assets)), assets)


def dolphin_os(filename, label):
    """Which OS a Dolphin download is for, from its filename and the site's label."""
    text = f"{filename} {label}".lower()
    if filename.lower().endswith(".apk") or "android" in text:
        return "Android"
    if filename.lower().endswith(".dmg") or "macos" in text or "universal" in text:
        return "macOS"
    if "linux" in text or filename.lower().endswith(".appimage"):
        return "Linux"
    if filename.lower().endswith((".7z", ".zip", ".exe", ".msi")):
        return "Windows"
    return None


def add_flathub(cfg, rel):
    """Add Flathub's .flatpakref installer (a small file that installs the latest
    Flatpak with `flatpak install --from <file>`) for emulators that publish there.
    Flathub bundles can't be downloaded directly, so the .flatpakref is the
    standard way to grab the Flatpak. Skipped if the release already ships a .flatpak.

    The .flatpakref always points at the newest Flathub build, so it never needs
    re-downloading and does not take part in the release key. (Earlier versions put
    the Flathub version into the key, which made the key depend on --os/--linux-formats
    and on whether the Flathub API answered - causing false "updates".)"""
    app_id = cfg.get("flathub")
    if not app_id or any(_classify.linux_format(a.name) == "flatpak" for a in rel.assets):
        return
    rel.assets.append(_model.Asset(f"{app_id}.flatpakref",
                            f"https://dl.flathub.org/repo/appstream/{app_id}.flatpakref", "Linux",
                            sig=f"flathub:{app_id}"))


PJ64_BASE = "https://www.pj64-emu.com"


def resolve_filename(url, fallback):
    """Open the file URL (without reading the body) to learn the real filename."""
    with _net.http_open(url) as r:
        if "text/html" in r.headers.get("Content-Type", ""):
            raise RuntimeError(f"{url} returned a web page instead of a file")
        cd = r.headers.get("Content-Disposition", "")
        m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", cd, re.I)
        if m:
            return urllib.parse.unquote(m.group(1)).strip()
        tail = urllib.parse.unquote(r.geturl().split("?")[0].rstrip("/").rsplit("/", 1)[-1])
        if re.search(r"\.\w{2,4}$", tail):
            return tail
    return fallback


def fetch_pj64(cfg, nightly):
    """Project64: public-releases page -> download page -> /file/<slug>/ link."""
    if nightly:
        raise RuntimeError("Project64 development builds are Patreon-only; use stable")

    html = _net.get_text(f"{PJ64_BASE}/public-releases")
    links = list(dict.fromkeys(
        urllib.parse.urljoin(PJ64_BASE + "/", m)
        for m in re.findall(r"(?:https?://(?:www\.)?pj64-emu\.com)?/download/project64[\w\-.]*", html)))

    # Parse "project64-3-0-1-installer" / "project64-v2-3-2" into (version tuple, kind)
    parsed = []
    for url in links:
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        m = re.match(r"^project64-v?(\d+(?:-\d+)*)(?:-(installer|zip))?$", slug)
        if m:
            parsed.append((tuple(int(x) for x in m.group(1).split("-")), m.group(2), url))
    if not parsed:
        raise RuntimeError("couldn't find any Project64 download links")

    latest = max(v for v, _, _ in parsed)
    version = ".".join(map(str, latest))
    assets, file_slugs = [], []
    for v, kind, page_url in parsed:
        if v != latest:
            continue
        page = _net.get_text(page_url)
        m = re.search(r"(?:https?://(?:www\.)?pj64-emu\.com)?/file/[\w\-.]+/?", page)
        if not m:
            print(f"    (no file link found on {page_url})")
            continue
        file_url = urllib.parse.urljoin(PJ64_BASE + "/", m.group(0))
        file_slugs.append(file_url.rstrip("/").rsplit("/", 1)[-1])
        ext = ".exe" if kind == "installer" else ".zip"
        fallback = file_slugs[-1] + ext
        assets.append(_model.Asset(resolve_filename(file_url, fallback), file_url, "Windows"))

    if not assets:
        raise RuntimeError("no Project64 files found")
    return _model.Release(version, version + "|" + ",".join(sorted(file_slugs)), assets)


def fetch_mednafen(cfg, nightly):
    """Mednafen publishes Windows zips + source on mednafen.github.io."""
    if nightly:
        raise RuntimeError("Mednafen has no nightly channel; use stable")
    html = _net.get_text("https://mednafen.github.io/releases/")
    found = {}
    for m in re.finditer(r"files/(mednafen-(\d+(?:\.\d+)+)-win(?:64|32)\.zip)", html):
        found.setdefault(tuple(int(x) for x in m.group(2).split(".")), []).append(m.group(1))
    if not found:
        raise RuntimeError("couldn't find Mednafen downloads")
    latest = max(found)
    version = ".".join(map(str, latest))
    items = [{"name": n, "url": "https://mednafen.github.io/releases/files/" + n}
            for n in dict.fromkeys(found[latest])]
    return _model.Release(version, version, build_assets(cfg, items))


def _ver_tuple(v):
    """'v1.5.0' / 'v1.5.0-1133-gabc123' -> (1, 5, 0)"""
    return tuple(int(x) for x in re.findall(r"\d+", v.split("-")[0]))


def fetch_redream(cfg, nightly):
    """Redream: stable is v1.5.0; the dev channel carries the current builds."""
    html = _net.get_text("https://redream.io/download")
    pat = re.compile(r"/download/(redream\.([\w]+)-([\w\-]+?)-(v[\d.]+(?:-(\d+)-g[0-9a-f]+)?)\.(?:zip|tar\.gz))")
    rows = []
    for m in pat.finditer(html):
        name, _arch, plat, ver, count = m.groups()
        if "raspberry" in plat:
            continue
        rows.append((ver, int(count) if count else None, name))
    pick = [r for r in rows if (r[1] is not None) == bool(nightly)]
    if not pick:
        raise RuntimeError("no Redream builds found for this channel")

    # Newest = highest version number, then highest dev build count. (Comparing only the
    # build count picked every stable version at once if the page listed more than one.)
    def rank(r):
        """Sort key: version number, then build number (higher = newer)."""
        return (_ver_tuple(r[0]), r[1] or 0)
    best = max(rank(r) for r in pick)
    chosen = [r for r in pick if rank(r) == best]
    ver = chosen[0][0]
    items = [{"name": n, "url": "https://redream.io/download/" + n}
             for n in dict.fromkeys(r[2] for r in chosen)]
    return _model.Release(ver, ver, build_assets(dict(cfg, default_os=None), items))


def _index_links(url):
    """Hrefs from an Apache-style directory listing."""
    html = _net.get_text(url)
    return [urllib.parse.unquote(h) for h in re.findall(r'href="([^"?#]+)"', html)], html


def fetch_yabause(cfg, nightly):
    """Yabause: tuxfamily directory listings (stable per-version folders, rolling dev folder)."""
    base = "https://download.tuxfamily.org/yabause/releases/"
    if nightly:
        links, html = _index_links(base + "travis-ci/")
        names = [l for l in links if re.match(r"yabause-latest-.+\.(zip|apk|exe)$", l)]
        if not names:
            raise RuntimeError("no Yabause dev builds found")
        # The listing rows carry sizes/dates, so use them to detect a rebuilt 'latest' file.
        stamp = hashlib.sha1(re.sub(r"<[^>]+>", " ", html).encode()).hexdigest()[:10]
        items = [{"name": n, "url": base + "travis-ci/" + n} for n in names]
        return _model.Release("dev-" + stamp, "dev-" + stamp, build_assets(cfg, items))

    dirs, _ = _index_links(base)
    vers = sorted({tuple(int(x) for x in d.strip("/").split("."))
                   for d in dirs if re.fullmatch(r"\d+(?:\.\d+)+/", d)}, reverse=True)
    picked, platforms, versions = {}, set(), []
    for v in vers:                       # newest first; take each platform from its newest folder
        vs = ".".join(map(str, v))
        links, _ = _index_links(f"{base}{vs}/")
        here = set()
        for n in links:
            m = re.fullmatch(r"yabause-[\d.]+-(win64|win32|mac)\.(?:zip|exe)", n)
            if m and m.group(1) not in platforms:
                # keyed by filename, so both the .zip and the .exe installer are kept
                picked[n] = {"name": n, "url": f"{base}{vs}/{n}"}
                here.add(m.group(1))
        if here:
            versions.append(vs)
        platforms |= here
        if len(platforms) >= 3:
            break
    if not picked:
        raise RuntimeError("no Yabause binaries found")
    version = max(versions, key=lambda x: tuple(int(i) for i in x.split(".")))
    return _model.Release(version, version + "|" + ",".join(sorted(picked)),
                   build_assets(cfg, list(picked.values())))


def fetch_static(cfg, nightly):
    """Fixed download links (for projects with no release API).

    In EMULATORS, give "urls": a list of either plain URL strings or dicts:
        {"url": "https://host/file.zip", "os": "Windows", "name": "optional-filename.zip"}
    The OS is guessed from the filename when "os" is omitted. A change is detected from
    the server's ETag / Last-Modified / size, so a re-uploaded file is downloaded again.
    If a server can't be reached for now, the check fails (a server that only refuses
    this kind of question doesn't count: its file is downloaded if it isn't there).
    Optional "version": "3.64" is just a label shown in the output.
    """
    urls = cfg.get("urls") or []
    if not urls:
        print("  No download links configured yet - add them to this entry's \"urls\" list. Skipping.")
        return None
    items, sigs = [], []
    for u in urls:
        spec = {"url": u} if isinstance(u, str) else dict(u)
        url = spec["url"]
        sig, size, fname = "", 0, None
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": _common.UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                h = r.headers
                sig = "|".join(h.get(k, "") for k in ("ETag", "Last-Modified", "Content-Length"))
                size = int(h.get("Content-Length") or 0)
                m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)\"?", h.get("Content-Disposition", ""), re.I)
                fname = urllib.parse.unquote(m.group(1)).strip() if m else None
        except Exception as e:
            if _net.temporary_error(e):
                # Without the server's answer the file would look changed, and be downloaded
                # and archived again. A failed check changes nothing; the next one sorts it out.
                raise RuntimeError(f"couldn't check {url}: {e}") from None
            print(f"    (couldn't check {url}: {e}; will download if not present)")
        name = spec.get("name") or fname or urllib.parse.unquote(url.split("?")[0].rstrip("/").rsplit("/", 1)[-1])
        item = {"name": name, "url": url, "size": size, "sig": f"static:{sig}" if sig.strip("|") else ""}
        if spec.get("os"):
            item["os"] = spec["os"]
        items.append(item)
        sigs.append(f"{name}:{sig}")
    assets = build_assets(dict(cfg, default_os=None), [i for i in items if "os" not in i])
    for it in items:
        if "os" in it:
            assets.append(_model.Asset(it["name"], it["url"], it["os"], it.get("size", 0), sig=it["sig"]))
    known = {a.name for a in assets}
    for it in items:
        if it["name"] not in known:
            print(f"    !! can't tell which OS {it['name']} is for - write it as "
                  f"{{\"url\": \"...\", \"os\": \"Windows\"}} (Windows / Linux / macOS / Android)")
    if not assets:
        raise RuntimeError("none of the configured files could be matched to an OS")
    stamp = hashlib.sha1("|".join(sorted(sigs)).encode()).hexdigest()[:10]
    label = cfg.get("version") or f"static-{stamp}"
    return _model.Release(label, f"{label}|{stamp}", assets)


def fetch_page(cfg, nightly):
    """Download links scraped from a web page (for sites with no release API).
    cfg: "page" (URL), "link_re" (regex for the file links), "os_rules" (list of
    (text in filename, OS) - first match wins). Change detection is the same as for
    "static" sources: the server's ETag / Last-Modified / size of each file."""
    if nightly:
        raise RuntimeError("this site only offers one build per platform; use stable")
    html = _net.get_text(cfg["page"])
    urls, versions = [], {}
    for url in dict.fromkeys(re.findall(cfg["link_re"], html)):
        name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
        os_name = next((o for text, o in cfg["os_rules"] if text in name.lower()), None)
        if not os_name:
            print(f"    (can't tell which OS {name} is for - skipping)")
            continue
        urls.append({"url": url, "os": os_name})
        m = re.search(r"(\d+)[.\-](\d+)[.\-](\d+)", name)
        if m:
            versions.setdefault(".".join(m.groups()), []).append(os_name)
    if not urls:
        raise RuntimeError(f"no download links found on {cfg['page']} (page layout changed?)")
    label = ", ".join(f"{v} ({'/'.join(o)})" for v, o in sorted(versions.items())) or None
    return fetch_static(dict(cfg, urls=urls, version=label))


def fetch_page_versions(cfg, nightly):
    """A download page that lists every version (Altirra). cfg: "page" (URL) and
    "link_re" (regex for the file links; group 1 = version). The newest version's
    files are taken."""
    if nightly:
        raise RuntimeError("this site only lists stable releases; use stable")
    html = _net.get_text(cfg["page"])
    found = {}
    for m in re.finditer(cfg["link_re"], html):
        url = urllib.parse.urljoin(cfg["page"], m.group(0))
        found.setdefault(_ver_tuple(m.group(1)), (m.group(1), []))[1].append(url)
    if not found:
        raise RuntimeError(f"no download links found on {cfg['page']} (page layout changed?)")
    version, urls = found[max(found)]
    items = [{"name": urllib.parse.unquote(u.rsplit("/", 1)[-1]), "url": u} for u in dict.fromkeys(urls)]
    assets = build_assets(cfg, items)
    if not assets:
        raise RuntimeError(f"no downloadable files for {version}")
    return _model.Release(version, f"{version}|" + ",".join(sorted(a.name for a in assets)), assets)


def fetch_nightly_link(cfg, nightly):
    """Builds from a project's GitHub Actions, through nightly.link (no GitHub login needed).
    Panda3DS's download page links these. cfg: "repo", "branch", "workflows":
    {workflow: label for the saved filename}. Each build artifact is identified by its id,
    so a file is downloaded again only when a newer build replaces it. GitHub deletes
    artifacts after a while when a project has no new builds; then nothing is found."""
    if nightly:
        raise RuntimeError("these are already development builds; use stable")
    base = f"https://nightly.link/{cfg['repo']}/workflows"
    items, ids, runs = [], [], []
    for wf, label in cfg["workflows"].items():
        wf_url = f"{base}/{wf}/{cfg.get('branch', 'master')}"
        try:
            page = _net.get_text(wf_url)
        except Exception as e:
            print(f"    (no builds from {wf}: {e})")
            continue
        for link in dict.fromkeys(re.findall(rf'href="({re.escape(wf_url)}/[^"/]+?)\.zip"', page)):
            art = urllib.parse.unquote(link.rsplit("/", 1)[-1])
            try:
                detail = _net.get_text(link)
            except Exception as e:
                print(f"    (skipping {art}: {e})")
                continue
            m_art = re.search(r"/actions/artifacts/(\d+)\.zip", detail)
            m_run = re.search(r"/actions/runs/(\d+)/", detail)
            if not m_art:
                continue
            words = re.sub(r"[^A-Za-z0-9_.]+", "-", art).strip("-")
            name = "-".join(x for x in (cfg["name"], label, words) if x) + ".zip"
            url = f"https://nightly.link/{cfg['repo']}/actions/artifacts/{m_art.group(1)}.zip"
            items.append({"name": name, "url": url, "sig": f"artifact:{m_art.group(1)}"})
            ids.append(m_art.group(1))
            if m_run:
                runs.append(int(m_run.group(1)))
    if not items:
        raise RuntimeError("no builds available (GitHub may have expired them)")
    assets = build_assets(cfg, items)
    version = f"build {max(runs)}" if runs else "build"
    return _model.Release(version, "artifacts:" + ",".join(sorted(ids)), assets)


RETROARCH_STABLE = "https://buildbot.libretro.com/stable/"
# (folder under the version, OS, label used in the saved filename)
RETROARCH_PLATFORMS = [("windows/x86_64/", "Windows", "windows-x86_64"),
                       ("windows/x86/", "Windows", "windows-x86"),
                       ("linux/x86_64/", "Linux", "linux-x86_64"),
                       ("linux/x86/", "Linux", "linux-x86"),
                       ("apple/osx/universal/", "macOS", "macos-universal"),
                       ("apple/osx/x86_64/", "macOS", "macos-x86_64"),
                       ("apple/ios-arm64/", "iOS", "ios-arm64"),
                       ("android/", "Android", "android")]


def fetch_retroarch(cfg, nightly):
    """RetroArch stable builds from buildbot.libretro.com/stable/<version>/<platform>/.
    Every platform's file is called RetroArch.7z etc., so files are saved with the
    version and platform in the name, e.g. RetroArch-1.22.2-windows-x86_64.7z."""
    if nightly:
        raise RuntimeError("RetroArch nightlies aren't supported yet; use stable")
    listing = _net.get_text(RETROARCH_STABLE)
    versions = {tuple(int(x) for x in v.split(".")) for v in re.findall(r"/stable/(\d+(?:\.\d+)+)/", listing)}
    if not versions:
        raise RuntimeError("couldn't find any RetroArch versions on the buildbot")
    ver = ".".join(map(str, max(versions)))
    assets = []
    for folder, os_name, label in RETROARCH_PLATFORMS:
        try:
            page = _net.get_text(f"{RETROARCH_STABLE}{ver}/{folder}")
        except Exception as e:
            print(f"    (no {label} folder for {ver}: {e})")
            continue
        prefix = f"/stable/{ver}/{folder}"
        for f in dict.fromkeys(re.findall(rf'href="{re.escape(prefix)}([^"/?#]+)"', page)):
            f = urllib.parse.unquote(f)
            stem, _, ext = f.partition(".")
            kind = re.sub(r"Win(?:32|64)-", "", stem.replace("RetroArch", "")).strip("_-")
            name = f"RetroArch-{ver}-{label}" + (f"-{kind}" if kind else "") + f".{ext}"
            assets.append(_model.Asset(name, f"{RETROARCH_STABLE}{ver}/{folder}{urllib.parse.quote(f)}", os_name,
                                extra="cores" if "cores" in kind.lower() else ""))
    if not assets:
        raise RuntimeError(f"no RetroArch {ver} builds found on the buildbot")
    return _model.Release(ver, ver + "|" + ",".join(sorted(a.name for a in assets)), assets)


FETCHERS = {"github": fetch_github, "page": fetch_page, "page_versions": fetch_page_versions,
            "nightly_link": fetch_nightly_link, "retroarch": fetch_retroarch, "forgejo": fetch_forgejo, "gitlab": fetch_gitlab,
            "sourceforge": fetch_sourceforge, "static": fetch_static, "mednafen": fetch_mednafen,
            "redream": fetch_redream, "yabause": fetch_yabause, "dolphin": fetch_dolphin, "pj64": fetch_pj64}

# Sources whose fetcher has a real nightly / pre-release channel (the others refuse it).
NIGHTLY_SOURCES = {"github", "forgejo", "dolphin", "redream", "yabause"}


def fetch_release(cfg, nightly):
    """The source's latest release, with the Flathub installer added (stable only) -
    exactly what process() works from. None if the source has nothing configured."""
    rel = FETCHERS[cfg["source"]](cfg, nightly)
    if rel is not None and not nightly:
        add_flathub(cfg, rel)
    return rel


def asset_rel_path(cfg, a, nightly):
    """Where a file goes, relative to the emulator folder: [<OS>/][nightly/][extras/<type>/]<file>."""
    parts = ([a.os] if _classify.SETTINGS["layout"] == "by_os" else []) \
        + ([cfg.get("nightly_dir", "nightly")] if nightly else []) \
        + (["extras", _classify.EXTRA_DIRS[a.extra]] if a.extra else []) + [_files.safe_name(a.name)]
    return "/".join(parts)


INACTIVE_DAYS = 730          # no release for this long = shown as inactive (2 years)


def project_archived(cfg):
    """True if the project's repository is archived (read-only for good: no more releases),
    False if not, None if this source can't tell (download pages, SourceForge...)."""
    src, repo = cfg.get("source"), cfg.get("repo") or (cfg.get("repos") or [""])[0]
    if not repo or "/" not in repo:
        return None
    if src in ("github", "nightly_link"):
        return bool(_net.get_json(f"https://api.github.com/repos/{repo}").get("archived"))
    if src == "forgejo" and cfg.get("host"):
        return bool(_net.get_json(f"{cfg['host'].rstrip('/')}/api/v1/repos/{repo}").get("archived"))
    if src == "gitlab" and cfg.get("host"):
        project = urllib.parse.quote(repo, safe="")
        return bool(_net.get_json(f"{cfg['host'].rstrip('/')}/api/v4/projects/{project}").get("archived"))
    return None


def days_since(date):
    """Whole days since a YYYY-MM-DD date, or None if it can't be read."""
    try:
        return (datetime.now() - datetime.strptime(date[:10], "%Y-%m-%d")).days
    except (TypeError, ValueError):
        return None


def project_page(cfg):
    """The project's own page: its GitHub / Forgejo / GitLab repository, SourceForge project or
    website - or "" if none is known."""
    src, repo = cfg.get("source"), cfg.get("repo") or (cfg.get("repos") or [""])[0]
    if src in ("github", "nightly_link") and repo:
        return f"https://github.com/{repo}"
    if src in ("forgejo", "gitlab") and cfg.get("host") and repo:
        return f"{cfg['host'].rstrip('/')}/{repo}"
    if src == "sourceforge" and cfg.get("project"):
        return f"https://sourceforge.net/projects/{cfg['project']}/"
    return cfg.get("homepage") or release_page(cfg)


def release_page(cfg):
    """A web page with the emulator's releases / release notes, or "" if none is known."""
    src = cfg.get("source")
    if src == "github" and (cfg.get("repo") or cfg.get("repos")):
        return f"https://github.com/{cfg.get('repo') or cfg['repos'][0]}/releases"
    if src in ("forgejo", "gitlab") and cfg.get("host"):
        return f"{cfg['host'].rstrip('/')}/{cfg['repo']}/{'-/' if src == 'gitlab' else ''}releases"
    if src == "sourceforge" and cfg.get("project"):
        return f"https://sourceforge.net/projects/{cfg['project']}/files/"
    if src == "nightly_link" and cfg.get("repo"):
        return f"https://github.com/{cfg['repo']}/actions"
    known = {"dolphin": "https://dolphin-emu.org/download/",
             "pj64": "https://www.pj64-emu.com/public-releases",
             "mednafen": "https://mednafen.github.io/releases/",
             "redream": "https://redream.io/download",
             "yabause": "https://yabause.org/download/",
             "retroarch": "https://www.retroarch.com/?page=platforms"}
    if src in known:
        return known[src]
    if cfg.get("page"):
        return cfg["page"]
    return cfg.get("homepage", "")


from . import classify as _classify, common as _common, files as _files, model as _model, net as _net  # noqa: E402,F401  (used inside functions; imported last)
