# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
"""download_part (resume + verify) and the progress bars."""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
import urllib.error
import urllib.parse
import urllib.request


# --------------------------------------------------------------------------
# Download progress bars
# --------------------------------------------------------------------------
PROGRESS = {"enabled": None}       # None = decide automatically (terminal + ANSI support)


def _enable_ansi():
    """Turn on ANSI escape codes (cursor movement) in the Windows console."""
    if os.name != "nt":
        return os.environ.get("TERM") != "dumb"
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-11)                     # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        return bool(k32.GetConsoleMode(handle, ctypes.byref(mode))
                    and k32.SetConsoleMode(handle, mode.value | 0x0004))  # VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        return False


def progress_wanted():
    """Whether to draw live progress bars: on in a terminal that supports them, off when
    the output goes to a file or a scheduled task, or with --no-progress.
    """
    if PROGRESS["enabled"] is None:
        PROGRESS["enabled"] = sys.stdout.isatty() and _enable_ansi()
    return PROGRESS["enabled"]


# Bar colors (ANSI): the filled part of each file's bar is blue, the Overall bar's green,
# the unfilled part dim. Set the NO_COLOR environment variable to turn colors off.
BAR_COLORS = {"file": "\033[34m", "overall": "\033[32m"}     # blue, green
DIM, RESET = "\033[2m", "\033[0m"


class _StdoutAbove:
    """Stands in for sys.stdout while bars are shown: complete lines are printed above
    the bars, which are then redrawn underneath."""
    def __init__(self, progress):
        """Wrap the real stdout; `progress` is the Progress that owns the bars."""
        self.progress, self.buf = progress, ""

    def write(self, text):
        """Print text above the progress bars instead of through them."""
        with self.progress.lock:
            self.buf += text
            if "\n" in self.buf:
                lines, self.buf = self.buf.rsplit("\n", 1)
                self.progress.print_above(lines.replace("\r", "") + "\n")
        return len(text)

    def flush(self):
        """Nothing to do: write() hands each line on straight away."""
        pass

    def isatty(self):
        """Report the real stdout's terminal status."""
        return True

    def __getattr__(self, attr):                   # encoding, fileno, ...
        """Pass anything else through to the real stdout."""
        return getattr(self.progress.real, attr)


