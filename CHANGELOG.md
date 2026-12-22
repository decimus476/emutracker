# Changelog

What's new in each version of Emu Tracker. Each release on GitHub carries its section, and the
desktop app shows them (the **New version** notice, Settings > About > **Release notes**).

New changes go under "Unreleased"; `packaging/release.sh` turns that heading into the version
and date.

## 1.12.1 (2026-12-22)

- Old versions: when a project publishes two builds under one name on the same day (FinalBurn
  Neo's "latest", for one), the build before is kept whole. With a low **Keep old versions**
  limit, some of its files were deleted from `_archive`.

## 1.12.0 (2026-12-22)

- The list: 8 emulators, 10 launchers and 13 tools added (among them Geartowns, Geardox,
  VirtualC64, XM8M, Eglantine, OpenEmux, Exodium, FS-UAE Launcher, Redumper GUI, XboxKit and
  ps3dec). New systems: Nintendo Switch 2, FM Towns and PC-8801.
- RPCS3: when one of its download pages can't be reached, the files you have from it stay
  (the command line could archive or delete them), and no build for another CPU type is
  downloaded in their place.
- Importing settings updates the Follow tab too, so its next Save no longer brings the old
  choices back. Nor does it undo a channel you changed on a card meanwhile.
- Update never fetches a build for another CPU type: a release without one for yours (x86-64, say)
  no longer offers its ARM64 build instead.
- A busy server (errors 429 and 5xx) no longer throws away a partial download: the next run
  carries on from there.
- Fixed download links: a check that fails for now no longer downloads and archives the same
  file again.
- A check that fails keeps the release found before it, with the error shown in the card, so an
  update you know about doesn't disappear.
- Your own entries: if their file is damaged, Emu Tracker says so and keeps a copy of it before
  saving (it was overwritten).
- Moving the emulators folder no longer reports its lock file as a problem, and quitting during a
  move asks first.
- Update all and Download all leave out entries that are no longer available.
- Pausing or cancelling a download that has just finished shows it as done.
- The Activity log no longer loses lines while something is checked in the background.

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
