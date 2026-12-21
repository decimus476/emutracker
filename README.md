<p align="center">
  <img src="assets/icons/256x256/emutracker.png" width="160" alt="Emu Tracker logo: an emu with binoculars">
</p>

# Emu Tracker

  DISCLAIMER: This tool was created with the assistance of AI. Specifically Claude Code.

> **Emu Tracker is an archival tool, and only that.** It keeps a complete, verified archive of
> emulators, launchers and tools (the current builds and the versions before them) and
> doesn't set up, check or manage anything you use them with.

Emu Tracker downloads the newest releases of emulators and emulator front ends from their
**official release pages** as they come out, and keeps an archive of older versions. It collects
the download files: it doesn't install or update the programs themselves. It comes as a retro,
Super Nintendo-styled desktop app and as a command-line tool, and both work on the same
download folder.

It was made for people who keep a collection of emulators, often for several computers and
operating systems at once. For example, you might have a Windows PC, a Linux handheld and an Android
phone, and want one tidy place that always has the current build of each emulator, plus the
last few versions in case an update breaks something.

> Emu Tracker only downloads the emulators themselves, from the places their developers
> publish them. It never downloads games, BIOS files, firmware or keys. Every emulator and
> launcher is third-party software under its own license; this project is not affiliated
> with any of them.

