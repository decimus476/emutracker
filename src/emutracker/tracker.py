# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Emu Tracker authors
# Emu Tracker is free software under the GNU General Public License, version 3 or later;
# it comes with NO WARRANTY. See the LICENSE file for details.
"""Emu Tracker's command line and everything but the window (standard library only).

The code is in the modules beside this file; `tracker` is their index. Every name any of them
defines can be reached here (tracker.process, tracker.SETTINGS...), always live: reading
tracker.X reads it from the module that owns it, and setting tracker.X (as the app and the
tests do, e.g. mock.patch.object(tracker, "get_json", ...)) sets it there.

    common     shared values: the GitHub token holder, user agent, OS names, write_safely
    lists      the emulator list (definitions/emulators.json): loading, checking, the online copy
    folders    the folder layout: emulators/, launchers/, tools/; older layouts
    classify   sorting files: extras, OS, Linux package type, CPU type; the picker's SETTINGS
    model      Asset, Release
    net        http_open, get_json, get_text
    appdata    where the app keeps its settings and cache (Settings > App data)
    thispc     the app's project and version, this computer, best_for_this_pc
    tokens     the GitHub token file and questions
    logs       emutracker.log
    sources    one fetcher per kind of download site (FETCHERS), release notes, project status
    custom     your own entries (custom_emulators.json ...)
    files      downloading files into place, archives, disk space, usage, trimming
    download   download_part (resume + verify) and the progress bars
    unpack     unpacking and testing archives; starting other programs
    manifest   manifest.json and checksums.sha256 per entry
    process    which files are wanted, and process(): one entry, step by step
    verify     --verify
    health     source_status.json: which sources keep failing
    selection  selection.json and the picker's questions
    reference  emulators.txt and README.txt
    lock       one copy at a time (.emutracker.lock)
    delete     an entry's files, and deleting them by hand
    cli        the command line: main()
"""
import importlib
import types

