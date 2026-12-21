# Changelog

What's new in each version of Emu Tracker. Each release on GitHub carries its section, and the
desktop app shows them (the **New version** notice, Settings > About > **Release notes**).

New changes go under "Unreleased"; `packaging/release.sh` turns that heading into the version
and date.

## Unreleased

- The list: 8 emulators, 10 launchers and 13 tools added (among them Geartowns, Geardox,
  VirtualC64, XM8M, Eglantine, OpenEmux, Exodium, FS-UAE Launcher, Redumper GUI, XboxKit and
  ps3dec). New systems: Nintendo Switch 2, FM Towns and PC-8801.

## 1.11.0 (2026-12-10)

- The desktop app tells you when a new version is out: **New version** at the far left of the
  bottom bar, after its daily check, until you update. Click it for what's new and the
  download page.
- Settings > About > **Release notes**: what's new in the version you have.
- Release notes for each version, in this file and on each GitHub release.

## 1.10.0 (2026-12-10)

- Arch Linux packages (`.pkg.tar.zst`) are a Linux type of their own, no longer unsorted extras.
  **Get for this PC** offers them first on Arch and distros built on it (never elsewhere, nor on
  SteamOS / ChimeraOS); they are never unpacked.
- A saved choice of every Linux type gets the new type; a choice that left types out stays as
  it was.
- The list: 21 emulators, 4 launchers and 10 tools added (among them Bochs, Visual Pinball X,
  PinMAME, vAMIGA, EKA2L1, Commander X16, TetaNES, Gopher2600 and Ludusavi).

## 1.9.1 (2026-12-09)

- Command line: stops when a folder set in the app is missing, instead of creating it.
- Online list: entry names must work as folder names.
- Forgejo release notes: only https links.
- Delete, Trim and Verify leave a program's own `_archive` folder alone.
- Safer saving of README.txt, emulators.txt and the app's files; the token's temporary file is
  private from the start.
- The Follow tab takes a new theme's colours.
- The list: nine emulators added; list rules now ask for a release in the last 2 years.

## 1.9.0 (2026-12-09)

- Desktop app: the **Follow** tab (what you follow and download, in one place) and a **Files**
  window on each card.
- Delete an entry's files by hand, in the app or with `--delete-files`.

Earlier versions: see the commit history on GitHub.