![Emu Tracker's emulator list](docs/screenshots/main.png)

---

## Contents

- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Installing](#installing)
  - [NixOS / Nix](#nixos--nix)
  - [Debian and Ubuntu (.deb)](#debian-and-ubuntu-deb)
  - [Fedora and openSUSE (.rpm)](#fedora-and-opensuse-rpm)
  - [Arch Linux](#arch-linux)
  - [Any Linux distribution (AppImage)](#any-linux-distribution-appimage)
  - [Windows and macOS](#windows-and-macos)
  - [From source (any operating system)](#from-source-any-operating-system)
- [Using the app](#using-the-app)
- [Using the command line](#using-the-command-line)
- [Where files are kept](#where-files-are-kept)
- [GitHub token](#github-token)
- [Supported emulators, launchers and tools](#supported-emulators-launchers-and-tools)
- [Building the packages yourself](#building-the-packages-yourself)

---

## What it does

- **Tracks 112 emulators, 30 launchers / front ends and 40 tools**, from Atari to
  PlayStation 5 (the full list is [below](#supported-emulators-launchers-and-tools)). You can
  add your own emulators from any GitHub repository or direct download link.
- **Follow what you use.** Tick the emulators, launchers and tools whose new releases you want on
  the **Follow** tab, with the systems, Linux package types and CPU types you want. The other tabs
  list what you follow.
- **Lists every build of the latest release by operating system**, including Windows, Linux (AppImage,
  Flatpak, .deb, .rpm, Arch packages, archives), macOS, Android and iOS. Download exactly the files you want.
- **"Get for this PC"** picks the build that fits the computer you're on in one click. That's
  the right operating system and CPU, and on Linux your distribution's own package when one exists
  (.deb, .rpm or an Arch package), else an AppImage.
- **Shows when updates are available.** One click (or **Update all**) replaces the files you
  have with their newer versions. **Notes** shows what's new in the release, inside the app.
- **Flags projects that have stopped.** A badge marks emulators whose repository is archived, or
  that haven't released anything in over two years.
- **Keeps old versions.** Replaced files move to an `_archive` folder, limited to the
  last *N* versions if you like (3 by default in the app; the command line keeps them all
  unless you give `--keep`), or are deleted if you prefer. Each entry shows how
  much space it uses, and **Trim now** applies the limit to everything at once. **Files** lists
  an entry's current and older files, and deletes one or all of them if you want the space back.
- **Downloads everything if you want.** **Download all**, on the toolbar or on any emulator,
  gets every build of the latest release.
- **Downloads safely.** Interrupted downloads resume. Every file is checked against
  the size and checksum the host publishes, and archives are tested before they are kept.
  **Verify files** re-checks everything on disk later. Each emulator folder also gets a
  `checksums.sha256`, so a copy of your collection can be checked anywhere with
  `sha256sum -c checksums.sha256`, without the app.
- **Unpacks if you want.** `.zip`, `.7z` and `.tar` downloads can be unpacked into a
  ready-to-run folder next to the archive.
- **Stable, nightly or both**, per emulator, where the project publishes development builds.
- **Search**, by emulator name or by system (e.g. "SNES", "PlayStation 2").
- **Download queue** with pause, resume and cancel.
- **Data hoard modes** for people who want everything: every emulator, launcher and tool you
  follow, stable *and* nightly builds, optionally with all extra files.
- **Backup**: export and import your settings, what you follow and custom entries to set up another
  computer the same way.

---

## How it works

**Sources.** Each emulator has a definition that says where its releases are published: a
GitHub, GitLab or Forgejo repository, a SourceForge project, or the project's own download
page. Emu Tracker asks that source for its **latest release** and sorts its files by operating
system, Linux package type and CPU, based on the file names. Nothing is downloaded from
unofficial mirrors.

**Your download folder.** You choose one folder. Emu Tracker makes three folders inside it:
`emulators`, `launchers` and `tools`. Inside those, every program gets a folder of its
own, with one sub-folder per operating system:

```
<your download folder>/
emulators/
  Dolphin/
    manifest.json          what Emu Tracker saved here: version, checksum and OS of each file
    Windows/
      dolphin-2512-x64.7z
      _archive/            older versions + checksums.sha256
    Linux/
      dolphin-2512-x64.AppImage
  PCSX2/ ...
  custom_emulators.json    emulators you added yourself (custom_launchers.json and
                           custom_tools.json: launchers and tools you added)
  selection.json           the command-line tool's saved choices
  source_status.json       which sources keep failing (shown as ⚠ FAILING)
  emutracker.log           what each run downloaded, archived or deleted
  .emutracker.lock         stops two copies of Emu Tracker updating at once (see below)
launchers/                 launchers / front ends, laid out the same way
  ES-DE/ ...
tools/                     tools (ROM managers, converters...), laid out the same way
  Igir/ ...
```

Before version 1.3.0 you chose the emulators folder itself, and the launchers were kept inside it
in `_Launchers`. The first time 1.3.0 runs it moves `_Launchers` out, beside the emulators folder,
as `launchers`, and the app's setting becomes the folder above. Nothing is downloaded again.
Before 1.6.0 the tools folder was called `rom-tools`; the app and the command-line tool rename it
to `tools` the first time they run (if it can't be renamed yet, it keeps being used as it is).

The emulators, launchers and tools can each have a folder of their own instead, for example
on another drive: **Settings → Download location** has a row for each under the main folder. An
empty row means the default folder inside the main folder. Changing one offers to move what you
already have.

**Manifests.** Each emulator's `manifest.json` records every file Emu Tracker saved: which
release it came from and its SHA-256 checksum. That's how it knows what you have, what's out of
date, which old file a new one replaces, and whether a file has been damaged. Manifests and the
other settings files are written to a temporary file first and then swapped in, so a crash or
power cut can't leave one half-written.

**Updates.** When a newer release replaces a file you have, the new file is downloaded and
checked first. Only then is the old one moved to `_archive/` (or deleted). If a download fails,
your old version stays, because a half-updated emulator is worse than an old one.

**Unpacking.** If you turn unpacking on, each archive is tested first. Every file inside must
land in the new folder: an archive with a path such as `../` or a link pointing outside that
folder is refused before anything is kept. That protects your other files. It doesn't make the
programs themselves safe to run: Emu Tracker downloads only from each project's official release
page, but it can't check what the program does. Treat a download as you would one you fetched
from that page yourself.

**The app and the command line share everything.** The desktop app is a front end for
`emutracker.py`. It uses the same folder layout, manifests and archive, so you can use either
one, or both, on the same folder. Only one works on a folder at a time: if the app is
downloading when a scheduled command-line run starts, the run is skipped with a message (and the
other way round), rather than both writing the same files. An open app that isn't downloading
doesn't block anything. The lock is let go when the program ends, even after a crash.

**Online emulator list.** Download pages move. The list of emulators is also published as
`definitions/emulators.json` in this repository, and the app can fetch it once a day, so a fixed
or newly added emulator reaches you without installing a new version. The file is plain data,
checked entry by entry; it is never run as code. The app reads it from this repository on
GitHub (set by `APP_REPO` in `src/emutracker/thispc.py`).

---

## Installing

| Operating system | Package | Status |
|---|---|---|
| NixOS / Nix | flake | ✅ tested |
| Debian 13+, Ubuntu 24.10+ | `.deb` | ✅ tested on Debian 13 |
| Fedora 39+, openSUSE Tumbleweed / Leap 16 | `.rpm` | ✅ tested on Fedora 45 and openSUSE Tumbleweed |
| Arch Linux and derivatives | `PKGBUILD` / `.pkg.tar.zst` | ✅ tested on Arch |
| Most Linux distributions | AppImage | ✅ tested on Debian 12 and Arch |
| Windows 10 / 11 (x64) | `.zip` | built and start-up tested automatically; not yet tried on a real PC |
| macOS 12+ (Apple Silicon and Intel) | `.dmg` | built and start-up tested automatically; not yet tried on a real Mac |

After installing, start **Emu Tracker** from your applications menu, or run `emutracker` in a
terminal.

### NixOS / Nix

The repository is a Nix flake.

**Try it without installing:**

```sh
nix run github:decimus476/emutracker
```

**Install it on NixOS** by adding the flake as an input and the package to your system:

```nix
# flake.nix
inputs.emutracker = {
  url = "github:decimus476/emutracker";
  inputs.nixpkgs.follows = "nixpkgs";
};

# a NixOS module
{ inputs, pkgs, ... }: {
  environment.systemPackages = [
    inputs.emutracker.packages.${pkgs.stdenv.hostPlatform.system}.default
  ];
}
```

Then `sudo nixos-rebuild switch`. To update later: `nix flake update emutracker`, then rebuild.

### Debian and Ubuntu (.deb)

Needs **Debian 13 (trixie) or newer, or Ubuntu 24.10 or newer**, which are the first releases with PySide6
in their repositories. On older versions, use the [AppImage](#any-linux-distribution-appimage).

```sh
sudo apt install ./emutracker_1.4.0_all.deb
```

`apt` installs the dependencies (Python and PySide6) for you. The package is small (about
600 KB) because it uses your system's Qt. To remove it: `sudo apt remove emutracker`.

### Fedora and openSUSE (.rpm)

Needs **Fedora 39 or newer, or openSUSE Tumbleweed / Leap 16**, which package PySide6. On other
rpm-based distributions, use the [AppImage](#any-linux-distribution-appimage).

```sh
sudo dnf install ./emutracker-1.4.0-1.noarch.rpm          # Fedora
sudo zypper install ./emutracker-1.4.0-1.noarch.rpm       # openSUSE
```

The dependencies (Python, PySide6 and 7-Zip) are installed for you. To remove it:
`sudo dnf remove emutracker` / `sudo zypper remove emutracker`.

### Arch Linux

**Install a built package:**

```sh
sudo pacman -U emutracker-1.4.0-1-any.pkg.tar.zst
```

**Or build it yourself** from a copy of this repository:

```sh
sudo pacman -S --needed base-devel git
git clone https://github.com/decimus476/emutracker.git
cd emutracker
packaging/arch/build.sh
sudo pacman -U dist/emutracker-*-any.pkg.tar.zst
```

Recommended, to check and unpack every kind of `.7z` download: `sudo pacman -S 7zip`.

### Any Linux distribution (AppImage)

A single file that includes everything it needs (about 50 MB). It runs on most distributions from about 2022 on
(glibc 2.35 or newer).

```sh
chmod +x Emu_Tracker-1.4.0-x86_64.AppImage
./Emu_Tracker-1.4.0-x86_64.AppImage
```

If it complains about FUSE, install FUSE 2: `sudo apt install libfuse2t64` (Ubuntu 24.04+),
`sudo apt install libfuse2` (older Ubuntu / Debian), `sudo dnf install fuse-libs` (Fedora)
or `sudo pacman -S fuse2` (Arch). On NixOS, use `appimage-run`, or the Nix package above.

The AppImage has no menu entry of its own. Tools such as Gear Lever or AppImageLauncher can add
one.

### Windows and macOS

Download them from the [Releases page](https://github.com/decimus476/emutracker/releases)
(under **Assets** of the latest release). They include Python and Qt, so nothing else is needed.
Each build is checked automatically that it starts, but neither has been tried on a real Windows
PC or Mac yet, so please report anything that doesn't work.

The builds aren't signed (that needs paid certificates from Microsoft and Apple), so both systems
warn the first time you open the app. This is expected:

**Windows 10 / 11 (64-bit):**

1. Download `Emu_Tracker-<version>-windows-x64.zip` and unzip it anywhere, e.g. in your
   Documents folder. Keep the files of the `emutracker` folder together.
2. Open `emutracker.exe` in that folder.
3. If Windows shows **"Windows protected your PC"**, click **More info**, then **Run anyway**.
   It only asks the first time.

**macOS 12 or newer:**

1. Download the `.dmg` for your Mac, open it, and drag **Emu Tracker** into **Applications**:
   - Apple Silicon (M1 or newer): `Emu_Tracker-<version>-macos-arm64.dmg`
   - Intel: `Emu_Tracker-<version>-macos-x86_64.dmg`

   Not sure which you have? Apple menu → **About This Mac**: "Chip: Apple M…" is Apple Silicon,
   "Processor: … Intel" is Intel.
2. Open it. macOS says it can't verify the app; click **Done** (not *Move to Trash*).
3. Open **System Settings → Privacy & Security**, scroll down to the message about Emu Tracker
   and click **Open Anyway**, then confirm. (On macOS 14 or older you can instead Control-click
   the app, choose **Open**, then **Open** again.) It only asks the first time.

If macOS says the app **"is damaged and can't be opened"**, run this once in Terminal, then open
it again:

```sh
xattr -dr com.apple.quarantine "/Applications/Emu Tracker.app"
```

### Docker (servers and NAS boxes)

For downloading new releases on a machine that's always on (Unraid, Synology, TrueNAS, any
Linux server), the command line comes as a container image for x86-64 and ARM64:
`ghcr.io/decimus476/emutracker`. It runs once (on a schedule you set), downloads anything new
and stops. [`packaging/docker/README.md`](packaging/docker/README.md) has the setup for Unraid,
Docker Compose and plain `docker run` / Podman.

### From source (any operating system)

Needs **Python 3.10 or newer** (from [python.org](https://www.python.org/downloads/) on Windows
and macOS; already present on most Linux systems) and **git**.

```sh
git clone https://github.com/decimus476/emutracker.git
cd emutracker
python3 -m venv .venv
. .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install PySide6 certifi py7zr
python emutracker_gui.py          # the app
python emutracker.py --help       # the command-line tool
```

`certifi` supplies HTTPS certificates where the system's aren't found (macOS in particular).
`py7zr` checks `.7z` files when 7-Zip isn't installed, and unpacks them (if you turn unpacking
on) whenever it can. Installing **7-Zip 23 or newer** (`7zz`; the `7zip` package on Debian 13+,
Arch and Homebrew, or 7-zip.org on Windows) is better: checks are faster, and some builds (for
example Windows-on-ARM ones) use a compression method only 7-Zip 23+ can read, so 7-Zip takes
over for those. Without it, such files are still downloaded and checked against their
size and published checksum, just not opened.
The command-line tool alone needs nothing but Python.

On NixOS, `nix develop` in the repository gives you a shell with everything installed.

---

## Using the app

**First start.** Open **Settings** and:

1. Choose a **download location**: the main folder. Emu Tracker makes `emulators`, `launchers`
   and `tools` folders inside it. If you don't choose one, you're asked on your first
   download.
2. Optionally, give the emulators, launchers or tools a folder of their own (on another
   drive, say) in the **Emulators**, **Launchers** and **Tools** rows below it. Leave a row
   empty to use the main folder.
3. Paste a **GitHub token** (optional, but recommended; see [below](#github-token)), then
   press **Test**.

Then, on the **Follow** tab, tick the emulators, launchers and tools whose new releases you want
and press **Save**. The **Emulators**, **Launchers** and **Tools** tabs list what you follow; press
**Check for updates** there.

![The Settings tab](docs/screenshots/settings.png)

**Emulators, Launchers and Tools tabs.** Each entry shows its icon, the systems it
emulates (or what it does), and badges:

| Badge | Meaning |
|---|---|
| `HAVE 1.63` | the version you have downloaded |
| `NEW 2.0` | a newer version is available (**Update** downloads it) |
| `NIGHTLY` | you follow development builds for this entry |
| `⚠ FAILING` | its download source has failed several checks in a row (hover for the error) |
| `ARCHIVED` | the project's repository is archived (read-only): no more releases are coming |
| `QUIET 3Y+` | no new release for over two years: finished, paused or abandoned (hover for the date) |
| `CUSTOM` | an entry you added |

![The Tools tab, with Igir, JRomManager, oxyromon, Retool, RomVault and SabreTools](docs/screenshots/tools.png)

Click an entry to expand it:

- **Get for this PC** downloads the build that fits this computer (shown next to the button).
- Below it is every file of the latest release, by operating system, with **Download**
  (green), **Update** (purple, it replaces an older file you have) or **✓ HAVE**.
- **Stable / Nightly / Both** chooses releases, development builds, or both. With **Both**, the
  card lists each in its own section, and downloads, badges and **Update all** cover both. If
  a project has no separate development builds, its nightly section says so instead of
  repeating the stable files.
- **Update** (only when a newer version is waiting) downloads the newer versions of the files you have.
- **Files** lists what you have: the current version (each channel) and the older versions in
  `_archive`, with each file's size, **Show in folder** and **Delete**, and **Delete all files**
  at the bottom. Both ask first, and deleting can't be undone. With a Normal collection, deleted
  files stay deleted (**Download** brings them back); a data hoard downloads them again unless you
  choose **Delete and unfollow**. Files Emu Tracker didn't download are never touched, with one
  exception: anything you put in an `_archive` folder yourself counts as an older version
  (an `_archive` folder that came inside an unpacked program is left alone).

  ![The Files window for PCSX2: the current version and an older one, each file with Show in folder and Delete](docs/screenshots/files.png)
- **Folder** opens its download folder. **Notes** shows the release notes in the app (a tab
  each for stable and nightly), with links to the project and the release at the top, or opens
  the download page when the project publishes none.
  The space the entry uses on disk is shown next to **Folder** (hover for current files versus
  old versions); the total is at the bottom of the window.
- **Unfollow** stops following it: it leaves the tab (its files stay), and you can follow it
  again on the **Follow** tab.

![An expanded entry, listing every file of the latest Dolphin release](docs/screenshots/card.png)

The toolbar has search, filters (**Installed**, **Updates**), **Check for updates**, **Update
all**, **+ Custom** (add your own emulator, launcher or tool from a GitHub repository or download
links, on each tab) and **Verify files** (checks that tab's downloaded and archived files against their checksums;
`--verify` on the command line checks all three folders).

**Downloads panel.** At the bottom, every download shows its progress, with **Pause** (the
partial file is kept and **Resume** carries on from there) and **Cancel** (the partial file is
deleted). The **Activity log** tab shows what's happening in detail.

![Downloads in progress, with Pause and Cancel](docs/screenshots/downloads.png)

**Follow tab.** Like the web UI's Follow page. On the left, the Emulators, Launchers and Tools
lists: tick what to follow, pick each project's channel (Stable, Nightly or Both), see its status
(active, `QUIET`, `ARCHIVED`, failing) and add or remove your own entries. On the right, what
**Download all** and the data hoards fetch:
- **Systems to download for:** the operating systems (also what's listed when you open a card).
- **Linux formats** and **CPU types:** a system with no build for your CPU types gets the builds
  it has (as on the command line). **Arch packages** (`.pkg.tar.zst`, installed with
  `sudo pacman -U <file>`) are for Arch and the distributions built on it (CachyOS, EndeavourOS,
  Manjaro...); they arrived in 1.10.0, and are ticked for you if you had every format ticked.
- **Collection**, which sets what **Download all** and **Update all** cover:

  | Collection | Download all / Update all cover |
  |---|---|
  | **Normal** | each project you follow on the current tab, in its chosen channel, without extra files |
  | **Hoard lite** | every emulator, launcher **and** tool you follow, stable **and** nightly builds, without extra files |
  | **Hoard** | the same, **plus** extra files (source code, debug symbols, checksums, libretro cores, servers…) |

  In the hoard modes the toolbar button reads **Hoard lite** / **Hoard everything**, and **Update
  all** keeps the whole collection complete. Hoarding can take hundreds of gigabytes, and nightly
  builds change often, so set **Keep old versions**. When a project has no separate development
  builds, its "nightly" is the same release as stable and is not downloaded twice.
- **Keep old versions** in each `_archive` folder (All = never remove), **Trim now** (applies the
  limit to everything at once, after saying how much space that frees) and **Replaced versions**
  (archive them, or delete them instead).

Changes wait until you press **Save** in the bar that appears (or **Discard changes**). The first
time 1.9.0 starts, you follow everything you hadn't hidden, so the tabs look as before.

![The Follow tab: the emulator list with ticks, status and channel, and the systems, Linux formats, CPU types and collection beside it](docs/screenshots/follow.png)

**Settings** also has:
- **Download location:** the main folder, which holds `emulators`, `launchers` and `tools`.
  Below it is a row each for **Emulators**, **Launchers** and **Tools**: leave a row empty to
  use its folder inside the main folder (shown greyed out), or press **Browse...** to keep that
  kind somewhere else, such as another drive. **Default** empties the row again. Changing a folder
  offers to move what you already have there.
- **Lists:** whether to list extra files such as source code, debug symbols and checksums.
- **Downloads:** how many files download at the same time, and **Unpack downloads**.
- **Appearance:** a colour theme inspired by a classic console: Super Nintendo (the default),
  NES, Nintendo 64, GameCube, Switch, Genesis, PlayStation, Xbox or Atari 2600.
  The colours change as soon as you pick one.
- **Backup:** export and import your settings.
- **App data:** where the app keeps its settings, what you follow and your own icons:
  on this computer (the default), **with my collection** (an `app-data` folder in your download
  folder) or any folder you choose. On an external drive or NAS, another computer can use the same
  setup: choose the same folder there. The GitHub token and the cache stay on each computer unless
  you choose otherwise (the app warns first about the token: shared drives often can't keep a file
  private). **Apply and restart** copies everything over. If the folder isn't there when the app
  starts (drive not connected), it asks whether to try again or use this computer's settings for now.
- **About:** the version you have, **Check for app updates** and **Release notes** (what's new in
  your version).

**New versions of Emu Tracker.** The app checks once a day. When a newer version is out,
**New version** appears at the far left of the bottom bar, and stays there until you update. Click
it for what's new in every version since yours, and the download page. The notes are the same as
on each [release on GitHub](https://github.com/decimus476/emutracker/releases) and in
[CHANGELOG.md](CHANGELOG.md).

**Your own icons.** If an entry has no icon, or you'd like a different one, right-click it and
choose **Use my own icon...**. A square image works best: **256 × 256 pixels** is ideal, and at least
**88 × 88** (icons are shown at 44 × 44, which is 88 × 88 pixels on high-resolution screens).
PNG with a transparent background looks best; JPG, ICO, BMP, GIF and WebP work too. Other shapes
get transparent edges, and bigger images are scaled down. **Remove my own icon** in the same menu
goes back to the downloaded one. The app keeps them as `<settings folder>/icons/emulator_<name>.png`
(`launcher_<name>.png`, `tool_<name>.png`); you can also put PNGs there yourself.

Icons are otherwise downloaded from the entry's own logo link, Flathub, or the project's website.
A project owner's GitHub profile picture is never used, since it's often a person rather than the
project; with no icon found, the entry shows a letter tile.

---

## Using the command line

The command-line tool tracks the emulators you select and downloads everything new for the operating systems,
Linux package types and CPU types you choose. It's ideal for scheduled runs. Run it as
`python emutracker.py` from source, or as `emutracker cli` when installed:

```sh
emutracker cli              # first run: choose emulators, OSes etc., then download
emutracker cli              # later runs: download anything new
emutracker cli --select     # change your choices
emutracker cli --check      # dry run: show what's new, download nothing
emutracker cli --list       # show what you have
emutracker cli --verify     # check every file against its checksum
emutracker cli --usage      # how much space each emulator uses
emutracker cli --delete-files pcsx2   # delete every PCSX2 file (asks first)
emutracker cli --this-pc    # only the one build of each emulator that fits this computer
emutracker cli --explain --only pcsx2   # how each file is sorted, and why it would (not) be downloaded
```

Like the app, it checks once a day for an updated emulator list (fixes for moved download
pages) and tells you when a new Emu Tracker is out; `--offline` skips that.

It uses the download folder chosen in the app (**Settings > Download location**) and the app's
GitHub token, so the app and the command line share one collection. If the app has no
folder set, it uses the current folder; `--dir ~/somewhere` picks any other folder. Either way,
the folder holds `emulators`, `launchers` and `tools`.

Your choices are saved in `selection.json` in the `emulators` folder. The most useful options
(`--help` lists them all):

| Option | Effect (this run only, unless noted) |
|---|---|
| `--dir DIR` | the download folder (default: the one set in the app, else the current folder) |
| `--emulators-dir DIR` / `--launchers-dir DIR` / `--tools-dir DIR` | keep the emulators / launchers / tools in a folder of their own (default: as set in the app, else inside the download folder) |
| `--select` | change your saved choices (saved) |
| `--only dolphin pcsx2 igir …` | limit to these emulators / launchers / tools (`--list-keys` shows the names) |
| `--no-launchers` / `--no-tools` | skip the launchers / the tools |
| `--launcher-versions` / `--tool-versions stable\|prerelease\|both` | which releases of the launchers / tools to check |
| `--this-pc` | only the build of each emulator that fits this computer (like **Get for this PC**) |
| `--explain` | for each file of the latest release: the OS, Linux package type, CPU type and extras category it was given, whether a run would download it and if not why, and the best file for this computer. Downloads nothing |
| `--os windows linux …` | limit to these operating systems |
| `--linux-formats appimage flatpak …` | Linux package types to download |
| `--cpu x64 arm64 …` | CPU types to download |
| `--nightly` | use development builds where available |
| `--keep N` | keep the last N versions in each `_archive` folder (0 = all) |
| `--old-versions archive\|delete\|ask` | what to do with replaced versions (default: ask) |
| `--unpack` / `--no-unpack` | unpack `.zip` / `.7z` / `.tar` downloads |
| `--extras source debug …` | also download extra files (source code, debug symbols…) |
| `--jobs N` | files downloaded at the same time (default 3) |
| `--force` | download again even if up to date |
| `--watch HOURS` | keep running and check again every N hours |
| `--hoard-lite` | data hoard: every emulator, launcher and tool, stable **and** nightly, every CPU and Linux package type, for your selected OSes (or `--os`); no extras |
| `--hoard` | like `--hoard-lite`, plus all extra files |
| `--usage` | show the space each emulator, launcher and tool uses (current files and old versions), then stop |
| `--trim` | apply the `--keep N` (or saved) limit to every `_archive` folder now, then stop; with `--check`, only say what it would free |
| `--delete-files KEY …` | delete every downloaded file of these entries, current and older versions, then stop. Shows what goes and asks first (`--yes` doesn't ask, for scripts); with `--check` (or `--dry-run`), only says what would go. Entries you still select are downloaded again by the next run |
| `--add-project NAME LINK` | add your own emulator from a project link (GitHub, GitLab, Codeberg / Forgejo / Gitea, SourceForge) or a direct download link; new releases are found automatically (except for direct links) |
| `--add-github NAME owner/repo` | add your own emulator from a GitHub repository (saved; the app shows it too) |
| `--add-link NAME URL [URL…]` | add your own emulator from direct download links |
| `--add-as launcher\|tool` | with `--add-project` / `--add-github` / `--add-link`: add a launcher or tool instead |
| `--offline` | don't check online for an updated emulator list or a new Emu Tracker |

The `emulators` folder also gets a `README.txt` and an `emulators.txt` describing what you have.

---

## Where files are kept

| | Linux | Windows | macOS |
|---|---|---|---|
| App settings (incl. GitHub token) | `~/.config/emutracker/` | `%APPDATA%\emutracker\` | `~/Library/Application Support/emutracker/` |
| Cache (release data, icons) | `~/.cache/emutracker/` | `%LOCALAPPDATA%\emutracker\cache\` | `~/Library/Caches/emutracker/` |
| Downloads | the folder you choose | the folder you choose | the folder you choose |

These are the defaults. **Settings → App data** can keep the settings (and, if you choose, the token
and cache) in another folder instead, e.g. with your collection on an external drive or NAS; a small
`data_location.json` in this computer's settings folder says where. The settings file is readable only
by you, because it can hold your GitHub token. Settings → About shows the exact folders.

---

## GitHub token

Most emulators publish their releases on GitHub. Without a token, GitHub allows **60 checks an
hour**, which is not enough to check every emulator more than once. With a token, it allows **5,000**.

To make one, press **Create token** under **Settings → GitHub API token**: it opens GitHub's page
for a new fine-grained token, already filled in (a name, a one-year expiry, public repositories,
read-only, no permissions). Sign in, press **Generate token**, and copy it. Or by hand: github.com →
**Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new
token**, with **Repository access** set to **"Public repositories (read-only)"**. Paste it into
**Settings → GitHub API token** in the app, or into `github_token.txt` in the app settings folder
(see [Where files are kept](#where-files-are-kept); on Linux `~/.config/emutracker/github_token.txt`).
The app and the command-line tool both use that file. The command-line tool also reads the
token from the `EMUTRACKER_GITHUB_TOKEN` environment variable, which wins over the file (handy
in a container). It stays on this computer even when the app's
data is kept elsewhere, unless you choose otherwise under **Settings → App data**.

---

## Supported emulators, launchers and tools

**Emulators (112):** 3Beans, 86Box, Altirra, Amiberry, AppleWin, aPS3e, ares, Atari800, Azahar,
AzaharPlus, BizHawk, Bochs, Borked3DS, bsnes, Cemu, CitraVR, Clock Signal, ClownMDEmu, Commander X16
Emulator, Cxbx-Reloaded, Deecy, Dolphin, DOSBox Staging, DOSBox-X, DuckStation, Eden, Eglantine,
EKA2L1, FCEUX, FinalBurn Neo, Flycast, FS-UAE, Fujisan, Gearboy, Gearcoleco, Geardox, Geargrafx,
Gearlynx, Gearsystem, Geartowns, Gecko, Genesis Plus GX, Gopher2600, gopher64, Hades, Hatari, Hydra,
Hypseus Singe, IBMulator, jgenesis, Kega Fusion, Kronos, KytyPS5, Lindbergh Loader, Ludo, MAME,
Manic EMU, Mednafen, melonDS, melonDS Android, Mesen, MesenCE, mGBA, NanoBoyAdvance, Nestopia,
NooDS, OpenEmu-Silicon, openMSX, Panda3DS, PCSX2, PicoDrive, PinMAME, PPSSPP, Project64, Provenance,
Redream, RetroArch, RMG, RPCS3, Ruffle, Ryubing, SameBoy, ScummVM, shadPS4, SharpEmu, SkyEmu, Sly,
Snes9x, Snow, SSF, StarPSX, Stella, Supermodel, TetaNES, uoYabause, vAmiga, VICE, Virtual Jaguar Rx,
VirtualC64, Visual Pinball X, VisualBoyAdvance-M, Vita3K, xbased, xemu, Xenia Canary, Xenia Edge,
Xenia Manager, XeniOS, XM8M, Yabause, Ymir, ZEsarUX.

**Launchers / front ends (30):** Ample, Argosy Launcher, Attract-Mode Plus, Cannoli, CocoonFE,
Console Launcher, Daijishou, emuze, ES-DE, Exodium, FS-UAE Launcher, Gameflow Deck, iiSU, Irori,
Kyaraben, Lemuroid, Lutris, NeoStation, OpenEmux, Pegasus, PlayFieldPortal, Playnite, RetroBat,
RetroDECK, Retrom, shadPS4 Qt Launcher, Simple Launcher, Titanius Launcher, Winlator, XSEmu
Launcher.

**Tools (40):** Arcade Manager, BoilR, CHD Studio, EmuDeck, EmuSync, extract-xiso, Game Format
Converter, GameForge, HDL Batch Installer, Igir, JRomManager, Ludusavi, namDHC, nsz, OpenROM,
oxyromon, PS3 Disc Dumper, PS3 Quick Disc Decryptor, ps3dec, PSXPackager, RAHasher, Redumper GUI,
Repackinator, Retool, RetroScrap 2000, ROM Librarian, ROM Properties, rom-converto, rom-weaver,
ROMie, RomSieve, RomVault, SabreTools, SaveState, ShaderGlass, Skyscraper, Steam ROM Manager,
UniPatcher, verifydump, XboxKit. They manage, convert and dress up game collections: DAT managers
(No-Intro, Redump...), disc image converters (CHD, PBP, Xbox ISO, NSZ), disc dumpers, scrapers, save
backups, shader overlays and library tools. Emu Tracker downloads the tools' new releases; the work
itself is done in them.

Missing one? Use **+ Custom** in the app to add any emulator, launcher or tool published on
GitHub or at a direct download link. To suggest it for everyone, open a **Suggest an entry**
issue (or a **Broken entry** issue if one stops working). The list follows these rules:

- **Added** when the project has official downloads (not only source code), a release in the last
  2 years, and fits Emu Tracker's scope: emulators, launchers and tools, nothing that ships
  games, BIOS files, firmware or keys.
- **QUIET** when there has been no release for 2 years (shown as a badge).
- **Retired** when its source is gone, archived or taken down: it stays in the list, your files
  are kept, but it's no longer checked.

Every entry is checked once a week; problems are listed in the **List health** issue. Changes to
the list reach every copy of the app within a day, without a new release.

---

## Building the packages yourself

Everything needed to build the packages is in `packaging/`. Build output goes to `dist/`.

| Package | Command |
|---|---|
| Nix | `nix build` |
| `.deb` | `packaging/deb/build.sh` (needs `dpkg-deb`) |
| `.rpm` | `packaging/rpm/build.sh` (needs podman or docker; builds inside Fedora) |
| Arch | `packaging/arch/build.sh` (on Arch) |
| AppImage | `packaging/appimage/build.sh` (needs podman or docker; builds inside Ubuntu 22.04) |
| Windows | `packaging\windows\build.ps1` (on Windows) |
| macOS | `packaging/macos/build.sh` (on a Mac) |

[`packaging/README.md`](packaging/README.md) has the details, including how to make a release
and update the online emulator list.

The version number is `__version__` in `src/emutracker/__init__.py`; `packaging/release.sh`
raises it for each release, so package managers treat a new build as an upgrade.

---

## License

Emu Tracker is free software: you can redistribute it and/or modify it under the terms of the
**GNU General Public License, version 3 or (at your option) any later version**, as published
by the Free Software Foundation. It comes with **no warranty**. See [`LICENSE`](LICENSE).

In short: you may use, study, change and share it. If you distribute a changed version, you must
publish its source code under the same license.

This covers Emu Tracker's own code and the emulator list (`definitions/emulators.json`). The
emulators and launchers it downloads are separate projects under their own licenses.

---

## Credits

- Built with Python and [Qt for Python (PySide6)](https://doc.qt.io/qtforpython/), LGPL-3.0.
- Title font: [Russo One](https://fonts.google.com/specimen/Russo+One) by Jovanny Lemonad,
  SIL Open Font License (`assets/fonts/OFL.txt`).
- Emulator icons are downloaded at runtime from each project's own logo link, Flathub or website,
  and belong to their respective projects.