class Progress:
    """Live progress bars for one emulator's downloads.

        PCSX2-v2.5.0-windows-x64-Qt.7z  [████████████░░░░░░░░]  61%  37.9/62.1 MB  8.4 MB/s  0:03
        Overall (2 of 3 files)          [██████████░░░░░░░░░░]  52%  72.3/139 MB

    Without a terminal (output redirected, scheduled task) or with --no-progress it
    prints one line when each file starts and one when it finishes instead."""

    def __init__(self, planned_sizes):
        """planned_sizes: the sizes of the files this emulator will download (0 = unknown),
        used for the overall bar.
        """
        self.enabled = progress_wanted()
        self.lock = threading.RLock()
        self.real = sys.stdout
        self.files = {}               # key -> {"name", "done", "total", "start", "status"}
        self.drawn = 0
        self.last_draw = 0.0
        self.planned = len(planned_sizes)
        self.planned_bytes = sum(planned_sizes) if all(planned_sizes) else 0
        self.finished_bytes = 0
        self.finished = 0
        self.color = self.enabled and not os.environ.get("NO_COLOR")   # https://no-color.org
        enc = getattr(self.real, "encoding", None) or "ascii"
        try:
            "█░".encode(enc)
            self.full, self.empty = "█", "░"
        except (UnicodeEncodeError, LookupError):
            self.full, self.empty = "#", "-"

    def __enter__(self):
        """Start showing bars; print() output now goes above them."""
        if self.enabled:
            sys.stdout = _StdoutAbove(self)
        return self

    def __exit__(self, *exc):
        """Remove the bars and put stdout back."""
        if self.enabled:
            with self.lock:
                stray = sys.stdout.buf
                self._clear()
                sys.stdout = self.real
                if stray:
                    self.real.write(stray + "\n")
                self.real.flush()
        return False

    # -- called by download_part (any thread) --
    def start(self, key, name, total, already=0):
        """A file starts (or restarts) downloading. `already` = bytes kept from an
        earlier, interrupted attempt that this download resumes from."""
        with self.lock:
            self.files[key] = {"name": name, "done": already, "base": already, "total": total,
                               "start": time.monotonic(), "status": ""}
            if not self.enabled:
                print(f"    downloading {name}" + (f" ({_files.human(total)})" if total else "")
                      + (f" - resuming at {_files.human(already)}" if already else ""), flush=True)
            self._draw(force=True)

    def update(self, key, nbytes):
        """`nbytes` more bytes of this file have arrived."""
        with self.lock:
            self.files[key]["done"] += nbytes
            self._draw()

    def status(self, key, text):
        """Short note shown instead of speed/ETA, e.g. while the archive is being tested."""
        with self.lock:
            self.files[key]["status"] = text
            self._draw(force=True)

    def finish(self, key, ok=True):
        """A file is done (ok=False: it failed). Prints a 'done' line with its speed."""
        with self.lock:
            f = self.files.pop(key, None)
            if f is None:
                return
            self.finished += 1
            self.finished_bytes += f["done"]
            if ok:
                secs = max(time.monotonic() - f["start"], 0.001)
                print(f"    done  {f['name']}  {_files.human(f['done'])} in {_clock(secs)}"
                      f" ({_files.human((f['done'] - f.get('base', 0)) / secs)}/s)", flush=True)
            self._draw(force=True)

    # -- drawing --
    def print_above(self, text):
        """Print a line above the bars (used for messages during downloads)."""
        with self.lock:
            self._clear()
            self.real.write(text)
            self._draw(force=True)

    def _clear(self):
        """Erase the bars drawn last time."""
        if self.drawn:
            self.real.write("\x1b[1A\x1b[2K" * self.drawn)
            self.drawn = 0

    def _draw(self, force=False):
        """Redraw the bars (at most a few times a second unless forced)."""
        if not self.enabled:
            return
        now = time.monotonic()
        if not force and now - self.last_draw < 0.1:
            return
        self.last_draw = now
        width = max(40, shutil.get_terminal_size((100, 20)).columns - 1)
        lines = [self._line(f, width, now) for f in self.files.values()]
        if self.planned > 1:
            lines.append(self._overall_line(width))
        self._clear()
        for line in lines:
            self.real.write(line + "\n")
        self.drawn = len(lines)
        self.real.flush()

    def _bar(self, fraction, size):
        """A bar `size` characters wide, `fraction` full."""
        filled = int(size * min(max(fraction, 0.0), 1.0))
        return "[" + self.full * filled + self.empty * (size - filled) + "]"

    # Fixed column widths, so every line's bar starts and ends in the same place and
    # nothing jumps as the numbers change:
    #   <name ...>  [bar]  pct  done/total  speed  time left
    PCT_W, PAIR_W, SPEED_W, LEFT_W = 4, 16, 11, 7       # " 42%", "1023.9/1023.9 MB"...
    TAIL_W = SPEED_W + 2 + LEFT_W                       # speed + time left, or a status note
    NAME_MAX = 48                                       # widest the file name column gets

    def _line(self, f, width, now):
        """One file's line: name, bar, % done, size done / total, speed and time left."""
        secs = max(now - f["start"], 0.001)
        speed = (f["done"] - f.get("base", 0)) / secs  # resumed bytes don't count as speed
        if f["status"]:
            tail = f["status"]
        else:
            tail = f"{_files.human(speed) + '/s':>{self.SPEED_W}}"
            if f["total"] and speed > 0:
                tail += f"  {_clock((f['total'] - f['done']) / speed):>{self.LEFT_W}}"
        if f["total"]:
            pct = f"{f['done'] * 100 // f['total']}%"
            nums, fraction = (pct, _pair(f["done"], f["total"])), f["done"] / f["total"]
        else:                                        # size unknown: bouncing block
            nums, fraction = ("", _files.human(f["done"])), None
        return self._fit(f["name"], fraction, nums, tail, width, "file")

    def _overall_line(self, width):
        """The overall line: files done and bytes done of everything planned."""
        done = self.finished_bytes + sum(f["done"] for f in self.files.values())
        label = f"Overall ({self.finished} of {self.planned} files done)"
        if self.planned_bytes:
            return self._fit(label, done / self.planned_bytes,
                             (f"{done * 100 // self.planned_bytes}%", _pair(done, self.planned_bytes)),
                             "", width, "overall")
        return self._fit(label, self.finished / self.planned, ("", _files.human(done)), "", width, "overall")

    def _fit(self, label, fraction, nums, tail, width, kind="file"):
        """Lay out one line in fixed columns: label (padded or shortened), bar, then
        percentage, sizes and tail, each in a column of fixed width - so the bars of all
        lines line up. On a narrow terminal the tail (speed / time left) is dropped."""
        bar_w = 20 if width >= 120 else 12
        if fraction is None:
            pos = int(time.monotonic() * 8) % (bar_w - 3)
            bar = "[" + self.empty * pos + self.full * 3 + self.empty * (bar_w - 3 - pos) + "]"
        else:
            bar = self._bar(fraction, bar_w)
        pct, pair = nums
        right = f"{pct:>{self.PCT_W}}  {pair:>{self.PAIR_W}}"
        tail_w = self.TAIL_W
        room = width - 4 - len(bar) - 2 - len(right) - 2 - tail_w - 2
        if room < 16:                                # narrow terminal: no speed / time left
            tail_w, tail = 0, ""
            room = width - 4 - len(bar) - 2 - len(right) - 2
        room = max(min(room, self.NAME_MAX), 8)       # names column: never wider than NAME_MAX
        label = label if len(label) <= room else label[:room - 3] + "..."
        line = f"    {label:<{room}}  {bar}  {right}"
        if tail_w:
            line += f"  {tail[:tail_w]:<{tail_w}}"
        line = line.rstrip()[:width]
        # Colors go in last, after the layout and the cut to the terminal width (color
        # codes take no space on screen but would count as characters above).
        if self.color and bar in line:
            line = line.replace(bar, self._colored(bar, BAR_COLORS[kind]), 1)
        return line

    def _colored(self, bar, color):
        """The bar with its filled blocks in `color` and the unfilled part dim."""
        out, current = [], None
        for ch in bar:
            want = color if ch == self.full else DIM if ch == self.empty else None
            if want != current:
                out.append(RESET if want is None else (RESET if current else "") + want)
                current = want
            out.append(ch)
        return "".join(out) + (RESET if current else "")


