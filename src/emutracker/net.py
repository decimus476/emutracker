# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""HTTP: http_open, get_json, get_text."""
import contextlib
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------
PLAIN_UA = "emutracker/1.0"
# Sites that answer browsers (anything with "Mozilla" in the user agent) with a web page
# instead of the file or data: SourceForge ("your download will start shortly") and
# git.ryujinx.app (an Anubis "making sure you're not a bot" check).
PLAIN_UA_HOSTS = ("sourceforge.net", "git.ryujinx.app")


class _GitHubRedirect(urllib.request.HTTPRedirectHandler):
    """Follows redirects like urllib's own, but keeps the GitHub token when GitHub's API sends a
    request on to another address of its own (a renamed or moved repository: 301 to
    api.github.com/repositories/<id>/...). Anywhere else, the token stays behind."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        token = req.unredirected_hdrs.get("Authorization")
        if new is not None and token and _is_github_api(new.full_url):
            new.add_unredirected_header("Authorization", token)
        return new


_GITHUB_OPENER = urllib.request.build_opener(_GitHubRedirect)


def _is_github_api(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").lower() == "api.github.com"


_QUIET = threading.local()


@contextlib.contextmanager
def quiet():
    """Leave out this thread's "GET ..." lines (background checks). Only this thread's: swapping
    sys.stdout instead would hide the other threads' lines too, for good if two overlap."""
    before, _QUIET.on = getattr(_QUIET, "on", False), True
    try:
        yield
    finally:
        _QUIET.on = before


def _say(text):
    if not getattr(_QUIET, "on", False):
        print(text, flush=True)


def temporary_error(e):
    """True for an error that may well be gone at the next try: no connection, a timeout, a
    busy server (429, 5xx). Not for an answer that will stay the same (404, 403, or 501:
    the server doesn't know this kind of request)."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code in (408, 425, 429) or (e.code >= 500 and e.code != 501)
    return isinstance(e, (OSError, http.client.HTTPException))


def http_open(url, retries=2, timeout=20, plain_ua=False, extra_headers=None):
    """Open a URL with the right headers for the site, retrying once on network errors.
    Errors that a retry can't fix (401/403/404/416) are raised straight away."""
    headers = {"User-Agent": _common.UA}
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if plain_ua or any(host == h or host.endswith("." + h) for h in PLAIN_UA_HOSTS):
        headers["User-Agent"] = PLAIN_UA
    token = _common.GITHUB["token"]
    if host == "pj64-emu.com" or host.endswith(".pj64-emu.com"):
        headers["Referer"] = "https://www.pj64-emu.com/public-releases"
    github_api = _is_github_api(url)
    if github_api:
        headers["Accept"] = "application/vnd.github+json"
    headers.update(extra_headers or {})
    last = None
    for attempt in range(retries):
        _say(f"    GET {url}" + (f" (retry {attempt})" if attempt else ""))
        try:
            req = urllib.request.Request(url, headers=headers)
            if github_api and token:
                # The token goes to GitHub's API only: judged by the real host name (a link like
                # https://api.github.com.example.org/ doesn't get it). It's an "unredirected"
                # header, which urllib doesn't pass on; _GitHubRedirect passes it on within
                # GitHub's API only.
                req.add_unredirected_header("Authorization", f"Bearer {token}")
                return _GITHUB_OPENER.open(req, timeout=timeout)
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            last = e
            _say(f"    -> HTTP {e.code} {e.reason}")
            if e.code in (401, 403, 404, 416):     # retrying won't help
                break
        except Exception as e:
            last = e
            _say(f"    -> {type(e).__name__}: {e}")
        time.sleep(2)
    raise last


def get_json(url):
    """Download and parse JSON (release APIs). If a site sends a web page instead - usually a
    bot check - try once more without a browser user agent, then give a clear error.
    """
    with http_open(url) as r:
        body = r.read()
    try:
        return json.loads(body)
    except ValueError:
        pass
    # A web page instead of JSON: usually a bot check. Try once more as a plain script.
    _say("    (got a web page instead of data - retrying without a browser user agent)")
    with http_open(url, plain_ua=True) as r:
        body = r.read()
    try:
        return json.loads(body)
    except ValueError:
        title = re.search(rb"<title>(.*?)</title>", body, re.I | re.S)
        hint = f' ("{title.group(1).decode("utf-8", "replace").strip()}")' if title else ""
        raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc} sent a web page{hint} instead of "
                           f"release data - the site may be blocking scripts or be down") from None


def get_text(url):
    """Download a page as text (for sources with no API: listings, download pages, feeds)."""
    with http_open(url) as r:
        return r.read().decode("utf-8", "replace")


from . import common as _common  # noqa: E402,F401  (used inside functions; imported last)