# The standard library, as the code before the split imported it (tests reach some of it
# through here, e.g. tracker.subprocess.run)
import argparse
import contextlib
import errno
import hashlib
import http.client
import io
import json
import logging
import logging.handlers
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import textwrap
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Load every module (without binding their names here: "unpack" and "process" are both a
# module and a function, and tracker.unpack must be the function)
for _m in "common, lists, folders, classify, model, net, appdata, thispc, tokens, logs, sources, custom, files, download, unpack, manifest, process, verify, health, selection, reference, lock, delete, cli".split(", "):
    importlib.import_module(f"{__package__}.{_m}")

_OWNER = {
    'ALL_OSES': 'common',
    'ALWAYS_SKIP_RE': 'classify',
    'APP_DIR_NAME': 'appdata',
    'APP_REPO': 'thispc',
    'APP_VERSION': 'thispc',
    'ARCHIVE_EXTS': 'unpack',
    'ARCHIVE_SUMS': 'files',
    'ARCH_DISTROS': 'thispc',
    'ARCH_PACKAGE_RE': 'classify',
    'Asset': 'model',
    'BAR_COLORS': 'download',
    'COLLECTION_LOCK': 'lock',
    'CPU_HELP': 'classify',
    'CPU_TYPES': 'classify',
    'CHECK_TIMEOUT': 'custom',
    'CUSTOM_FILES': 'custom',
    'CUSTOM_SOURCES': 'custom',
    'CUSTOM_WHAT': 'custom',
    'CollectionLock': 'lock',
    'DATA_DEFAULTS': 'appdata',
    'DATA_FALLBACK': 'appdata',
    'DATA_IN_COLLECTION': 'appdata',
    'DATA_POINTER': 'appdata',
    'DEB_DISTROS': 'thispc',
    'DEFINITIONS_FILE': 'lists',
    'DEFINITIONS_SCHEMA': 'lists',
    'DEFINITION_KEYS': 'lists',
    'DIM': 'download',
    'DISK_MARGIN': 'files',
    'DOWNLOAD_ATTEMPTS': 'download',
    'DROPPED': 'sources',
    'DownloadInterrupted': 'download',
    'EMULATORS': 'lists',
    'EMULATORS_DIR': 'folders',
    'EXTRA_DIRS': 'classify',
    'EXTRA_HELP': 'classify',
    'EXTRA_RULES': 'classify',
    'EXTRA_TYPES': 'classify',
    'FAIL_ALERT': 'health',
    'FETCHERS': 'sources',
    'FOLDERS': 'folders',
    'FOLDER_SETTINGS': 'folders',
    'FORGEJO_HOSTS': 'custom',
    'FORMATS_BEFORE_1_10': 'classify',
    'FORMAT_HELP': 'selection',
    'FolderBusy': 'lock',
    'GITHUB': 'common',
    'HOST_CPU': 'thispc',
    'HOST_OS': 'thispc',
    'INACTIVE_DAYS': 'sources',
    'LAUNCHERS': 'lists',
    'LAUNCHERS_DIR': 'folders',
    'LAYOUTS': 'classify',
    'LINUX_FORMATS': 'classify',
    'LOCK_FILE': 'lock',
    'LOG': 'logs',
    'LOG_FILE': 'logs',
    'NEW_SETTINGS': 'selection',
    'NIGHTLY_SOURCES': 'sources',
    'NOTES_LIMIT': 'model',
    'NOT_SOURCE_PROBLEMS': 'health',
    'NO_PACKAGE_DISTROS': 'thispc',
    'OLD_APP_DIR_NAME': 'appdata',
    'OLD_COMMANDS_FILE': 'reference',
    'OLD_LAUNCHERS_DIRS': 'folders',
    'OLD_LOG_FILE': 'logs',
    'OLD_SYSTEMS_FILE': 'reference',
    'OLD_TOOLS_DIR': 'folders',
    'ONLINE_EVERY': 'lists',
    'OS_HELP': 'selection',
    'PJ64_BASE': 'sources',
    'PLAIN_UA': 'net',
    'PLAIN_UA_HOSTS': 'net',
    'POLICY': 'process',
    'PROGRESS': 'download',
    'Progress': 'download',
    'RATE_LIMITED': 'common',
    'README_FILE': 'reference',
    'RESET': 'download',
    'RETROARCH_PLATFORMS': 'sources',
    'RETROARCH_STABLE': 'sources',
    'RPM_DISTROS': 'thispc',
    'Release': 'model',
    'SELECTION_FILE': 'selection',
    'Stored': 'delete',
    'StoredFile': 'delete',
    'SETTINGS': 'classify',
    'SIDE_DEFAULTS': 'lists',
    'SIDE_LISTS': 'folders',
    'SIDE_VERSIONS': 'lists',
    'STATUS_FILE': 'health',
    'SYSTEMS_FILE': 'reference',
    'TOKEN_ENV': 'tokens',
    'TOKEN_FILE': 'common',
    'TOKEN_TEMPLATE': 'tokens',
    'TOOLS': 'lists',
    'TOOLS_DIR': 'folders',
    'UA': 'common',
    'WEB_PAGE_EXTS': 'download',
    '_7z_names': 'unpack',
    '_CUSTOM_ADDED': 'custom',
    '_REGEX_KEYS': 'lists',
    '_STATUS_LOCK': 'health',
    '_StdoutAbove': 'download',
    '_TOKEN_NEVER': 'tokens',
    '_URL_KEYS': 'lists',
    '_ask': 'selection',
    '_best_names': 'cli',
    '_check_links': 'unpack',
    '_clip': 'reference',
    '_clock': 'download',
    '_confirm': 'selection',
    '_enable_ansi': 'download',
    '_exact_names': 'folders',
    '_find_7z': 'unpack',
    '_gh_release': 'sources',
    '_hash_file': 'download',
    '_index_links': 'sources',
    '_inside': 'unpack',
    '_list_one': 'health',
    '_notes': 'model',
    '_numbers': 'selection',
    '_os_app_dirs': 'appdata',
    '_pair': 'download',
    '_part_paths': 'download',
    '_plain': 'lists',
    '_read_token_file': 'tokens',
    '_record_status': 'health',
    '_remove': 'files',
    '_rename_tools_folder': 'folders',
    '_side_folder': 'folders',
    '_side_tables': 'reference',
    '_split_tokens': 'selection',
    '_table_row': 'reference',
    '_test_7z': 'download',
    '_try_lock': 'lock',
    '_unsupported_method': 'download',
    '_ver_tuple': 'sources',
    '_write_private': 'common',
    'add_custom_emulator': 'custom',
    'add_custom_from_cli': 'cli',
    'add_flathub': 'sources',
    'all_folders': 'folders',
    'app_dirs': 'appdata',
    'app_download_folder': 'appdata',
    'app_folder_setting': 'appdata',
    'app_releases': 'thispc',
    'app_releases_markdown': 'thispc',
    'app_repo': 'thispc',
    'app_version': 'thispc',
    'apply_definitions': 'lists',
    'archive_or_delete': 'files',
    'archive_stem': 'unpack',
    'ask_for_github_token': 'tokens',
    'ask_missing_settings': 'selection',
    'ask_settings': 'selection',
    'asset_rel_path': 'sources',
    'best_for_this_pc': 'thispc',
    'build_assets': 'sources',
    'builtin_definitions_path': 'lists',
    'channel_state': 'manifest',
    'check_disk_space': 'files',
    'check_github_token': 'tokens',
    'check_online': 'lists',
    'child_env': 'unpack',
    'choose_files': 'process',
    'cpu_wanted': 'classify',
    'data_folder': 'appdata',
    'data_folder_missing': 'appdata',
    'data_location': 'appdata',
    'days_since': 'sources',
    'default_app_dirs': 'appdata',
    'definitions_tables': 'lists',
    'definitions_usable': 'lists',
    'detect_cpu': 'classify',
    'detect_os': 'classify',
    'distro_package_type': 'thispc',
    'dolphin_os': 'sources',
    'download_part': 'download',
    'emulators_folder': 'folders',
    'explain': 'cli',
    'extra_category': 'classify',
    'extract_archive': 'unpack',
    'failing_sources': 'health',
    'fetch_dolphin': 'sources',
    'fetch_forgejo': 'sources',
    'fetch_github': 'sources',
    'fetch_gitlab': 'sources',
    'fetch_mednafen': 'sources',
    'fetch_nightly_link': 'sources',
    'fetch_page': 'sources',
    'fetch_page_versions': 'sources',
    'fetch_pj64': 'sources',
    'fetch_redream': 'sources',
    'fetch_release': 'sources',
    'fetch_retroarch': 'sources',
    'fetch_sourceforge': 'sources',
    'fetch_static': 'sources',
    'fetch_yabause': 'sources',
    'file_group': 'manifest',
    'folder_of': 'folders',
    'folder_usage': 'files',
    'get_json': 'net',
    'archive_folders': 'delete',
    'delete_all': 'delete',
    'delete_file': 'delete',
    'get_text': 'net',
    'github_error': 'sources',
    'github_repo': 'custom',
    'handle_deselected': 'selection',
    'host_platform': 'thispc',
    'http_open': 'net',
    'human': 'files',
    'identify_link': 'custom',
    'is_emulators_folder': 'folders',
    'kind_of': 'folders',
    'layout_path': 'manifest',
    'linux_distro': 'thispc',
    'linux_format': 'classify',
    'linux_order': 'thispc',
    'linux_order_for': 'thispc',
    'list_local': 'health',
    'load_builtin_definitions': 'lists',
    'load_cached_definitions': 'lists',
    'load_custom': 'custom',
    'load_custom_emulators': 'custom',
    'load_github_token': 'tokens',
    'load_manifest': 'manifest',
    'load_selection': 'selection',
    'load_status': 'health',
    'local_info': 'reference',
    'looks_like_web_page': 'download',
    'main': 'cli',
    'move_old_app_dirs': 'appdata',
    'name_problem': 'custom',
    'not_the_sources_fault': 'health',
    'parse_os_release': 'thispc',
    'path_size': 'files',
    'pick_cpu': 'selection',
    'pick_emulators': 'selection',
    'pick_keep': 'selection',
    'pick_layout': 'selection',
    'pick_options': 'selection',
    'pick_retroarch_cores': 'selection',
    'pick_side': 'selection',
    'pick_unpack': 'selection',
    'prefer_ipv4': 'thispc',
    'process': 'process',
    'progress_wanted': 'download',
    'project_archived': 'sources',
    'project_link': 'custom',
    'project_page': 'sources',
    'prune_archive': 'files',
    'read_sums': 'files',
    'quiet': 'net',
    '_say': 'net',
    'readme_text': 'reference',
    'record_os': 'manifest',
    'record_status': 'health',
    'relayout': 'manifest',
    'release_page': 'sources',
    'report_failing': 'health',
    'resolve_filename': 'sources',
    'resolve_prune': 'process',
    'run_jobs': 'cli',
    'run_once': 'cli',
    'run_picker': 'selection',
    'safe_name': 'files',
    'save_custom': 'custom',
    'save_data_location': 'appdata',
    'save_github_token': 'tokens',
    'save_manifest': 'manifest',
    'save_selection': 'selection',
    'saved_formats': 'classify',
    'saved_web_page': 'download',
    'set_folders': 'folders',
    'setup_log': 'logs',
    'sha256_of': 'download',
    'show_usage': 'files',
    'source_problem': 'custom',
    'status_key': 'health',
    'system_names': 'lists',
    'table_for': 'custom',
    'test_archive': 'download',
    'temporary_error': 'net',
    'token_create_url': 'appdata',
    'token_file': 'tokens',
    'token_kept_apart': 'appdata',
    'stored_files': 'delete',
    'trim_archives': 'files',
    'unpack': 'unpack',
    'upgrade_app_dirs': 'appdata',
    'upgrade_layout': 'folders',
    'use_definitions': 'lists',
    'validate_definition': 'lists',
    'verify_all': 'verify',
    'version_tuple': 'thispc',
    'write_current_sums': 'manifest',
    'write_reference_files': 'folders',
    'write_safely': 'common',
    'write_sums': 'files',
    'write_systems_file': 'reference',
}


class _Index(types.ModuleType):
    """Reads, writes and deletes of a name go to the module that owns it."""
    def __getattr__(self, name):
        if name in _OWNER:
            return getattr(sys.modules[f"{__package__}.{_OWNER[name]}"], name)
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name in _OWNER:
            setattr(sys.modules[f"{__package__}.{_OWNER[name]}"], name, value)
        else:
            super().__setattr__(name, value)

    def __delattr__(self, name):
        if name in _OWNER:
            delattr(sys.modules[f"{__package__}.{_OWNER[name]}"], name)
        else:
            super().__delattr__(name)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(_OWNER))


sys.modules[__name__].__class__ = _Index


if __name__ == "__main__":                 # python3 -m emutracker.tracker
    try:
        importlib.import_module(f"{__package__}.cli").main()
    except KeyboardInterrupt:
        sys.exit(130)