def _clock(secs):
    """Seconds as m:ss or h:mm:ss."""
    secs = int(secs)
    return f"{secs // 3600}:{secs // 60 % 60:02}:{secs % 60:02}" if secs >= 3600 else f"{secs // 60}:{secs % 60:02}"


def _pair(done, total):
    """'37.9/62.1 MB' - both numbers in the unit of the total."""
    t = _files.human(total)
    unit = t.split()[-1]
    scale = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}[unit]
    return f"{done / scale:.1f}/{t}"


class DownloadInterrupted(RuntimeError):
    """The connection dropped partway through. The .part file is kept, so the next run
    carries on from where this one stopped."""


DOWNLOAD_ATTEMPTS = 3        # connection drops survived (by resuming) within one run


def _part_paths(dest_dir, asset):
    """'<name>.part' (the partial download) and '<name>.part.json' (which file it is)."""
    part = dest_dir / (_files.safe_name(asset.name) + ".part")
    return part, part.with_name(part.name + ".json")


def _hash_file(path, algos=("sha256",)):
    """Hash objects for `algos`, already fed with the whole file at `path`."""
    hashers = {a: hashlib.new(a) for a in algos}
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            for h in hashers.values():
                h.update(chunk)
    return hashers


def sha256_of(path):
    """SHA-256 of a file, as lowercase hex."""
    return _hash_file(path)["sha256"].hexdigest()


def _validator(headers):
    """What proves a server's file is unchanged when resuming (If-Range): its ETag - only a
    strong one; HTTP doesn't allow W/ ETags there - else its Last-Modified date. "" if neither."""
    etag = (headers.get("ETag") or "").strip()
    if etag and not etag.startswith("W/"):
        return etag
    return (headers.get("Last-Modified") or "").strip()


