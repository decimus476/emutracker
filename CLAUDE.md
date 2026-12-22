# CLAUDE.md: notes for working on Emu Tracker

Emu Tracker downloads the newest releases of emulators, launchers and tools from their official release
pages and archives old versions. It collects the download files; it doesn't install or update the programs. It has a PySide6 desktop app (`emutracker_gui.py`) and a command-line
tool (`emutracker.py`) that share one download folder; the code is in `src/emutracker/`. See `README.md` for the user-facing description.

**Scope: an archival tool only.** It collects and keeps release files. Features that work on
what people use the emulators with (BIOS / firmware checks, ROM management, emulator setup) are
out of scope; a BIOS checker was removed after 1.4.0 for that reason.

**Plan:** `docs/roadmap.md` holds the agreed direction, list rules, release rules and the work for
each version, done and planned. Read it before starting work, and tick items off there as they land.

## Layout

| Path | What it is |
|---|---|
| `emutracker.py`, `emutracker_gui.py` | Launch files: put `src/` on the path and start `emutracker.tracker.main` / `emutracker.gui.main`. |
| `src/emutracker/__init__.py` | `__version__`: the one place the version is set (`packaging/release.sh` changes it). |
| `src/emutracker/tracker.py` | **The index** of the backend + CLI (**standard library only**; py7zr / 7-Zip optional): every name of the modules below, reachable as `T.<name>` and always live: reading `T.x` reads the owning module's `x`, setting `T.x` (or `mock.patch.object(T, "x")`) sets it there. Its docstring lists the modules. |
| `src/emutracker/<module>.py` | The backend, one area each: `lists` (the emulator list), `folders`, `classify`, `model`, `net`, `appdata`, `thispc`, `tokens`, `logs`, `common` (`write_safely`, shared constants), `sources` (fetchers), `custom`, `files`, `download`, `unpack`, `manifest`, `process`, `verify`, `health`, `selection`, `reference`, `lock`, `delete` (an entry's files, deleting them by hand), `cli`. They refer to each other as `_module.name` (imported under underscored names, so a local variable can't hide a module); modules needed while loading are imported at the top, the rest at the end (no half-loaded modules in import cycles). A module that patches a whole stdlib module for a test must target the owner (e.g. `sys.modules["emutracker.unpack"].tarfile`). |
| `src/emutracker/gui.py` | **The index** of the app (same as `tracker.py`: `G.<name>` is live, and setting it sets it in the owning module). Its docstring lists the modules. |
| `src/emutracker/app/<module>.py` | The app, one part each: `base`, `dialogs`, `config` (`Config`, `set_data_dirs`, `CONFIG_DIR`...), `entry`, `store` (`ReleaseStore`), `ondisk`, `bridge` (Qt signals from threads), `worker` (`Worker`: fetches, downloads, icons), `theme` (colours, stylesheet, icons, widget helpers), `card` (`Card`), `listpage`, `settings` (`SettingsPage`), `panel` (`BottomPanel`), `notes`, `followpage` (`FollowPage`: the Follow tab), `filesdialog` (`FilesDialog`: the card's Files), `customdialog`, `window` (`MainWindow`, `main`). Each imports `tracker as T`. |
| `CHANGELOG.md` | What's new in each version (new work under "Unreleased"). `packaging/changelog.py` makes the release's notes from it; the app shows them. |
| `definitions/emulators.json` | **The emulator list: the one place entries are written** (loaded by `T.load_builtin_definitions`; system codes in its `"systems"` table; `"why"` = maintainer notes). Edit by hand, then `python3 scripts/format_list.py`. The app downloads it daily from the GitHub repo (`APP_REPO`) and validates it entry by entry (`T.validate_definition`: known keys and sources, https links, and names that work as folder names, as custom entries' do). |
| `assets/` | App icon (made by `packaging/make_icons.py` from `logo-source.jpeg`), hicolor sizes, Russo One font (OFL), `trivia.txt` (banner facts). |
| `packaging/` | `linux/install.sh` (shared layout), `nix/package.nix`, `deb/build.sh`, `arch/PKGBUILD` + `build.sh`, `rpm/` (spec + `build.sh`, Fedora container), `appimage/` (PyInstaller in an Ubuntu 22.04 container), `docker/` (the command-line image, its `compose.yaml` and Unraid template), `pyinstaller/` (spec + pinned requirements), `windows/build.ps1`, `macos/build.sh`. See `packaging/README.md`. |
| `.github/workflows/build.yml` | Builds every package on push to `main`; a `v*` tag also publishes a GitHub Release. |
| `.github/workflows/list-health.yml` | The weekly List health check (Mondays; runs `scripts/list_health.py`). |
| `scripts/` | `format_list.py` (lays out the list), `list_health.py` (checks every entry), `lock_check.py` (does the collection lock work over a network share). |

## Running and testing

- From source: `pip install PySide6 certifi py7zr` then `python emutracker_gui.py` / `python emutracker.py --help`.
  On Nix: `nix develop -c python3 emutracker_gui.py`; `nix build` builds the package.
- **Running a development build on the maintainer's machine:** give it throwaway folders
  (`XDG_CONFIG_HOME=/tmp/x/cfg XDG_CACHE_HOME=/tmp/x/cache python3 emutracker_gui.py`). From 1.7.0
  the app moves `~/.config/emu-tracker` to `~/.config/emutracker` on its first start
  (`upgrade_app_dirs`, called by the app's and the CLI's `main()`, not for `--help` or the app's `--version`), so a development build would take the settings away from an installed
  1.6.x. The tests get throwaway folders automatically (`tests/_isolate.py`, imported first by
  every test module; keep that in new test files).
- Unit tests (standard library `unittest`, no extra packages): `python3 -m unittest discover -s tests`.
  They run offline, in temporary folders. The GUI tests take a minute or two, everything else a few
  seconds; while working, run one file with `-p`, e.g.
  `python3 -m unittest discover -s tests -p test_files.py`. Run them all before reporting a change,
  and add a test with a fix where one fits:
  - `test_classify.py`: OS / CPU / Linux type / extras from file names, `choose_files` (what a run
    downloads), `best_for_this_pc`, definition checks. A project whose new file names are sorted
    wrongly: add its real names here first. `--explain --only <key>` shows the live decision.
  - `test_files.py`: `write_safely`, manifests, `source_status.json` under parallel writes, the
    folder layout, `COLLECTION_LOCK` (uses a second Python process), deleting files by hand
    (`stored_files` / `delete_file` / `delete_all`, `--delete-files`).
  - `test_archives.py`: unpacking never writes outside its folder (zip, tar on both code paths,
    the 7-Zip program - skipped if 7-Zip isn't installed; `tests/data/dotdot.7z`).
  - `test_data_location.py`: where the app keeps its data (`app_dirs`, `token_file`, the pointer,
    the missing-folder fallback) and the Create token link.
  - `test_download.py`: `download_part` against a local web server: resume, bad `Content-Range`,
    dropped connections, checksums.
  - `test_releases.py`: the app's own releases (`T.app_releases`) and `packaging/changelog.py`.
  - `test_cli.py`: the command line run as a separate program (`--help`, the list, `--list`).
  - `test_list_health.py`: the weekly List health check (`scripts/list_health.py`).
  Also run them on Python 3.10 (see the syntax check below):
  `podman run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/src:ro,Z" -w /src docker.io/library/python:3.10-slim python -m unittest discover -s tests`
- GUI tests: `tests/test_gui.py` (offscreen Qt, no network; skipped without PySide6; on NixOS run the
  tests with `nix develop -c python3 -m unittest discover -s tests`). Add to it for GUI changes. How it works:
  - Run the GUI with `QT_QPA_PLATFORM=offscreen` and **temporary** `XDG_CONFIG_HOME` / `XDG_CACHE_HOME`
    so the real settings and cache are untouched; drive it from Python (click buttons, call methods),
    and check results; `window.grab().save(...)` gives a screenshot to look at.
  - Replace `T.download_part` (and `T.test_archive`) with a fake that writes tiny files, to test
    download/queue/archive logic without downloading gigabytes.
  - Pump events with a loop of `app.processEvents()` + short sleeps.
    `deleteLater()` doesn't run under `processEvents()`, so widgets being removed are also hidden
    and unparented (see `clear_layout`, `BottomPanel.remove_row`).
  - Packages are tested by installing them in clean containers (`podman`/`docker`:
    `debian:trixie`, `archlinux:latest`, `fedora:latest` and `opensuse/tumbleweed` for the `.rpm`,
    `debian:12` for the AppImage).
- Syntax check (every Python file, writes nothing):
  `python3 -c "import ast, pathlib; [ast.parse(p.read_text('utf-8'), str(p)) for d in ('src', 'scripts', 'packaging', 'tests') for p in pathlib.Path(d).rglob('*.py')]"`.
  The AppImage is built with **Python 3.10** (Ubuntu 22.04), so newer syntax breaks only that build,
  e.g. reusing the f-string's own quotes inside `{}` (`f"{C["x"]}"`, 3.12+). Check with the same
  command on 3.10:
  `podman run --rm -v "$PWD:/src:ro,Z" -w /src docker.io/library/python:3.10-slim python -c "import ast, pathlib; [ast.parse(p.read_text('utf-8'), str(p)) for d in ('src', 'scripts', 'packaging', 'tests') for p in pathlib.Path(d).rglob('*.py')]"`
- CI lint: `actionlint .github/workflows/build.yml`.

## Conventions

- **The list rules** (also in the README): add entries with official downloads, a release in the
  last 2 years and in scope; QUIET after 2 years without a release; retire (`"retired"`) when
  the source is gone, archived or taken down. Quiet and archived entries are reviewed quarterly.
  `scripts/list_health.py` checks every entry (weekly in CI, into the "List health" issue; run it
  locally with `GITHUB_TOKEN=... python3 scripts/list_health.py [--only key ...]`).
- The backend (`src/emutracker/*.py` except `gui.py`) stays standard-library only; anything Qt lives
  in `src/emutracker/app/`.
- Save files in the download folders with `write_safely` (temporary file, then swapped in), never
  a plain `write_text`: a crash mid-write must not leave a damaged manifest or list.
- Work that changes the download folders (downloads, trimming) runs inside
  `with T.COLLECTION_LOCK.hold(root):`, so the app and the command line never work on them at once.
  Read-only work (`--explain`, `--check`, `--list`) doesn't take it.
- Entries are edited in `definitions/emulators.json` (not in Python), then
  `python3 scripts/format_list.py` (a test checks the layout and the `app_version` stamp). A
  new system needs a code in its `"systems"` table.
- Emulator icons are **not** committed: they are downloaded at runtime (an entry's `icon` link
  first, else Flathub / a Forgejo repository's own picture / favicon). Owners' profile pictures
  (GitHub or Forgejo) are never used: no icon found = the letter tile. `"icon": ""` also means
  "no logo, use the letter tile". Cached icons record their source (`.src`, "auto2"); changing
  `_icon_urls` needs a new tag so old cached icons are fetched again. Users can override icons in
  `<config dir>/icons/<kind>_<key>.png`, from the app by right-clicking an entry
  (`set_own_icon`: any image Qt reads -> square PNG, at most `OWN_ICON_SIZE` 256).
- Trivia (`assets/trivia.txt`): only facts you're confident are accurate; one per line, ≤ ~130 chars.
- The version is `__version__` in `src/emutracker/__init__.py` (the CLI reads it through
  `T.app_version()`; packaging through `packaging/version.sh`). `packaging/release.sh` raises it.
  `APP_REPO` (`decimus476/emutracker`; the repository was `emu-tracker` before 1.7.1, and GitHub
  redirects the old address) lives in `thispc.py`; the `EMUTRACKER_REPO` environment variable
  overrides it (`app_repo()`), for testing a fork without changing the code.
- Names: the command, packages, app ID, desktop file, icon and settings folders are `emutracker`
  (`emu-tracker` before 1.7.0; packages declare that they replace it). The display name is
  "Emu Tracker".
- Source files carry `SPDX-License-Identifier: GPL-3.0-or-later`; licence is GPL-3.0-or-later.
- Text style in the app and docs: plain, friendly English, British spelling ("colour", "licence"),
  except "License" in the README (as GitHub spells it). No em dashes, or spaced en dashes used the
  same way, in docs, app text or commit messages: use a colon, a comma, brackets or a new sentence.

## Working with the maintainer

- **Ask before committing or pushing.** Make the change, test it, report, then ask.
- Commit messages: a short summary line, a blank line, then bullet points of what changed and why.
  Nothing after them: no `Co-Authored-By` or other AI attribution lines.
- Commits must use the maintainer's GitHub noreply address. In a fresh clone, set it for this repo
  before the first commit, and don't use any other email:
  `git config user.name decimus476 && git config user.email "181378099+decimus476@users.noreply.github.com"`
- Release notes: add a line under "## Unreleased" in `CHANGELOG.md` with each change users
  would notice (plain words, for users, not commit-speak).
- Releases: `packaging/release.sh X.Y.Z` (sets `__version__`, stamps the list, turns
  "Unreleased" in `CHANGELOG.md` into the version (stops if it's empty), runs the tests,
  commits "Version X.Y.Z" and tags vX.Y.Z), then the maintainer runs the push command it prints.
  Version numbers: patch = fixes; minor = features, list-format or folder changes; major = breaks
  existing setups (docs/roadmap.md). Don't use GitHub's "Create a new release" button: the
  workflow creates the release and would fail if it already exists.
- Explain things plainly; the maintainer isn't a Python/Qt specialist. Test before reporting, say
  what was and wasn't tested, and give exact commands to run.

## Design notes worth knowing

- **Downloads**: `T.process(cfg, base, oses, formats, nightly, force, dry_run, rel=..., only={names},
  progress_cls=...)`. The GUI always passes `only=` (exact files) and its own progress class, which
  also implements pause (raises `DownloadInterrupted`: partial file kept) and cancel (raises
  `JobCancelled`: partial file deleted). Hand-picked files only retire older files of the same
  slot and CPU type; so does a release with `partial` set (one of several repositories or tags
  couldn't be read). `T.temporary_error(e)` says which errors keep a partial download and fail a
  fixed link's check, instead of taking the file as changed.
- **Following** (1.9.0+): the Follow tab (`FollowPage`, like the web UI's Follow page, with a save
  bar) sets `cfg["followed"]` (entry ids; `None` until `start_following` fills it on the first
  start with everything not in the old `cfg["hidden"]`), the channels, `show_oses`, `formats`,
  `cpu`, `collection`, `keep_archived`, `old_versions` (`MainWindow.apply_follow`). The tabs list
  only followed entries (`Card.followed`); a card's **Unfollow** = `MainWindow.set_followed`.
  Update all / Download all / hoards / start-up checks cover followed entries; "every build" is
  `ondisk.wanted_names` (OSes, Linux formats, CPU types through `T.choose_files`, as the web UI's
  `plans.wanted_names`). Not mirrored into the command line's `selection.json`.
- **Channels**: a card follows `stable`, `nightly` or `both` (`cfg["channels"]`). Nightly files go
  in `nightly/` folders. When a project's "nightly" is just its newest stable release, it is not
  downloaded twice.
- **Collection** setting: `normal` / `hoard_lite` / `hoard` decides what Download all / Update all
  cover (both channels and, for `hoard`, extras). CLI equivalents: `--hoard-lite`, `--hoard`.
- **"Get for this PC"** (`best_for_this_pc`): on Linux, the distro's own package type first
  (`.deb` on Debian/Ubuntu, `.rpm` on Fedora/openSUSE, `arch` = `.pkg.tar.zst` on Arch and
  distros built on it, from `/etc/os-release`: `distro_package_type`; SteamOS and ChimeraOS,
  read-only systems, get none), then AppImage, Flatpak, archive; never another distro's packages.
- **Linux types** (`T.LINUX_FORMATS`; `arch` added in 1.10.0): a saved choice (gui.json
  `formats`, selection.json `linux_formats`, the web UI's settings) is read through
  `T.saved_formats(saved, known)`: a choice of every type there was when it was saved gets
  types added since. Each is saved with the types it knew (`formats_known`,
  `linux_formats_known`), so one left out on purpose stays out. Arch packages are never
  unpacked (`archive_stem`).
- **.7z checks**: 7-Zip (`7zz`, 23+) first, then py7zr. A compression method neither can read is
  noted, not failed (e.g. the ARM64 filter in Windows-on-ARM builds).
- **CLI and app share a folder**: without `--dir`, the CLI uses the download folder from the app's
  `gui.json` (`T.app_download_folder()`; `T.app_dirs()` is the one place that knows where the app's
  settings live), else the current folder. If that folder is missing (drive not connected), it stops.
- **Folder layout** (1.3.0+): the chosen folder holds `emulators/`, `launchers/`, `tools/`.
  In code `root` is always the emulators folder (`T.emulators_folder(chosen)`; the app's
  `cfg.root`, with `cfg.chosen` the setting); `T.folder_of(root, kind)` finds the other two beside it
  and `T.all_folders(root)` lists all three (trim / verify / usage walk them). A folder holding the
  script's own files (selection.json, emulators.txt...) is an emulators folder already
  (`is_emulators_folder`): that's how pre-1.3.0 setups keep working. `T.upgrade_layout` moves the old
  `_Launchers/` out once; if it can't, `folder_of` keeps using the old place. The app rewrites a
  setting that names an `emulators` folder to its parent. Each kind may have a folder of its own
  (`T.FOLDER_SETTINGS`: the app's `emulators_folder` / `launchers_folder` / `tools_folder`; CLI
  `--emulators-dir` / `--launchers-dir` / `--tools-dir`). `T.set_folders(chosen, own)` fills
  `T.FOLDERS` ("master" = main folder, the defaults are inside it) and returns root; the app's
  `cfg.root` must agree with it. Changing one in the app offers `Worker.move_folder`.
- **GitHub token**: only in `T.token_file()` = `github_token.txt` (0600), shared by app and CLI; on
  this computer unless the user moved it with the app data (after a warning: shares often ignore
  chmod). The app also keeps it in `gui.json`, except when `T.token_kept_apart()` (settings away,
  token here: `Config.save` leaves it out); at start-up a token in the file wins (`sync_token_file`).
  **Create token** opens `T.token_create_url()` (GitHub's new-token page, pre-filled by URL).
- **App data location** (Settings > App data): `T.default_app_dirs()` = this computer's folders;
  `T.app_dirs()` = what's used, after `data_location.json` (`T.DATA_POINTER`, always in this
  computer's settings folder) = `{"folder", "token": computer|data, "cache": computer|data}`.
  "With my collection" = `<main folder>/app-data`. Folders are read once: `gui.set_data_dirs()`
  sets `CONFIG_DIR`, `CACHE_DIR`... at import, so `MainWindow.change_data_location` copies gui.json,
  user icons, token and (if wanted) cache, saves the pointer and restarts (`restart_app`: AppImage /
  frozen / python + script). A folder that isn't there at start: `check_data_folder()` (retry /
  this computer for this run = `T.DATA_FALLBACK` / quit); the CLI stops. Two computers on one
  folder: last save wins. Tests: `tests/test_data_location.py`.
- **Networking**: `T.prefer_ipv4()` (app at import, CLI in `main()`) sorts IPv4 addresses first:
  Python otherwise stalls on networks with a broken IPv6 route.
- **Shared by app and CLI** (in `thispc.py`, `custom.py` and `lists.py`, reached as `T.<name>`): `best_for_this_pc` / `linux_distro` /
  `HOST_OS` (`--this-pc`), `add_custom_emulator` / `github_repo` (`--add-github`, `--add-link`),
  `identify_link` / `project_link` / `source_problem` (`--add-project`: custom entries from GitHub,
  GitLab, Forgejo / Gitea, SourceForge or a direct link; a download on a project site, e.g.
  `releases/download/...`, is a file; a link from another host is identified by asking its Forgejo
  and GitLab APIs once each (`CHECK_TIMEOUT`), then a HEAD request; 1.8.0+),
  the online list (`check_online`, daily, cached in the app's cache folder; `--offline` skips).
  `--only` keys are checked after custom emulators load (`--list-keys` lists them).
- **New versions of the app**: `MainWindow.check_remote` (once a day, `last_remote_check`) asks
  GitHub for the app's releases (`Worker.check_app_update`: `/releases`, then `T.app_releases`);
  the newer ones are kept in `cfg["app_update"]`, so the **New version** notice comes back at
  every start until you update. The notice sits at the far left of the bottom bar
  (`theme.StatusBar.add_notice`: that bar shows messages in a label of its own, so a message
  doesn't hide it). Its notes and Settings > About > **Release notes** are `AppNotesDialog`;
  the text is each GitHub release's body, which the workflow takes from `CHANGELOG.md`
  (`packaging/changelog.py notes X.Y.Z`, wrapped lines joined: GitHub keeps single line breaks).
- **Release notes**: GitHub / Forgejo / GitLab fetchers fill `Release.notes` (cut at
  `NOTES_LIMIT`), `.date` and `.url`; other sources leave them empty. `NotesDialog` shows them
  (`notes_markdown` keeps GitHub-style single line breaks and turns HTML into Markdown; Qt's
  Markdown reader drops most of a document containing raw HTML, e.g. gopher64's itch.io badge;
  `scroll_to_changelog` opens at a later "What's Changed" heading); without notes, **Notes** opens the page.
  A GitHub release's date is the newest of publish date and file uploads (rolling tags).
- **Deleting files** (1.9.0+): `T.stored_files(folder)` lists an entry's files (current per channel
  from `manifest.json`, older ones from the `_archive` folders `T.archive_folders` finds: not
  one inside an unpacked program, which may ship its own; trim and verify use it too); `T.delete_file(root, folder, path)` /
  `T.delete_all(root, folder)` delete only what that lists (no links out), inside
  `COLLECTION_LOCK`, and keep the manifest and checksum lists in step. Used by the app's Files
  window (`MainWindow.delete_files`: not while that entry downloads; "Delete and unfollow" stops
  following it, so a hoard doesn't fetch it again), `--delete-files` and emutracker-web.
- **Disk use / old versions**: `T.folder_usage` (current vs. `_archive`), measured in the
  background (`Worker.measure`) at start, per entry after changes, after **Trim now**.
  `prune_archive(arch, keep, dry_run)` returns what it removes; `trim_archives` applies it to
  every `_archive` folder (`--trim`, Settings **Trim now**).
  The limit counts the names before `__` as versions, so all files of one old build must share
  one: `process._name_old_builds` settles it before anything is archived (a time added when
  `_archive` has another build of that name) and notes it in the records (`archive_as`), so a
  paused run goes on with it.
- **Project status**: `QUIET nY+` badge when the newest release date is over `T.INACTIVE_DAYS`;
  `ARCHIVED` from `T.project_archived` (GitHub / Forgejo / GitLab API), checked at most weekly per
  entry and cached in `<cache>/projects.json`.
- **Checksum lists**: `save_manifest` also writes `<emulator folder>/checksums.sha256` (current
  files, `sha256sum -c` format, paths from that folder); **Verify** writes it for older
  collections. `_archive` folders have their own. Host checksums (GitHub digests, SourceForge)
  are checked during download; projects' own SHA256SUMS files aren't used (rare, and only where
  GitHub digests already exist).
- **Bundled builds** (PyInstaller): `_use_bundled_certs` points `SSL_CERT_FILE` at certifi; the AppImage
  leaves fontconfig/freetype to the system (a bundled older fontconfig can't read newer configs).
- **File dialogs**: on Linux, `choose_platform_theme()` (called in `main()` before `QApplication`)
  picks a Qt platform theme that gives the desktop's own dialogs. A `QT_QPA_PLATFORMTHEME` the user
  set is kept only if Qt 6 can load it (`_theme_keys()` reads the plugins' keys; e.g. `qt5ct` is a
  Qt 5 plugin and isn't loadable). Otherwise: `xdgdesktopportal` if the portal has a FileChooser
  (`_portal_has_file_chooser()`, QtDBus), else `kde` on KDE, else `gtk3` on GTK desktops. If none
  fits, `pick_directory` / `pick_json_file` use `kdialog` or `zenity`, then Qt's own dialog.
  The bundled builds have only the portal and gtk3 theme plugins (no `kde`).
- **Coloured buttons** look the same in every theme: `face(btn, "green" | "purple" | "blue" |
  "yellow" | "red")` uses `BUTTONS` (the SNES colours; `face_*` in `C`). Green = download,
  purple = update, blue = check / browse, red = Add / Delete. `danger` = red outline (Delete).
- **Themes**: every colour has a name in `C`; nothing else in the code should use a raw `#rrggbb`
  (white excepted). `THEMES` holds each theme's main colours; `build_theme()` derives the rest
  (borders, hovers, muted text...), `SNES` lists them all by hand to keep the original look exactly.
  `apply_theme()` runs in `main()` before the window is built. Picking a theme switches at once
  (`MainWindow.switch_theme`): new stylesheet + palette, then `recolor()` on cards, download rows and
  Settings for what took its colours when created (badges, letter tiles, inline styles). Anything
  new that bakes in a `C[...]` colour needs handling there too. Arrow images are per theme
  (`up_<theme>.png`) because Qt caches images by file name. Optional keys: `on_yellow` (text
  on yellow buttons/badges, needed by dark themes), `bottom_accent` (Downloads/Activity log tabs).
- **Other programs** (7-Zip, kdialog/zenity, xdg-open): a bundled build points `LD_LIBRARY_PATH`,
  `QT_PLUGIN_PATH`, `SSL_CERT_FILE`... at its own folder, and the system's programs then fail to load.
  Start them with `env=T.child_env()` (subprocess) or `_clean_process_env(proc)` (QProcess); open
  links and folders with `open_url()`, not `QDesktopServices.openUrl` directly.
- **Colours**: the stylesheet only styles the app's own widgets, so `main()` also sets
  `light_palette()`. Without it, dialogs that run inside the app (KDE's or Qt's file dialog,
  message boxes) take backgrounds from a dark system scheme and show dark text on black.

## Copied into emutracker-web

The web UI (`decimus476/emutracker-web`, a separate repository; see docs/roadmap.md) runs on this
project's Docker image and calls the backend (`T.process`, `T.download_part`, the fetchers...)
directly, but it started from **copies** of these parts of the desktop app:

- `app/worker.py`: `Worker._job` (what Update / Download all / a nightly that equals the stable
  release mean in files) and `Worker._remap` (a file picked from an older listing -> the new one).
- `app/ondisk.py` (what's on disk vs. the latest release, `outdated_names`...) and `app/entry.py`
  (`Entry`), which `_job` relies on.
- `app/bridge.py`: `make_progress_cls` (the progress class `T.process` gets: the methods it
  and `T.download_part` call, pause and cancel).
- `app/worker.py`: `Worker._icon_urls`, `_get` and the icon rules in *Conventions* (no owner
  profile pictures, the letter tile, the cache tag).
- `app/notes.py`: `notes_markdown` and `_html_to_markdown` (release notes: single line breaks
  kept, HTML turned into Markdown).
- `packaging/changelog.py` (as `scripts/changelog.py`, for its own CHANGELOG.md). Its release
  notes page uses `T.app_releases` (1.11.0+).

When one of these changes here, make the same change in emutracker-web or open an issue there.
Renaming or changing the backend functions it calls breaks it too: it pins a released image, so it
finds out when it moves to the new version.

## Ideas not done yet

- Workflow: if a release for the tag already exists, attach the packages instead of failing.
- Windows/macOS builds are unsigned. (macOS: Apple Silicon and Intel builds, two CI jobs;
  if GitHub retires the Intel runner `macos-15-intel`, the Intel job needs another runner or dropping.)