def download_part(asset, dest_dir, progress):
    """Download one asset to '<name>.part', verify it, and return (part path, SHA-256).
    The caller moves the file into place.

    Resuming: if the connection drops, the download carries on from where it stopped
    (up to DOWNLOAD_ATTEMPTS times in this run). If it still can't finish, the .part file
    is kept together with '<name>.part.json', which records exactly which upload it is
    (URL + the host's file signature, and the server's ETag / Last-Modified). The next run
    resumes it - but only if the host still offers that very same upload: same signature,
    and the server confirms the file hasn't changed (the ETag sent back as If-Range; a
    changed file comes back whole). With neither a signature nor an ETag / Last-Modified
    there's no way to tell, so it starts again from zero.

    Checks once the file is complete, in order: not a web page, size = the size the server
    sent (Content-Length; the host's announced size when it sent none),
    the host's checksum when it gives one (GitHub SHA-256, SourceForge MD5), and archive
    integrity (.zip / .7z / .tar.*). A failed check deletes the .part file and raises."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    part, meta = _part_paths(dest_dir, asset)
    ident = {"url": asset.url, "sig": asset.sig, "size": asset.size}
    algo, _, expected = asset.digest.partition(":")
    algos = ["sha256"] + ([algo] if expected and algo != "sha256" and algo in hashlib.algorithms_available else [])

    # Step 1: decide whether a .part left by an earlier run can be resumed. Only when it
    # is for this exact upload (same URL, size and signature) and something can prove the
    # file is unchanged: the host's signature, or the server's own ETag / Last-Modified
    # (sent back as If-Range, so a changed file comes back whole instead of being joined
    # on). With neither, it starts again.
    validator = ""
    if part.exists():
        try:
            saved = json.loads(meta.read_text())
            validator = saved.get("validator") or ""
            same = {k: saved.get(k) for k in ident} == ident and bool(asset.sig or validator)
        except (OSError, ValueError, AttributeError):
            same = False
        if not same:
            part.unlink()
    if not part.exists():
        meta.unlink(missing_ok=True)
        validator = ""

    key, started, total = str(part), False, asset.size
    try:
        # Step 2: download, resuming after each dropped connection.
        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            have = part.stat().st_size if part.exists() else 0
            if have and total and have >= total:
                break                                   # finished already; just verify it
            try:
                headers = {"Range": f"bytes={have}-"} if have else {}
                if have and validator:
                    headers["If-Range"] = validator     # changed since? then the whole file
                with _net.http_open(asset.url, timeout=120, extra_headers=headers or None) as r:
                    resumed = have > 0 and r.status == 206
                    if have and not resumed:
                        have = 0                        # the server ignored the range: start over
                    if resumed:
                        # "Content-Range: bytes <first>-<last>/<total>" says which part was sent.
                        # It must start exactly where the saved part ends; anything else (or no
                        # such line) would join two pieces that don't fit - start over instead.
                        m = re.match(r"\s*bytes\s+(\d+)-\d+/(\d+|\*)\s*$",
                                     r.headers.get("Content-Range", ""), re.I)
                        if not m or int(m.group(1)) != have:
                            progress.print_above(f"    ({asset.name}: the server didn't resume "
                                                 f"at the right place - starting again)")
                            part.unlink(missing_ok=True)
                            continue
                        total = int(m.group(2)) if m.group(2) != "*" else total
                    else:
                        total = int(r.headers.get("Content-Length") or asset.size or 0)
                    if not resumed:
                        validator = _validator(r.headers)
                    ctype = r.headers.get("Content-Type", "").lower()
                    progress.start(key, asset.name, total, already=have)
                    started = True
                    meta.write_text(json.dumps(dict(ident, validator=validator)))
                    with open(part, "ab" if resumed else "wb") as f:
                        first = True
                        while chunk := r.read(1024 * 256):
                            if first:
                                first = False
                                if not resumed and looks_like_web_page(asset.name, ctype, chunk):
                                    raise RuntimeError("the server sent a web page instead of the file "
                                                       "(moved, rate-limited, or needs a login?)")
                            f.write(chunk)
                            progress.update(key, len(chunk))
                done = part.stat().st_size
                if total and done < total:
                    raise ConnectionError("the connection closed early")
                break
            except urllib.error.HTTPError as e:
                if e.code == 416 and have:              # "range not satisfiable": start over
                    part.unlink(missing_ok=True)
                    continue
                if have and _net.temporary_error(e):    # a busy server: keep what we have
                    raise DownloadInterrupted(f"interrupted at {_files.human(have)} ({e}); "
                                              f"run again to resume from there") from None
                raise
            except (OSError, http.client.HTTPException) as e:     # dropped / timed out
                have = part.stat().st_size if part.exists() else 0
                where = f"{_files.human(have)}" + (f" of {_files.human(total)}" if total else "")
                if attempt == DOWNLOAD_ATTEMPTS:
                    raise DownloadInterrupted(f"interrupted at {where} ({e}); "
                                              f"run again to resume from there") from None
                progress.print_above(f"    ({asset.name}: connection lost at {where} - "
                                     f"resuming, attempt {attempt + 1} of {DOWNLOAD_ATTEMPTS})")
                time.sleep(3)

        # Step 3: verify the complete file.
        if not part.exists():      # the last try had to throw the part away (bad resume, 416)
            raise RuntimeError("the server couldn't resume the download - run again to start it afresh")
        done = part.stat().st_size
        if total and done != total:
            raise RuntimeError(f"incomplete download ({_files.human(done)} of {_files.human(total)})")
        if started:
            progress.status(key, "verifying...")
        hashers = _hash_file(part, algos)
        if expected and hashers[algo if algo in hashers else "sha256"].hexdigest() != expected.lower():
            raise RuntimeError(f"{algo.upper()} checksum mismatch - the file is corrupt or was changed")
        test_archive(part, asset.name)
    except DownloadInterrupted:
        if started:
            progress.finish(key, ok=False)
        raise                                          # keep .part + .part.json for next run
    except BaseException:
        if started:
            progress.finish(key, ok=False)
        part.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        raise
    if not started:                                    # finished in an earlier run
        progress.start(key, asset.name, total, already=part.stat().st_size)
    progress.finish(key)
    meta.unlink(missing_ok=True)
    return part, hashers["sha256"].hexdigest()


WEB_PAGE_EXTS = (".html", ".htm", ".flatpakref", ".xml", ".json", ".txt")


def looks_like_web_page(name, content_type, first_chunk):
    """True if a download meant to be a program/archive is really an HTML page
    (an error, login or 'download will start shortly' page)."""
    if name.lower().endswith(WEB_PAGE_EXTS):
        return False
    head = first_chunk[:512].lstrip().lower()
    return "text/html" in content_type or head.startswith((b"<!doctype html", b"<html", b"<head"))


def saved_web_page(path):
    """True if a file already on disk is really an HTML page (see looks_like_web_page)."""
    try:
        with open(path, "rb") as f:
            return looks_like_web_page(path.name, "", f.read(512))
    except OSError:
        return False


def test_archive(path, name):
    """Read an archive all the way through to catch truncated or corrupt downloads.
    Formats Python can't read here (.7z without 7-Zip/py7zr, .tar.zst before Python
    3.14) are skipped with a note rather than failed."""
    n = name.lower()
    try:
        if n.endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                bad = z.testzip()
            if bad:
                raise RuntimeError(f"damaged file inside the archive: {bad}")
        elif n.endswith(".7z"):
            _test_7z(path, name)
        elif _unpack.archive_stem(name):          # .tar and compressed tarballs
            if n.endswith(".tar.zst") and sys.version_info < (3, 14):
                print(f"    (can't test {name}: .tar.zst needs Python 3.14+)")
                return
            with tarfile.open(path) as tf:
                for m in tf:
                    if m.isfile():
                        with tf.extractfile(m) as fh:
                            while fh.read(1024 * 1024):
                                pass
    except RuntimeError as e:
        raise RuntimeError(f"archive test failed: {e}")
    except Exception as e:          # BadZipFile, tarfile.ReadError, EOFError, zlib/lzma errors...
        raise RuntimeError(f"archive test failed: {type(e).__name__}: {e}")


def _unsupported_method(err):
    """True if a .7z error only means the tool can't read this compression method (e.g. the
    ARM64 filter that 7-Zip 23+ uses for ARM builds) - not that the file is damaged."""
    text = f"{type(err).__name__} {err}" if isinstance(err, BaseException) else str(err)
    return bool(re.search(r"Unsupported\s*(Compression)?\s*Method|unsupported compression", text, re.I))


def _test_7z(path, name):
    """Test a .7z file: with 7-Zip if installed (fast, knows every method in 7-Zip 23+),
    else with py7zr. A compression method neither can read is noted, not failed - the
    download itself was complete and matched the size (and checksum) the host gave."""
    exe = _unpack._find_7z()
    if exe:
        # 7-Zip picks the format from the content, so the .part name is fine
        r = subprocess.run([exe, "t", "-t7z", str(path)], capture_output=True, text=True,
                           env=_unpack.child_env())
        if r.returncode == 0:
            return
        out = (r.stderr.strip() or r.stdout.strip())
        if not _unsupported_method(out):
            raise RuntimeError(out[-300:])
    try:
        import py7zr
    except ImportError:
        print(f"    (can't test {name}: " + ("it needs 7-Zip 23 or newer)" if exe else "7-Zip / py7zr not installed)"))
        return
    try:
        with py7zr.SevenZipFile(path) as z:
            if z.testzip() is not None:
                raise RuntimeError("damaged file inside the archive")
    except RuntimeError:
        raise
    except Exception as e:
        if _unsupported_method(e):
            print(f"    (can't test {name}: it uses a compression method this tool can't read - "
                  f"install 7-Zip 23 or newer (7zz) to check and unpack such files)")
            return
        raise


from . import files as _files, net as _net, unpack as _unpack  # noqa: E402,F401  (used inside functions; imported last)
