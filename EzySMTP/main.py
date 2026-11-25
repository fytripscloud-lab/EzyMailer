from __future__ import annotations

import sys
import html
import base64
import csv
import functools
import gzip
import hashlib
import json
import os
import re
import platform
import random
import time
import secrets
import subprocess
import shutil
import ssl
import sqlite3
import stat
import socket
import select
import string
import threading
import concurrent.futures
import contextlib
import uuid
import certifi
import xml.etree.ElementTree
import xml.parsers.expat
from datetime import datetime
from io import BytesIO
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode, urlparse, parse_qs
from math import ceil, sqrt
from dataclasses import dataclass, field
from pathlib import Path
import tempfile
import errno
from typing import Callable, Sequence

from backend import smtp_sender
from backend.local_api import (
    API_BASE_URL,
    ensure_api_server,
    get_content as api_get_content,
    get_customer_variables as api_get_customer_variables,
    get_settings as api_get_settings,
    get_tags as api_get_tags,
    login as api_login,
    delete_content as api_delete_content,
    delete_customer_variables as api_delete_customer_variables,
    delete_tags as api_delete_tags,
    save_content as api_save_content,
    save_customer_variables as api_save_customer_variables,
    save_tags as api_save_tags,
    update_content as api_update_content,
    upsert_setting,
)
from PySide6.QtCore import (
    QDateTime,
    QEasingCurve,
    QObject,
    Property,
    QPropertyAnimation,
    QThread,
    QTimer,
    Qt,
    QEvent,
    QPoint,
    QSize,
    QUrl,
    QUrlQuery,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap, QKeySequence, QGuiApplication, QClipboard, QTextCharFormat, QTextCursor, QTextFormat, QTextListFormat
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QComboBox,
    QFrame,
    QFormLayout,
    QFontComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QGraphicsOpacityEffect,
    QInputDialog,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QStyle,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QFileDialog,
    QColorDialog,
    QPlainTextEdit,
    QTextBrowser,
    QTextEdit,
    QDoubleSpinBox,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)
APP_TITLE = "EzySMTP"
DEFAULT_USERNAME = "admin"
DEFAULT_PASSWORD = "admin"
IS_MAC = sys.platform == "darwin"
IS_WINDOWS = sys.platform.startswith("win")

# Native macOS WebKit (same engine as Safari/Mail), embedded directly into
# a Qt widget for the HTML preview dialog — real, standards-compliant HTML
# rendering (flexbox/grid/gradients/tables) without bundling a second copy
# of Chromium into the app (see NativeWebPreviewWidget). WebKit.framework
# ships with every Mac, so this adds no install size, unlike QWebEngineView.
try:
    if IS_MAC:
        import objc
        from Cocoa import NSViewWidthSizable, NSViewHeightSizable
        from WebKit import WKWebView
        _NATIVE_WEBVIEW_AVAILABLE = True
    else:
        _NATIVE_WEBVIEW_AVAILABLE = False
except Exception:
    _NATIVE_WEBVIEW_AVAILABLE = False
MAX_BODY_TABS = 50
MAX_ATTACHMENT_TABS = 50
MAX_SUBJECTS = 100
LOCAL_CACHE_DIR = (
    Path.home() / "Library" / "Application Support" / APP_TITLE
    if IS_MAC
    else Path.home() / ".ezymailer"
)
LEGACY_LOCAL_CACHE_DIR = Path.home() / ".ezymailer"
LEGACY_LOCAL_CACHE_DB = LEGACY_LOCAL_CACHE_DIR / "local_drafts.sqlite3"
LOCAL_CACHE_DB = LOCAL_CACHE_DIR / "local_drafts.sqlite3"
LOCAL_ATTACHMENT_STATE_KEY = "attachment_content_state"
LOCAL_SUBJECT_STATE_KEY = "subject_content_state"
LOCAL_BODY_STATE_KEY = "body_content_state"
LOCAL_PENDING_EMAILS_STATE_KEY = "pending_emails_state"
LOCAL_TAG_STATE_KEY = "tag_state"
LOCAL_CUSTOMER_VARIABLES_TABLE = "customer_variables"
LOCAL_BROWSER_STATE_KEY = "browser_controls_state"
SENDER_LIMIT_MAX = 100000
LOCAL_SETTINGS_STATE_KEY = "sending_settings_state"
LOCAL_DATA_TAB_SETTINGS_KEY = "data_tab_settings_state"
ROLE_LOCAL_ONLY = Qt.UserRole + 10
ROLE_LOCAL_DRAFT_ID = Qt.UserRole + 11
BUILTIN_BROWSER_DIR_NAME = "playwright-browsers"
DEFAULT_BROWSER_DOWNLOAD_HOST = "https://cdn.playwright.dev"
DEPENDENCY_RELEASE_TAG = "dependencies-v5"
DEPENDENCY_RELEASE_BASE = (
    "https://github.com/fytripscloud-lab/EzyMailer/releases/download/"
    f"{DEPENDENCY_RELEASE_TAG}"
)
# Default pause between two emails from the same sender, in seconds.
DEFAULT_SEND_DELAY_SECONDS = 0.1
# Bumped when the default sending settings change, so settings saved under
# older defaults move to the new ones once (see _apply_sending_settings_payload).
SENDING_DEFAULTS_VERSION = 2
# Above normal, not High: several SMTP-rendering browsers at High would starve
# whatever else the person is doing on the machine.
WINDOWS_ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
_APP_NAP_ACTIVITY = None
# Headless attachment rendering (one Playwright driver per campaign lane)
# keeps its CDP connection for the lane's whole run instead of starting a
# driver per email. Playwright's sync objects are bound to the thread that
# made them, so the connection is thread-local and closed by that thread.
_LANE_PLAYWRIGHT = threading.local()


def _set_hidden_file_attribute(path: Path) -> None:
    """Best-effort: mark a credential file hidden from normal file browsing.

    A dot-prefixed name already hides it in Finder/most Linux file managers.
    On macOS this also sets the UF_HIDDEN flag for extra concealment in
    dialogs that show dotfiles; on Windows it sets the FILE_ATTRIBUTE_HIDDEN
    bit. Neither is a security boundary — just keeps these out of casual
    browsing, same as the rest of the app's local credential storage.
    """
    try:
        if IS_MAC:
            os.chflags(str(path), stat.UF_HIDDEN)
        elif IS_WINDOWS:
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)
    except Exception:
        pass


# Scratch space for everything a browser run leaves on disk: temporary
# (Incognito-mode) Chrome profiles, Chrome's own scoped_dir* files and
# Playwright's playwright-artifacts-* folders. It lives in the app's hidden
# data folder instead of the system temp dir, and anything in it no running
# browser is using is swept on start-up, before every new profile and on
# exit, so a force-quit never leaves folders behind for good.
BROWSER_TEMP_DIR = LOCAL_CACHE_DIR / "browser-temp"
BROWSER_TEMP_PROFILE_PREFIX = "profile-"
# Profiles this process created and has not removed yet. A sweep never
# touches these, even before Chrome has written its lock file into them.
_LIVE_BROWSER_PROFILE_DIRS: set[Path] = set()
_LIVE_BROWSER_PROFILE_LOCK = threading.Lock()
# The system temp dir as it was before _redirect_process_temp_dir, for
# sweeping profiles older builds created there.
_SYSTEM_TEMP_DIR = Path(tempfile.gettempdir())


def _redirect_process_temp_dir() -> None:
    """Point TMP/TEMP/TMPDIR at BROWSER_TEMP_DIR for this process.

    Chrome and the Playwright driver inherit the environment, so their
    scratch folders land in our folder too. Python's tempfile already
    cached the system temp dir at import, so the app's own attachment and
    preview temp files keep using (and cleaning) the system temp dir.
    """
    try:
        BROWSER_TEMP_DIR.mkdir(parents=True, exist_ok=True)
        _set_hidden_file_attribute(LOCAL_CACHE_DIR)
        _set_hidden_file_attribute(BROWSER_TEMP_DIR)
    except OSError:
        return
    for name in ("TMP", "TEMP", "TMPDIR"):
        os.environ[name] = str(BROWSER_TEMP_DIR)


def _close_lane_playwright() -> None:
    state = getattr(_LANE_PLAYWRIGHT, "state", None)
    _LANE_PLAYWRIGHT.state = None
    if state is None:
        return
    try:
        state["manager"].__exit__(None, None, None)
    except Exception:
        pass


@contextlib.contextmanager
def _thread_playwright():
    """Yield a Playwright instance usable on the calling thread.

    Only one sync Playwright can run per thread, so code that runs inside a
    campaign lane (attachment rendering) must reuse the lane's open one;
    starting another fails with "using Playwright Sync API inside the
    asyncio loop".
    """
    state = getattr(_LANE_PLAYWRIGHT, "state", None)
    if state is not None:
        yield state["playwright"]
        return
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        yield playwright



def _windows_process_tree(root_pid: int) -> list[int]:
    """The root process and all its descendants (Chrome's renderers, GPU...)."""
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return [root_pid]
    children: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    tree = [root_pid]
    index = 0
    while index < len(tree):
        tree.extend(pid for pid in children.get(tree[index], []) if pid not in tree)
        index += 1
    return tree


def _windows_boost_process(pid: int) -> None:
    """Above-normal priority and no Windows power throttling ("Efficiency mode").

    Windows 11 puts the processes of covered and minimized windows on EcoQoS,
    which runs them on slow cores at low clock speed. Opting the process out
    keeps a background Gmail tab sending at full speed.
    """
    import ctypes
    from ctypes import wintypes

    class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
        _fields_ = [
            ("Version", wintypes.ULONG),
            ("ControlMask", wintypes.ULONG),
            ("StateMask", wintypes.ULONG),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    # PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
    handle = kernel32.OpenProcess(0x0200 | 0x1000, False, pid)
    if not handle:
        return
    try:
        kernel32.SetPriorityClass(handle, WINDOWS_ABOVE_NORMAL_PRIORITY_CLASS)
        set_information = getattr(kernel32, "SetProcessInformation", None)
        if set_information is not None:
            # Control EXECUTION_SPEED and IGNORE_TIMER_RESOLUTION, both off.
            state = PROCESS_POWER_THROTTLING_STATE(1, 0x1 | 0x4, 0)
            set_information(handle, 4, ctypes.byref(state), ctypes.sizeof(state))  # ProcessPowerThrottling
    finally:
        kernel32.CloseHandle(handle)


def _boost_process_tree(root_pid: int) -> None:
    if not IS_WINDOWS:
        return
    try:
        for pid in _windows_process_tree(root_pid):
            _windows_boost_process(pid)
    except Exception:
        pass


def _keep_app_fully_active() -> None:
    """Stop the OS from throttling EzyMailer's own sending threads.

    macOS App Nap slows timers and threads of an app whose windows are
    hidden or covered; Windows does the same through power throttling.
    """
    global _APP_NAP_ACTIVITY
    if IS_WINDOWS:
        _boost_process_tree(os.getpid())
    elif IS_MAC and _APP_NAP_ACTIVITY is None:
        try:
            from Foundation import NSProcessInfo

            # NSActivityUserInitiatedAllowingIdleSystemSleep | NSActivityLatencyCritical
            options = 0x00EFFFFF | 0xFF00000000
            _APP_NAP_ACTIVITY = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
                options, "Sending email campaigns in the background"
            )
        except Exception:
            pass


def _runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _external_dependency_dir() -> Path:
    if getattr(sys, "frozen", False):
        # Installed macOS apps normally live in /Applications, which is not a
        # writable dependency/cache location for standard users.
        root = LOCAL_CACHE_DIR
    else:
        root = _runtime_root()
    return root / ".ezymailer" / "dependencies" / DEPENDENCY_RELEASE_TAG


def _external_dependency_asset() -> str:
    if IS_MAC and platform.machine().lower() in {"arm64", "aarch64"}:
        return "ezymailer-dependencies-macos-arm64.zip"
    if IS_WINDOWS:
        return "ezymailer-dependencies-windows-x64.zip"
    raise RuntimeError(f"No external dependency archive is available for {platform.system()} {platform.machine()}")


def _restore_runtime_permissions(root: Path) -> None:
    """Restore executable bits lost when the dependency ZIP is extracted."""
    if not root.exists():
        return
    executable_paths = [
        root / "playwright" / "driver" / "node",
        root / "playwright" / "driver" / "node.exe",
        root / "playwright" / "driver.sh",
    ]
    for path in executable_paths:
        if not path.is_file() or IS_WINDOWS:
            continue
        try:
            path.chmod(path.stat().st_mode | 0o111)
        except OSError:
            pass


_external_dll_directory_handles: list[object] = []
_external_dll_directories: set[str] = set()


def _configure_external_dll_search(root: Path) -> None:
    """Make extracted native dependency DLLs discoverable on Windows."""
    if not IS_WINDOWS:
        return
    for directory in (root, root / "PIL"):
        if not directory.is_dir():
            continue
        try:
            directory_text = str(directory.resolve())
            if directory_text in _external_dll_directories:
                continue
            handle = os.add_dll_directory(directory_text)
            _external_dll_directory_handles.append(handle)
            _external_dll_directories.add(directory_text)
        except (AttributeError, OSError):
            pass


def _extract_zip_member(archive, member, extraction_dir: Path) -> None:
    """Extract one zip entry, restoring Unix symlinks and exec bits.

    zipfile.extract() writes symlink entries as plain files containing the
    link-target text and ignores permission bits, which corrupts a macOS
    .app bundle (e.g. a Chromium framework's Versions/Current symlink, or
    the main executable losing +x) and breaks its code signature. Archives
    built with ditto store real Unix mode bits in external_attr, so recreate
    symlinks and restore permissions from there instead.
    """
    unix_mode = member.external_attr >> 16
    dest = extraction_dir / member.filename
    if not IS_WINDOWS and stat.S_ISLNK(unix_mode):
        dest.parent.mkdir(parents=True, exist_ok=True)
        link_target = archive.read(member).decode("utf-8")
        if dest.exists() or dest.is_symlink():
            dest.unlink()
        dest.symlink_to(link_target)
        return
    archive.extract(member, extraction_dir)
    if not IS_WINDOWS and unix_mode:
        try:
            dest.chmod(unix_mode & 0o777)
        except OSError:
            pass


def ensure_external_dependencies(progress: Callable[[str, str, int, int], None] | None = None) -> Path:
    """Download and extract the versioned GitHub dependency pack once."""
    # Normal builds now bundle every library used by campaign automation.
    # Keep the external archive only as backward compatibility for older or
    # deliberately slim builds.
    try:
        from PIL import Image as _dependency_pillow_image
        from docx import Document as _dependency_docx_document
        from openpyxl import Workbook as _dependency_openpyxl_workbook
        from playwright.sync_api import sync_playwright as _dependency_playwright
        from pptx import Presentation as _dependency_pptx_presentation
        from reportlab.pdfgen import canvas as _dependency_reportlab_canvas

        _ = (
            _dependency_pillow_image,
            _dependency_docx_document,
            _dependency_openpyxl_workbook,
            _dependency_playwright,
            _dependency_pptx_presentation,
            _dependency_reportlab_canvas,
        )
        if progress:
            progress("Dependencies already ready", "Campaign automation is available.", 100, 100)
        return _runtime_root()
    except ImportError:
        pass

    target = _external_dependency_dir()
    marker = target / ".ready"
    target.mkdir(parents=True, exist_ok=True)
    if marker.exists():
        _restore_runtime_permissions(target)
        _configure_external_dll_search(target)
        if str(target) not in sys.path:
            sys.path.append(str(target))
        return target

    asset_name = _external_dependency_asset()
    archive_path = target.with_suffix(".zip.part")
    url = f"{DEPENDENCY_RELEASE_BASE}/{asset_name}"
    if progress:
        progress("Downloading app dependencies", "Connecting to GitHub CDN • ETA calculating", 1, 100)
    request = urllib.request.Request(url, headers={"User-Agent": "EazyMailer"})
    try:
        tls_context = ssl.create_default_context(cafile=certifi.where())
        with urllib.request.urlopen(request, timeout=30, context=tls_context) as response, archive_path.open("wb") as output:
            total = int(response.headers.get("Content-Length") or 0)
            downloaded = 0
            started_at = time.monotonic()
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                downloaded += len(chunk)
                elapsed = max(time.monotonic() - started_at, 0.1)
                speed = downloaded / elapsed
                eta = (total - downloaded) / speed if total and speed > 0 else None
                if eta is None:
                    eta_text = "ETA calculating"
                else:
                    eta_text = f"ETA {int(eta // 60)}m {int(eta % 60):02d}s"
                percent = int(downloaded * 85 / total) if total else 5
                if progress:
                    progress(
                        "Downloading app dependencies",
                        f"{downloaded / 1048576:.0f} MB downloaded • {eta_text}",
                        max(1, min(85, percent)),
                        100,
                    )
    except Exception:
        archive_path.unlink(missing_ok=True)
        raise

    if progress:
        progress("Extracting app dependencies", "Automatically extracting the downloaded runtime", 90, 100)
    import zipfile

    extraction_dir = target.with_name(target.name + ".extracting")
    shutil.rmtree(extraction_dir, ignore_errors=True)
    extraction_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        total_members = max(1, len(members))
        for index, member in enumerate(members, start=1):
            _extract_zip_member(archive, member, extraction_dir)
            if progress and (index == 1 or index == total_members or index % 25 == 0):
                progress(
                    "Extracting app dependencies",
                    f"Extracted {index:,} of {total_members:,} files",
                    min(99, 90 + int(index * 9 / total_members)),
                    100,
                )
    if progress:
        progress("Finalizing app dependencies", "Completing the local runtime setup", 99, 100)
    shutil.rmtree(target, ignore_errors=True)
    extraction_dir.rename(target)
    _restore_runtime_permissions(target)
    _configure_external_dll_search(target)
    archive_path.unlink(missing_ok=True)
    packaged_browser = target / BUILTIN_BROWSER_DIR_NAME
    browser_cache = _browser_cache_dir()
    if packaged_browser.exists():
        if browser_cache.exists():
            shutil.rmtree(packaged_browser, ignore_errors=True)
        else:
            browser_cache.parent.mkdir(parents=True, exist_ok=True)
            packaged_browser.rename(browser_cache)
    marker = target / ".ready"
    marker.write_text(DEPENDENCY_RELEASE_TAG, encoding="utf-8")
    if str(target) not in sys.path:
        sys.path.append(str(target))
    if progress:
        progress("Dependencies ready", "The downloaded runtime is ready to use", 100, 100)
    return target


def _find_first_existing(paths: list[Path]) -> Path | None:
    for path in paths:
        if path.exists():
            return path
    return None


def _find_executable(root: Path, names: list[str]) -> Path | None:
    for name in names:
        direct = root / name
        if direct.exists():
            return direct
    if not root.exists():
        return None

    # Playwright's browser cache has a stable two-level layout. Avoid a full
    # recursive scan here because a completed Chromium cache is hundreds of
    # megabytes and can otherwise delay the post-login loader for minutes.
    version_roots = [root] if root.name.startswith("chromium-") else list(root.glob("chromium-*"))
    for version_root in version_roots:
        platform_roots = list(version_root.glob("chrome-*"))
        if not platform_roots:
            platform_roots = list(version_root.glob("chromium-*"))
        for platform_root in platform_roots:
            mac_app = platform_root / "Google Chrome for Testing.app" / "Contents" / "MacOS" / "Google Chrome for Testing"
            if mac_app.exists():
                return mac_app
            for name in names:
                candidate = platform_root / name
                if candidate.exists():
                    return candidate
    return None


def _browser_cache_dir() -> Path:
    override = os.getenv("EZYM_MAILER_BROWSER_CACHE_DIR", "").strip()
    if override:
        return Path(override).expanduser()

    # Use one deterministic cache beside the portable build. Do not inspect
    # legacy or system caches; this makes first-run behavior predictable.
    if getattr(sys, "frozen", False):
        return LOCAL_CACHE_DIR / BUILTIN_BROWSER_DIR_NAME
    return _runtime_root() / ".ezymailer" / BUILTIN_BROWSER_DIR_NAME


def _bundled_browser_dir() -> Path | None:
    """Locate Chromium embedded by PyInstaller on macOS or Windows."""
    if not getattr(sys, "frozen", False):
        return None

    executable_dir = Path(sys.executable).resolve().parent
    bundle_root = Path(getattr(sys, "_MEIPASS", executable_dir)).resolve()
    candidates = [
        bundle_root / BUILTIN_BROWSER_DIR_NAME,
        executable_dir / BUILTIN_BROWSER_DIR_NAME,
        executable_dir.parent / "Resources" / BUILTIN_BROWSER_DIR_NAME,
        executable_dir.parent / "Frameworks" / BUILTIN_BROWSER_DIR_NAME,
    ]
    for candidate in candidates:
        if _cached_browser_binary(candidate) is not None:
            return candidate
    return None


def _cached_browser_binary(root: Path) -> Path | None:
    """Resolve only the expected Playwright Chromium layout."""
    for version_root in sorted(root.glob("chromium-*")):
        direct_paths = [
            version_root / "chrome-mac-arm64" / "Google Chrome for Testing.app" / "Contents" / "MacOS" / "Google Chrome for Testing",
            version_root / "chrome-win64" / "chrome.exe",
            version_root / "chrome-win" / "chrome.exe",
            version_root / "chrome-linux64" / "chrome",
            version_root / "chrome-linux" / "chrome",
        ]
        for candidate in direct_paths:
            if candidate.exists():
                return candidate
    return None


def _installed_browser_binary() -> Path | None:
    """Return an installed fallback browser, preferring Chromium."""
    candidates: list[Path] = []
    if IS_MAC:
        for app_root in (Path("/Applications"), Path.home() / "Applications"):
            candidates.extend(
                [
                    app_root / "Chromium.app/Contents/MacOS/Chromium",
                    app_root / "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                    app_root / "Google Chrome.app/Contents/MacOS/Google Chrome",
                ]
            )
    elif IS_WINDOWS:
        local_app_data = Path(os.getenv("LOCALAPPDATA", ""))
        program_files = Path(os.getenv("ProgramFiles", "C:/Program Files"))
        program_files_x86 = Path(os.getenv("ProgramFiles(x86)", "C:/Program Files (x86)"))
        candidates.extend(
            [
                program_files / "Microsoft/Edge/Application/msedge.exe",
                program_files_x86 / "Microsoft/Edge/Application/msedge.exe",
                local_app_data / "Microsoft/Edge/Application/msedge.exe",
                program_files / "Google/Chrome/Application/chrome.exe",
                program_files_x86 / "Google/Chrome/Application/chrome.exe",
                local_app_data / "Google/Chrome/Application/chrome.exe",
            ]
        )
    else:
        candidates.extend(
            [
                Path("/usr/bin/microsoft-edge"),
                Path("/usr/bin/microsoft-edge-stable"),
                Path("/usr/bin/google-chrome"),
                Path("/usr/bin/google-chrome-stable"),
                Path("/usr/bin/chromium"),
            ]
        )
    return _find_first_existing(candidates)


def _browser_product_name(binary: Path) -> str:
    """Return the user-facing browser name for a selected executable."""
    normalized = str(binary).lower().replace("\\", "/")
    if "playwright-browsers" in normalized or "chromium-" in normalized or "chrome for testing" in normalized:
        return "Chromium"
    if "microsoft edge" in normalized or normalized.endswith("/msedge.exe") or "microsoft-edge" in normalized:
        return "Microsoft Edge"
    if "google chrome" in normalized or normalized.endswith("/chrome.exe") or "google-chrome" in normalized:
        return "Google Chrome"
    return "Chromium"


def _browser_private_flag(browser_name: str) -> str:
    """Use the private-window switch supported by the selected browser."""
    return "--inprivate" if browser_name == "Microsoft Edge" else "--incognito"


class BrowserBootstrapWorker(QObject):
    progress = Signal(str, str, int, int)
    finished = Signal(bool, str)

    def __init__(self, browser_cache_dir: Path, parent=None):
        super().__init__(parent)
        self._browser_cache_dir = browser_cache_dir
        self.latest_progress: tuple[str, str, int, int] | None = None
        self.result: tuple[bool, str] | None = None
        self._state_lock = threading.Lock()

    def _report(self, title: str, subtitle: str, value: int, total: int) -> None:
        with self._state_lock:
            self.latest_progress = (title, subtitle, value, total)

    def _finish(self, success: bool, message: str) -> None:
        with self._state_lock:
            self.result = (success, message)

    def run(self) -> None:
        try:
            self._report(
                "The app is building",
                "Checking the local browser cache.",
                10,
                100,
            )
            self._browser_cache_dir.mkdir(parents=True, exist_ok=True)
            ensure_external_dependencies(self._report)
            bundled_browser_dir = _bundled_browser_dir()
            if bundled_browser_dir is not None:
                self._report(
                    "Browser ready",
                    "Using Chromium included with EzySMTP.",
                    100,
                    100,
                )
                self._finish(True, "Bundled Chromium runtime ready.")
                return
            existing_browser = _cached_browser_binary(self._browser_cache_dir)
            if existing_browser is not None:
                self._report(
                    "Browser ready",
                    "Using the app-managed Chromium runtime for browser sessions.",
                    100,
                    100,
                )
                self._finish(True, "Browser runtime already configured.")
                return

            # Move visibly into the download phase before Playwright resolves
            # its driver, so a slow CDN/driver startup cannot look hung.
            self._report(
                "Downloading Chromium",
                "Connecting to the Chromium CDN • ETA calculating",
                15,
                100,
            )
            from playwright._impl._driver import compute_driver_executable, get_driver_env

            driver_executable, driver_cli = compute_driver_executable()
            self._report(
                "The app is building",
                "Additional files are downloading from the CDN.",
                2,
                100,
            )
            env = os.environ.copy()
            env.update(get_driver_env())
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(self._browser_cache_dir)
            # Keep the first-run browser download on the official Playwright
            # Chromium CDN instead of relying on an installed system browser.
            env["PLAYWRIGHT_DOWNLOAD_HOST"] = os.getenv(
                "EZYM_MAILER_BROWSER_DOWNLOAD_HOST",
                DEFAULT_BROWSER_DOWNLOAD_HOST,
            )
            process = subprocess.Popen(
                [driver_executable, driver_cli, "install", "chromium"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            started_at = time.monotonic()
            expected_bytes = 360 * 1024 * 1024
            while process.poll() is None:
                downloaded_bytes = 0
                try:
                    for file_path in self._browser_cache_dir.rglob("*"):
                        if file_path.is_file():
                            downloaded_bytes += file_path.stat().st_size
                except OSError:
                    pass

                elapsed = max(time.monotonic() - started_at, 0.1)
                speed = downloaded_bytes / elapsed
                remaining = max(expected_bytes - downloaded_bytes, 0)
                eta = remaining / speed if speed > 0 else None
                if eta is None:
                    eta_text = "calculating ETA"
                else:
                    eta_text = f"ETA {int(eta // 60)}m {int(eta % 60):02d}s"
                # Progress reflects the measured bytes, not a synthetic 20%
                # offset. Keep a small visible value while the first chunk is
                # being established.
                progress = min(98, max(2, int((downloaded_bytes / expected_bytes) * 98)))
                downloaded_mb = downloaded_bytes / (1024 * 1024)
                self._report(
                    "Downloading Chromium",
                    f"{downloaded_mb:.0f} MB downloaded • {eta_text}",
                    progress,
                    100,
                )
                time.sleep(0.5)

            if process.returncode != 0:
                raise RuntimeError("Playwright could not download Chromium.")
            if _cached_browser_binary(self._browser_cache_dir) is None:
                raise RuntimeError("The Chromium download completed without a usable browser executable.")
            self._report(
                "The app is building",
                "Automatically configuring the downloaded files.",
                90,
                100,
            )
            self._report(
                "Browser ready",
                "The workspace is ready to use.",
                100,
                100,
            )
            self._finish(True, "Browser runtime configured.")
        except Exception as exc:
            self._finish(False, str(exc))


def _scaled_int(value: float, scale: float, minimum: int = 1) -> int:
    return max(minimum, int(round(value * scale)))


def _compute_layout_scale(screen) -> float:
    if screen is None:
        return 1.00

    geometry = screen.availableGeometry()
    width_boost = max(0.0, (geometry.width() - 1280.0) / 8000.0)
    height_boost = max(0.0, (geometry.height() - 768.0) / 8000.0)
    scale = 1.0 + min(0.06, width_boost + height_boost)
    return max(1.0, min(1.06, scale))


def _compute_text_scale(screen) -> float:
    if screen is None:
        return 0.92 if IS_WINDOWS else 1.28

    geometry = screen.availableGeometry()
    width_boost = max(0.0, (geometry.width() - 1280.0) / 2200.0)
    height_boost = max(0.0, (geometry.height() - 768.0) / 2600.0)
    # Keep Windows compact, but readable on standard laptop displays.
    base = 1.04 if IS_WINDOWS else 1.28
    ceiling = 1.12 if IS_WINDOWS else 1.40
    scale = base + min(0.12, (width_boost + height_boost) * 0.8)
    return max(base, min(ceiling, scale))


def _device_fingerprint() -> str:
    node = uuid.getnode()
    hostname = socket.gethostname()
    machine = platform.machine()
    system = platform.system()
    raw = f"{node:x}|{hostname}|{machine}|{system}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _device_name() -> str:
    return f"{platform.system()} {platform.release()} ({socket.gethostname()})"


def _is_subject_content_row(row: dict[str, object]) -> bool:
    if not isinstance(row, dict):
        return False
    if bool(row.get("local_only")) and str(row.get("content_type") or "") == "subject":
        return True
    content_type = str(row.get("content_type") or "")
    details = row.get("details_json")
    kind = ""
    if isinstance(details, str):
        try:
            parsed = json.loads(details)
            if isinstance(parsed, dict):
                kind = str(parsed.get("kind") or "")
        except Exception:
            kind = ""
    elif isinstance(details, dict):
        kind = str(details.get("kind") or "")
    return content_type in {"subject", "subject-draft"} or kind in {"subject", "subject-draft"}


def _subject_rows_from_content(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    subject_rows: list[dict[str, object]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if not _is_subject_content_row(row):
            continue
        subject = str(row.get("subject") or "").strip()
        if not subject:
            continue
        subject_rows.append(row)
    return subject_rows


def _subject_count_text(count: int) -> str:
    return f"{count}/{MAX_SUBJECTS} subjects"


def _ensure_local_cache_db() -> None:
    LOCAL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(LOCAL_CACHE_DIR, 0o700)
    except Exception:
        pass
    if not LOCAL_CACHE_DB.exists() and LEGACY_LOCAL_CACHE_DB.exists():
        try:
            shutil.copy2(LEGACY_LOCAL_CACHE_DB, LOCAL_CACHE_DB)
        except Exception:
            pass
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ui_state (
                state_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tag_state (
                state_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS customer_variables (
                email TEXT NOT NULL,
                variables_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (email)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS browser_sessions (
                session_id TEXT PRIMARY KEY,
                username TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                browser_name TEXT NOT NULL,
                browser_mode TEXT NOT NULL,
                status TEXT NOT NULL,
                browser_pid INTEGER NULL,
                launch_preset TEXT NOT NULL DEFAULT 'Default',
                details_json TEXT NOT NULL DEFAULT '{}',
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                closed_at TEXT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS draft_content (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content_type TEXT NOT NULL,
                title TEXT NOT NULL,
                subject TEXT NOT NULL DEFAULT '',
                body_text TEXT NOT NULL DEFAULT '',
                body_html TEXT NOT NULL DEFAULT '',
                details_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS attachment_state (
                state_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.commit()
    finally:
        connection.close()
    try:
        os.chmod(LOCAL_CACHE_DB, 0o600)
    except Exception:
        pass


def _save_local_draft(
    content_type: str,
    title: str,
    subject: str = "",
    body_text: str = "",
    body_html: str = "",
    details: dict[str, object] | None = None,
) -> int:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            INSERT INTO draft_content (content_type, title, subject, body_text, body_html, details_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (
                content_type,
                title,
                subject,
                body_text,
                body_html,
                json.dumps(details or {}, ensure_ascii=False),
            ),
        )
        connection.commit()
        return int(cursor.lastrowid or 0)
    finally:
        connection.close()


def _update_local_draft(
    draft_id: int,
    content_type: str,
    title: str,
    subject: str = "",
    body_text: str = "",
    body_html: str = "",
    details: dict[str, object] | None = None,
) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            UPDATE draft_content
            SET content_type = ?,
                title = ?,
                subject = ?,
                body_text = ?,
                body_html = ?,
                details_json = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                content_type,
                title,
                subject,
                body_text,
                body_html,
                json.dumps(details or {}, ensure_ascii=False),
                draft_id,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _delete_local_draft(draft_id: int) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute("DELETE FROM draft_content WHERE id = ?", (draft_id,))
        connection.commit()
    finally:
        connection.close()


def _delete_local_drafts(content_type: str | None = None) -> int:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        cursor = connection.cursor()
        if content_type:
            cursor.execute("DELETE FROM draft_content WHERE content_type = ?", (content_type,))
        else:
            cursor.execute("DELETE FROM draft_content")
        connection.commit()
        return int(cursor.rowcount or 0)
    finally:
        connection.close()


def _list_local_drafts(content_type: str | None = None) -> list[dict[str, object]]:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.cursor()
        if content_type:
            cursor.execute(
                """
                SELECT id, content_type, title, subject, body_text, body_html, details_json, created_at, updated_at
                FROM draft_content
                WHERE content_type = ?
                ORDER BY id ASC
                """,
                (content_type,),
            )
        else:
            cursor.execute(
                """
                SELECT id, content_type, title, subject, body_text, body_html, details_json, created_at, updated_at
                FROM draft_content
                ORDER BY id ASC
                """
            )
        rows = cursor.fetchall() or []
        payload: list[dict[str, object]] = []
        for row in rows:
            payload.append(
                {
                    "id": int(row["id"]),
                    "content_type": str(row["content_type"]),
                    "title": str(row["title"]),
                    "subject": str(row["subject"]),
                    "body_text": str(row["body_text"]),
                    "body_html": str(row["body_html"]),
                    "details_json": row["details_json"],
                    "created_at": str(row["created_at"]),
                    "updated_at": str(row["updated_at"]),
                    "local_only": True,
                }
            )
        return payload
    finally:
        connection.close()


def _upsert_attachment_state(payload: dict[str, object]) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            INSERT INTO attachment_state (state_key, payload_json, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(state_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (LOCAL_ATTACHMENT_STATE_KEY, json.dumps(payload, ensure_ascii=False)),
        )
        connection.commit()
    finally:
        connection.close()


def _load_attachment_state() -> dict[str, object]:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT payload_json
            FROM attachment_state
            WHERE state_key = ?
            """,
            (LOCAL_ATTACHMENT_STATE_KEY,),
        )
        row = cursor.fetchone()
        if not row:
            return {}
        raw_payload = row["payload_json"]
        if not raw_payload:
            return {}
        try:
            payload = json.loads(str(raw_payload))
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}
    finally:
        connection.close()


def _delete_attachment_state() -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            "DELETE FROM attachment_state WHERE state_key = ?",
            (LOCAL_ATTACHMENT_STATE_KEY,),
        )
        connection.commit()
    finally:
        connection.close()


def _upsert_ui_state(state_key: str, payload: dict[str, object]) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ui_state (
                state_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            INSERT INTO ui_state (state_key, payload_json, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(state_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (state_key, json.dumps(payload, ensure_ascii=False)),
        )
        connection.commit()
    finally:
        connection.close()


def _load_ui_state(state_key: str) -> dict[str, object]:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ui_state (
                state_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT payload_json
            FROM ui_state
            WHERE state_key = ?
            """,
            (state_key,),
        )
        row = cursor.fetchone()
        if not row:
            return {}
        raw_payload = str(row["payload_json"] or "")
        if not raw_payload:
            return {}
        try:
            payload = json.loads(raw_payload)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}
    finally:
        connection.close()


def _delete_ui_state(state_key: str) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ui_state (
                state_key TEXT PRIMARY KEY,
                payload_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute("DELETE FROM ui_state WHERE state_key = ?", (state_key,))
        connection.commit()
    finally:
        connection.close()


def _upsert_tag_state(payload: dict[str, object], state_key: str = LOCAL_TAG_STATE_KEY) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            INSERT INTO tag_state (state_key, payload_json, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(state_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (state_key, json.dumps(payload, ensure_ascii=False)),
        )
        connection.commit()
    finally:
        connection.close()


def _load_tag_state(state_key: str = LOCAL_TAG_STATE_KEY) -> dict[str, object]:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT payload_json
            FROM tag_state
            WHERE state_key = ?
            """,
            (state_key,),
        )
        row = cursor.fetchone()
        if not row:
            return {}
        raw_payload = str(row["payload_json"] or "")
        if not raw_payload:
            return {}
        try:
            payload = json.loads(raw_payload)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}
    finally:
        connection.close()


def _delete_tag_state(state_key: str = LOCAL_TAG_STATE_KEY) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute("DELETE FROM tag_state WHERE state_key = ?", (state_key,))
        connection.commit()
    finally:
        connection.close()


def _upsert_customer_variables(email: str, variables: dict[str, object]) -> None:
    _ensure_local_cache_db()
    email_key = (email or "").strip().lower()
    if not email_key:
        return
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            INSERT INTO customer_variables (email, variables_json, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(email) DO UPDATE SET
                variables_json = excluded.variables_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (email_key, json.dumps(variables or {}, ensure_ascii=False)),
        )
        connection.commit()
    finally:
        connection.close()


def _load_customer_variables(email: str) -> dict[str, object]:
    _ensure_local_cache_db()
    email_key = (email or "").strip().lower()
    if not email_key:
        return {}
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT variables_json
            FROM customer_variables
            WHERE email = ?
            """,
            (email_key,),
        )
        row = cursor.fetchone()
        if not row:
            return {}
        raw_payload = str(row["variables_json"] or "")
        if not raw_payload:
            return {}
        try:
            payload = json.loads(raw_payload)
            return payload if isinstance(payload, dict) else {}
        except Exception:
            return {}
    finally:
        connection.close()


def _load_all_customer_variables() -> dict[str, dict[str, object]]:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.cursor()
        cursor.execute(
            """
            SELECT email, variables_json
            FROM customer_variables
            ORDER BY email ASC
            """
        )
        rows = cursor.fetchall() or []
        result: dict[str, dict[str, object]] = {}
        for row in rows:
            email = str(row["email"] or "").strip().lower()
            if not email:
                continue
            raw_payload = str(row["variables_json"] or "")
            payload: dict[str, object] = {}
            if raw_payload:
                try:
                    decoded = json.loads(raw_payload)
                    if isinstance(decoded, dict):
                        payload = decoded
                except Exception:
                    payload = {}
            result[email] = payload
        return result
    finally:
        connection.close()


def _delete_customer_variables(email: str | None = None) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        if email:
            connection.execute("DELETE FROM customer_variables WHERE email = ?", ((email or "").strip().lower(),))
        else:
            connection.execute("DELETE FROM customer_variables")
        connection.commit()
    finally:
        connection.close()


def _upsert_local_browser_session(
    username: str,
    session_id: str,
    title: str,
    browser_name: str,
    browser_mode: str,
    status: str,
    browser_pid: int | None = None,
    launch_preset: str = "Default",
    details: dict[str, object] | None = None,
) -> None:
    _ensure_local_cache_db()
    connection = sqlite3.connect(LOCAL_CACHE_DB)
    try:
        connection.execute(
            """
            INSERT INTO browser_sessions (
                session_id, username, title, browser_name, browser_mode, status,
                browser_pid, launch_preset, details_json, started_at, updated_at, closed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
                    CASE WHEN ? IN ('Closed', 'Stopped') THEN CURRENT_TIMESTAMP ELSE NULL END)
            ON CONFLICT(session_id) DO UPDATE SET
                username = excluded.username,
                title = excluded.title,
                browser_name = excluded.browser_name,
                browser_mode = excluded.browser_mode,
                status = excluded.status,
                browser_pid = excluded.browser_pid,
                launch_preset = excluded.launch_preset,
                details_json = excluded.details_json,
                updated_at = CURRENT_TIMESTAMP,
                closed_at = CASE
                    WHEN excluded.status IN ('Closed', 'Stopped') THEN CURRENT_TIMESTAMP
                    ELSE browser_sessions.closed_at
                END
            """,
            (
                username,
                session_id,
                title,
                browser_name,
                browser_mode,
                status,
                browser_pid,
                launch_preset,
                json.dumps(details or {}, ensure_ascii=False),
                status,
            ),
        )
        connection.commit()
    finally:
        connection.close()


def _is_local_draft_item(item: QTableWidgetItem | QListWidgetItem | None) -> bool:
    if item is None:
        return False
    return bool(item.data(ROLE_LOCAL_ONLY))


def _local_draft_id_from_item(item: QTableWidgetItem | QListWidgetItem | None) -> int | None:
    if item is None:
        return None
    value = item.data(ROLE_LOCAL_DRAFT_ID)
    return int(value) if value else None


@dataclass
class AppState:
    username: str = ""
    role: str = ""
    logged_in: bool = False
    auth_token: str = ""
    browser_mode: str = "Incognito"
    email_provider: str = "Gmail"
    sending_mode: str = "Manual"
    api_json_paths: list[str] = field(default_factory=list)
    smtp_host: str = smtp_sender.DEFAULT_HOST
    smtp_port: int = smtp_sender.DEFAULT_PORT
    smtp_security: str = "Auto"
    # [{"email", "password", "sender_name"}] — stays on this machine only.
    smtp_credentials: list[dict[str, object]] = field(default_factory=list)
    smtp_sender_name_mode: str = "Auto"
    smtp_sender_name_custom: str = ""
    smtp_test_email: str = ""
    api_sender_name_mode: str = "Google account name"
    api_sender_name_custom: str = ""
    # Fixed "Auto" sender name per Gmail API account (keyed by lower-case email).
    api_sender_names: dict[str, str] = field(default_factory=dict)
    window_count: int = 1
    tab_count: int = 1
    launch_preset: str = "Default"
    active_sessions: list[str] = field(default_factory=list)
    activity_log: list[str] = field(default_factory=list)
    pending_recipients: list[str] = field(default_factory=list)
    pending_emails_validated: bool = False
    custom_tag_1: str = ""
    custom_tag_2: str = ""
    tag_samples: dict[str, str] = field(default_factory=dict)
    body_mode: str = "Normal Message"
    subject_text: str = ""
    plain_body_text: str = ""
    html_message_text: str = ""
    html_template_text: str = ""
    ai_provider: str = "ChatGPT"
    ai_api_key: str = ""
    ai_model: str = ""
    ai_connected: bool = False
    sender_limit: int = 300
    delay_from: float = DEFAULT_SEND_DELAY_SECONDS
    delay_to: float = DEFAULT_SEND_DELAY_SECONDS
    retry_count: int = 3
    retry_enabled: bool = True
    automatic_no_delay: bool = False
    delay_type: str = "Fixed"
    email_send_order: str = "Sequential"
    window_send_mode: str = "Parallel"
    fast_compose: bool = True
    ai_available_models: list[str] = field(default_factory=list)
    auto_delete_sent_emails: bool = True


class SmtpAccountHandle:
    """One SMTP credential, used as its own sending lane (no browser tab)."""

    session_id: str
    title: str
    account_email: str
    password: str = field(default="", repr=False)
    mode: str = "SMTP"
    browser_name: str = "SMTP"
    # idle → (queued →) running → done. Stop on the row only pauses a
    # running lane; a paused lane holds no recipients, so others keep going.
    lane_state: str = "idle"
    paused: bool = False
    lane_taken: int = 0
    tab_count: int = 1
    send_completed: int = 0
    send_total: int = 0
    fast_compose_sends: int = 0
    sender_name: str = ""
    # Set when the server makes this lane unusable (bad login, daily limit).
    halt_reason: str = ""
    halt_status: str = ""
    # (time, recipient, message) for every failed attempt in this campaign.
    errors: list[tuple[str, str, str]] = field(default_factory=list, repr=False)
    send_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    connection: object | None = field(default=None, repr=False)

    @property
    def status(self) -> str:
        if self.halt_reason:
            return self.halt_status or "Error"
        if self.lane_state == "running":
            return "Stopped" if self.paused else "Sending"
        return {"queued": "Queued", "done": "Done"}.get(self.lane_state, "Ready")

    def is_alive(self) -> bool:
        return True


class SmtpRecipientQueue:
    """Recipients shared by every SMTP lane of one campaign; lanes pull one at a time."""

    def __init__(self, recipients: list[str]):
        self._items = list(reversed(recipients))
        self._lock = threading.Lock()

    def pop(self) -> str | None:
        with self._lock:
            return self._items.pop() if self._items else None

    def push(self, recipient: str) -> None:
        """Return a recipient to the front of the queue."""
        with self._lock:
            self._items.append(recipient)

    def remaining(self) -> int:
        with self._lock:
            return len(self._items)


class AIValidationWorker(QObject):
    finished = Signal(str, list)
    failed = Signal(str)

    def __init__(self, provider: str, api_key: str):
        super().__init__()
        self.provider = provider
        self.api_key = api_key

    def run(self) -> None:
        try:
            models = self._fetch_models()
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.finished.emit(self.provider, models)

    def _fetch_models(self) -> list[str]:
        provider = self.provider
        context = self._ssl_context()
        if provider == "Claude":
            request = urllib.request.Request(
                "https://api.anthropic.com/v1/models",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "accept": "application/json",
                },
                method="GET",
            )
        elif provider == "DeepSeek":
            request = urllib.request.Request(
                "https://api.deepseek.com/models",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "accept": "application/json",
                },
                method="GET",
            )
        else:
            request = urllib.request.Request(
                "https://api.openai.com/v1/models",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "accept": "application/json",
                },
                method="GET",
            )

        with urllib.request.urlopen(request, timeout=20, context=context) as response:
            payload = json.loads(response.read().decode("utf-8"))

        return self._extract_model_ids(payload)

    def _ssl_context(self) -> ssl.SSLContext:
        try:
            import certifi

            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            return ssl.create_default_context()

    def _extract_model_ids(self, payload) -> list[str]:
        models: list[str] = []
        if isinstance(payload, dict):
            entries = payload.get("data") or payload.get("models") or []
        elif isinstance(payload, list):
            entries = payload
        else:
            entries = []

        for item in entries:
            if isinstance(item, dict):
                model_id = item.get("id") or item.get("name") or item.get("model")
                if model_id:
                    models.append(str(model_id))

        unique_models = list(dict.fromkeys(models))
        if not unique_models:
            raise ValueError("No models were returned by the provider.")
        return unique_models


_AI_DESIGN_SYSTEM_PROMPT = (
    "You are an expert HTML designer embedded in a desktop email tool. You will be "
    "given an existing HTML document and a description of the design changes the "
    "user wants. Rewrite the HTML to apply ONLY the requested changes, keeping "
    "everything else - text content, structure, merge-field placeholders such as "
    "{{tag}}, and any styling not related to the request - exactly as it was. "
    "Reply with the complete, valid HTML document and nothing else: no explanations, "
    "no markdown code fences, no commentary before or after the HTML."
)


def _strip_markdown_code_fence(text: str) -> str:
    """Best-effort removal of a ```html ... ``` wrapper some models add anyway."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


class AIDesignWorker:
    """Asks the connected AI provider to redesign a block of HTML on request.

    Mirrors AIValidationWorker's direct urllib calls (no SDK dependency) but
    hits each provider's chat/completion endpoint instead of its models list.
    """

    def __init__(self, provider: str, api_key: str, model: str):
        self.provider = provider
        self.api_key = api_key
        self.model = model

    def _ssl_context(self) -> ssl.SSLContext:
        try:
            import certifi

            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            return ssl.create_default_context()

    def request_redesign(self, html: str, instructions: str) -> str:
        context = self._ssl_context()
        user_message = f"Current HTML:\n{html}\n\nRequested changes:\n{instructions.strip()}"

        if self.provider == "Claude":
            payload = json.dumps(
                {
                    "model": self.model or "claude-sonnet-5",
                    "max_tokens": 8192,
                    "system": _AI_DESIGN_SYSTEM_PROMPT,
                    "messages": [{"role": "user", "content": user_message}],
                }
            ).encode("utf-8")
            request = urllib.request.Request(
                "https://api.anthropic.com/v1/messages",
                data=payload,
                method="POST",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
            )
        else:
            url = (
                "https://api.deepseek.com/chat/completions"
                if self.provider == "DeepSeek"
                else "https://api.openai.com/v1/chat/completions"
            )
            payload = json.dumps(
                {
                    "model": self.model or ("deepseek-chat" if self.provider == "DeepSeek" else "gpt-4o"),
                    "messages": [
                        {"role": "system", "content": _AI_DESIGN_SYSTEM_PROMPT},
                        {"role": "user", "content": user_message},
                    ],
                    "temperature": 0.4,
                }
            ).encode("utf-8")
            request = urllib.request.Request(
                url,
                data=payload,
                method="POST",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "content-type": "application/json",
                },
            )

        try:
            with urllib.request.urlopen(request, timeout=90, context=context) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"AI design request failed ({exc.code}): {detail}") from exc

        if self.provider == "Claude":
            blocks = result.get("content") or []
            text = "".join(block.get("text", "") for block in blocks if isinstance(block, dict))
        else:
            choices = result.get("choices") or []
            text = choices[0]["message"]["content"] if choices else ""

        html_out = _strip_markdown_code_fence(text)
        if not html_out.strip():
            raise RuntimeError("The AI did not return any HTML.")
        return html_out


class CampaignBrowserClosedError(RuntimeError):
    """Raised when a campaign's browser window is no longer available."""


class CampaignSendWorker(QObject):
    log = Signal(str)
    email_sent = Signal(str, str)
    progress = Signal(str, str, int, int)
    finished = Signal(str, str, bool, int, int, str)

    def __init__(
        self,
        session: BrowserSessionHandle | BrowserTabHandle,
        tasks: list[dict[str, str]] | None,
        pause_event: threading.Event,
        cancel_event: threading.Event,
        send_callback: Callable[..., None],
        *,
        recipient_queue_path: Path | None = None,
        task_factory: Callable[[str], dict[str, str]] | None = None,
        task_total: int | None = None,
        window_label: str,
        delay_mode: str,
        delay_from: float,
        delay_to: float,
        retry_count: int,
        retry_enabled: bool,
        convert_enabled: bool,
        attachment_formats: list[str],
        file_name_mode: str,
        window_send_mode: str,
        automatic_no_delay: bool = True,
        cleanup_callback: Callable[[BrowserSessionHandle | BrowserTabHandle], None] | None = None,
        draft_recovery: Callable[..., list[str]] | None = None,
    ):
        super().__init__()
        self.session = session
        # Gmail browser lanes: sends a failed recipient's draft, if Gmail kept
        # one, once the lane's share is done. Returns the recipients it sent.
        self.draft_recovery = draft_recovery
        self._draft_candidates: list[tuple[str, str]] = []
        self.tasks = list(tasks or [])
        self.recipient_queue_path = recipient_queue_path
        self.task_factory = task_factory
        self.task_total = max(0, int(task_total if task_total is not None else len(self.tasks)))
        self.pause_event = pause_event
        self.cancel_event = cancel_event
        self.send_callback = send_callback
        self.window_label = window_label
        self.delay_mode = delay_mode
        self.delay_from = max(0.0, float(delay_from))
        self.delay_to = max(self.delay_from, float(delay_to))
        self.retry_count = max(0, int(retry_count))
        self.retry_enabled = bool(retry_enabled)
        self.automatic_no_delay = bool(automatic_no_delay)
        self.convert_enabled = bool(convert_enabled)
        self.attachment_formats = list(attachment_formats)
        self.file_name_mode = file_name_mode
        self.window_send_mode = window_send_mode
        self.cleanup_callback = cleanup_callback

    def _timestamp(self) -> str:
        return QDateTime.currentDateTime().toString("hh:mm:ss")

    def _wait_for_resume(self) -> bool:
        while not self.cancel_event.is_set():
            if self.pause_event.is_set():
                return True
            time.sleep(0.1)
        return False

    def _sleep_with_controls(self, seconds: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(seconds))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if self.cancel_event.is_set():
                return False
            if not self._wait_for_resume():
                return False
            time.sleep(min(0.05, remaining))
        return not self.cancel_event.is_set()

    def _delay_seconds(self) -> float:
        if self.delay_mode == "Fixed":
            return self.delay_from
        if self.delay_mode == "Human-like pattern":
            base = random.uniform(self.delay_from, self.delay_to)
            return max(self.delay_from, min(self.delay_to, base * random.uniform(0.75, 1.15)))
        return random.uniform(self.delay_from, self.delay_to)

    def _return_unsent(self, recipient: str) -> None:
        """Hand back a recipient this lane could not send (see QueueLaneWorker)."""

    def _recover_drafts(self) -> int:
        """Send drafts Gmail kept for this lane's failed recipients; return how many."""
        if self.draft_recovery is None or not self._draft_candidates or self.cancel_event.is_set():
            return 0
        self.log.emit(
            f"[{self._timestamp()}] {self.window_label} checking Drafts for "
            f"{len(self._draft_candidates)} unsent email(s)"
        )
        try:
            recovered = self.draft_recovery(self.session, list(self._draft_candidates))
        except Exception as exc:
            self.log.emit(f"[{self._timestamp()}] {self.window_label} could not check Drafts: {exc}")
            return 0
        subjects = dict(self._draft_candidates)
        for recipient in recovered:
            self.log.emit(f"[{self._timestamp()}] {self.window_label} sent {recipient} (from Drafts)")
            self.email_sent.emit(recipient, subjects.get(recipient, ""))
        still_unsent = len(self._draft_candidates) - len(recovered)
        self.log.emit(
            f"[{self._timestamp()}] {self.window_label} sent {len(recovered)} email(s) from Drafts"
            + (f"; {still_unsent} still not sent" if still_unsent else "")
        )
        return len(recovered)

    def _iter_tasks(self):
        if self.recipient_queue_path is None:
            yield from self.tasks
            return
        if self.task_factory is None:
            raise RuntimeError("Campaign recipient queue has no task factory.")
        with self.recipient_queue_path.open("r", encoding="utf-8") as queue_file:
            for raw_recipient in queue_file:
                recipient = raw_recipient.rstrip("\r\n").strip()
                if recipient:
                    yield self.task_factory(recipient)

    def run(self) -> None:
        completed = 0
        processed = 0
        total = self.task_total
        error_message = ""
        _LANE_PLAYWRIGHT.enabled = True
        _LANE_PLAYWRIGHT.log = self.log.emit
        try:
            task_iterator = self._iter_tasks()
            for task in task_iterator:
                if self.cancel_event.is_set():
                    break
                if not self._wait_for_resume():
                    break

                recipient = task["recipient"]
                subject = task["subject"]
                body_text = task["body_text"]
                attachment_html = task["attachment_html"]
                attachment_formats = self.attachment_formats or [task["attachment_format"]]
                file_name_value = task["file_name_value"]
                attempts = self.retry_count + 1 if self.retry_enabled else 1
                last_error: Exception | None = None
                sent_ok = False

                for attempt in range(1, attempts + 1):
                    if self.cancel_event.is_set() or not self._wait_for_resume():
                        break
                    try:
                        # Gmail has mutable page state. Keep each browser tab
                        # strictly single-file even if its worker is retried.
                        with self.session.send_lock:
                            self.send_callback(
                                self.session,
                                recipient,
                                subject,
                                body_text,
                                attachment_html,
                                attachment_formats,
                                self.file_name_mode,
                                file_name_value,
                                self.convert_enabled,
                                True,
                                False,
                                body_html=task.get("body_html", ""),
                            )
                        sent_ok = True
                        break
                    except Exception as exc:
                        last_error = exc
                        self.log.emit(
                            f"[{self._timestamp()}] {self.window_label} attempt {attempt}/{attempts} "
                            f"failed for {recipient}: {exc}"
                        )
                        if isinstance(exc, CampaignBrowserClosedError):
                            # A single manually closed Gmail window must stop
                            # only its own queue. Other browser workers remain
                            # independent and continue sending.
                            error_message = str(exc)
                            self._return_unsent(recipient)
                            break
                        if getattr(exc, "errno", None) == errno.ENOSPC:
                            error_message = "Not enough free storage space to prepare the email."
                            self.cancel_event.set()
                            break
                        if (
                            attempt < attempts
                            and not self.cancel_event.is_set()
                            and not self.automatic_no_delay
                        ):
                            if not self._sleep_with_controls(self._delay_seconds()):
                                break

                processed += 1
                if sent_ok:
                    completed += 1
                    self.log.emit(f"[{self._timestamp()}] {self.window_label} sent {recipient}")
                    self.email_sent.emit(recipient, subject)
                elif last_error is not None:
                    error_message = error_message or str(last_error)
                    self.log.emit(f"[{self._timestamp()}] {self.window_label} failed {recipient}: {error_message}")
                    if not isinstance(last_error, CampaignBrowserClosedError):
                        # Returned recipients are sent by another lane, so
                        # their draft here must stay unsent.
                        self._draft_candidates.append((recipient, subject))
                else:
                    self.log.emit(f"[{self._timestamp()}] {self.window_label} cancelled {recipient}")
                self.progress.emit(self.session.session_id, self.window_label, completed, total)

                if isinstance(last_error, CampaignBrowserClosedError):
                    break
                if (
                    processed < total
                    and not self.cancel_event.is_set()
                    and not self.automatic_no_delay
                ):
                    if not self._sleep_with_controls(self._delay_seconds()):
                        break
            completed += self._recover_drafts()
        except Exception as exc:
            error_message = str(exc)
            self.log.emit(f"[{self._timestamp()}] {self.window_label} failed to read its recipient queue: {error_message}")
        finally:
            _settle_lane_gmail_pages()
            _LANE_PLAYWRIGHT.enabled = False
            _LANE_PLAYWRIGHT.log = None
            _close_lane_playwright()

        if self.cleanup_callback is not None:
            try:
                self.cleanup_callback(self.session)
            except Exception:
                pass

        # PySide wrapper destruction can require the Python GIL. Deleting the
        # worker inside its QThread while the GUI thread is laying out text can
        # create a cross-thread lock inversion. Transfer ownership back to the
        # application thread before the finished -> deleteLater signal runs.
        try:
            application = QApplication.instance()
            if application is not None and self.thread() is not application.thread():
                self.moveToThread(application.thread())
        except Exception:
            pass

        self.finished.emit(
            self.session.session_id,
            self.window_label,
            self.cancel_event.is_set(),
            completed,
            total,
            error_message,
        )

class QueueLaneWorker(CampaignSendWorker):
    """One sending lane that pulls recipients from the campaign's shared queue.

    Every lane belongs to a row in Active Sessions — an SMTP credential, a
    Gmail API account, or a browser window (each of its Gmail tabs is a
    lane). Stop on the row pauses all its lanes; a paused lane holds no
    recipients, so the other rows keep sending. A row stops taking
    recipients at `lane_limit` (the Per-sender limit).
    """

    _taken_lock = threading.Lock()

    def __init__(self, *args, shared_queue: SmtpRecipientQueue, lane_limit: int, row, **kwargs):
        super().__init__(*args, **kwargs)
        self.shared_queue = shared_queue
        self.lane_limit = max(1, int(lane_limit))
        self.row = row

    def _return_unsent(self, recipient: str) -> None:
        # This lane stopped (window closed, Gmail limit); another lane sends it.
        with self._taken_lock:
            self.shared_queue.push(recipient)
            self.row.lane_taken = max(0, self.row.lane_taken - 1)

    def _iter_tasks(self):
        row = self.row
        while not self.cancel_event.is_set() and not row.halt_reason:
            if row.paused:
                # Nothing left for a paused lane to resume into: let it finish.
                if self.shared_queue.remaining() == 0:
                    return
                time.sleep(0.1)
                continue
            with self._taken_lock:
                if row.lane_taken >= self.lane_limit:
                    return
                recipient = self.shared_queue.pop()
                if recipient is None:
                    return
                row.lane_taken += 1
            yield self.task_factory(recipient)


class AnimatedLogoBadge(QWidget):
    def __init__(self, parent=None, scale: float = 1.0):
        super().__init__(parent)
        self._scale = scale
        self._pulse = 0.0
        self.setFixedSize(_scaled_int(40, self._scale), _scaled_int(40, self._scale))
        self._anim = QPropertyAnimation(self, b"pulse", self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(1800)
        self._anim.setLoopCount(-1)
        self._anim.setEasingCurve(QEasingCurve.InOutSine)
        self._anim.start()

    def getPulse(self) -> float:
        return self._pulse

    def setPulse(self, value: float) -> None:
        self._pulse = value
        self.update()

    pulse = Property(float, getPulse, setPulse)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pulse = 0.35 + (self._pulse * 0.65)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(37, 99, 235, int(42 + pulse * 80)))
        painter.drawEllipse(self.rect().adjusted(1, 1, -1, -1))

        painter.setBrush(QColor("#2563eb"))
        painter.drawEllipse(self.rect().adjusted(5, 5, -5, -5))

        pen_width = max(1.0, 1.4 * self._scale)
        painter.setPen(QPen(QColor("#67e8f9"), pen_width))
        painter.drawLine(_scaled_int(18, self._scale), _scaled_int(10, self._scale), _scaled_int(15, self._scale), _scaled_int(19, self._scale))
        painter.drawLine(_scaled_int(15, self._scale), _scaled_int(19, self._scale), _scaled_int(21, self._scale), _scaled_int(19, self._scale))
        painter.drawLine(_scaled_int(21, self._scale), _scaled_int(19, self._scale), _scaled_int(18, self._scale), _scaled_int(29, self._scale))

        painter.setPen(QColor("#ffffff"))
        painter.setFont(QFont("Segoe UI", _scaled_int(10, self._scale), QFont.Bold))
        painter.drawText(self.rect(), Qt.AlignCenter, "EZ")


class MacTrafficLightButton(QPushButton):
    def __init__(self, kind: str, scale: float = 1.0, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._scale = scale
        self._hover = False
        self.setObjectName("macTrafficLightButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)
        self.setText("")
        size = _scaled_int(14, self._scale)
        self.setFixedSize(size, size)
        self.setToolTip({
            "close": "Close the window",
            "minimize": "Minimize the window",
            "maximize": "Maximize or restore the window",
        }.get(kind, "Window control"))

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        colors = {
            "close": QColor("#ff5f57"),
            "minimize": QColor("#febc2e"),
            "maximize": QColor("#28c840"),
        }
        base = colors.get(self._kind, QColor("#7a7a7a"))
        if self._hover:
            base = base.lighter(110)

        painter.setPen(Qt.NoPen)
        painter.setBrush(base)
        painter.drawEllipse(self.rect().adjusted(0, 0, -1, -1))

        if self._hover:
            painter.setPen(QPen(QColor(0, 0, 0, 180), max(1, _scaled_int(1, self._scale))))
            w = self.width()
            h = self.height()
            if self._kind == "close":
                painter.drawLine(_scaled_int(4, self._scale), _scaled_int(4, self._scale), w - _scaled_int(4, self._scale), h - _scaled_int(4, self._scale))
                painter.drawLine(w - _scaled_int(4, self._scale), _scaled_int(4, self._scale), _scaled_int(4, self._scale), h - _scaled_int(4, self._scale))
            elif self._kind == "minimize":
                painter.drawLine(_scaled_int(4, self._scale), h // 2, w - _scaled_int(4, self._scale), h // 2)
            else:
                painter.drawLine(_scaled_int(4, self._scale), h // 2, w - _scaled_int(4, self._scale), h // 2)
                painter.drawLine(w // 2, _scaled_int(4, self._scale), w // 2, h - _scaled_int(4, self._scale))


class TitleBar(QWidget):
    def __init__(self, window, on_close, scale: float = 1.0):
        super().__init__()
        self._window = window
        self._on_close = on_close
        self._drag_pos = None
        self._is_maximized = False
        self._scale = scale
        self.setObjectName("topBar")
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(
            _scaled_int(10, self._scale),
            _scaled_int(7, self._scale),
            _scaled_int(10, self._scale),
            _scaled_int(7, self._scale),
        )
        layout.setSpacing(_scaled_int(4, self._scale))

        controls = QHBoxLayout()
        controls.setSpacing(_scaled_int(5, self._scale))
        self.close_button = MacTrafficLightButton("close", self._scale)
        self.close_button.clicked.connect(self._on_close)
        self.minimize_button = MacTrafficLightButton("minimize", self._scale)
        self.minimize_button.clicked.connect(self._window.showMinimized)
        self.maximize_button = MacTrafficLightButton("maximize", self._scale)
        self.maximize_button.clicked.connect(self._toggle_maximize)
        controls.addWidget(self.close_button)
        controls.addWidget(self.minimize_button)
        controls.addWidget(self.maximize_button)
        controls.addSpacing(_scaled_int(6, self._scale))

        brand = QHBoxLayout()
        brand.setSpacing(_scaled_int(6, self._scale))
        title = QLabel("EzySMTP")
        title.setObjectName("brandTitle")
        title.setStyleSheet("font-weight: 800;")
        brand.addWidget(title)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        version_badge = QLabel("v2.0")
        version_badge.setObjectName("versionBadge")
        self.status_badge = QLabel("LOCKED")
        self.status_badge.setObjectName("statusBadge")
        self.theme_badge = QPushButton()
        self.theme_badge.setObjectName("themeButton")
        self.theme_badge.setCursor(Qt.PointingHandCursor)
        self.theme_badge.setToolTip("Switch between light and dark mode")
        self.theme_badge.clicked.connect(self._window.toggle_theme)
        self.user_id_label = QLabel("")
        self.user_id_label.setObjectName("statusBadge")
        for badge in (version_badge, self.status_badge):
            badge.setFixedHeight(_scaled_int(24 if IS_MAC else 28, self._scale))
            badge.setMinimumWidth(_scaled_int(58 if IS_MAC else 64, self._scale))
            badge.setAlignment(Qt.AlignCenter)
        version_badge.setToolTip("Application version")
        self.status_badge.setToolTip("Current login status")
        version_badge.hide()
        self.status_badge.hide()
        self.theme_badge.setFixedHeight(_scaled_int(24 if IS_MAC else 28, self._scale))
        self.theme_badge.setMinimumWidth(_scaled_int(62 if IS_MAC else 72, self._scale))
        self.user_id_label.setFixedHeight(_scaled_int(24 if IS_MAC else 28, self._scale))

        self.logout_button = QPushButton("Logout")
        self.logout_button.setObjectName("secondaryButton")
        self.logout_button.setFixedHeight(_scaled_int(24, self._scale))
        self.logout_button.setMinimumWidth(_scaled_int(58, self._scale))
        self.logout_button.setToolTip("Sign out and return to login")

        layout.addLayout(controls)
        layout.addLayout(brand)
        layout.addWidget(spacer)
        layout.addWidget(version_badge)
        layout.addWidget(self.status_badge)
        layout.addWidget(self.theme_badge)
        layout.addWidget(self.user_id_label)
        layout.addWidget(self.logout_button)

    def set_state(self, username: str, logged_in: bool) -> None:
        self.status_badge.setText("READY" if logged_in else "LOCKED")
        self.user_id_label.setText(username if logged_in else "")
        self._window._update_theme_button()
        self.theme_badge.setVisible(logged_in)
        self.user_id_label.setVisible(logged_in)
        self.logout_button.setVisible(logged_in)

    def sync_window_state(self) -> None:
        self._is_maximized = self._window.isMaximized()
        self.maximize_button.setToolTip("Restore window" if self._is_maximized else "Maximize window")

    def _toggle_maximize(self) -> None:
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()
        self.sync_window_state()

    def set_logout_handler(self, handler) -> None:
        self.logout_button.clicked.connect(handler)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self._window.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self._window.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._toggle_maximize()
            event.accept()


class Toast(QFrame):
    def __init__(self, parent: QWidget, message: str, kind: str = "info", scale: float = 1.0):
        super().__init__(parent)
        self._scale = scale
        self.setObjectName("toast")
        self.setProperty("kind", kind)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowFlags(Qt.SubWindow | Qt.FramelessWindowHint)
        self.setFixedWidth(_scaled_int(360, self._scale))
        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._effect.setOpacity(0.0)
        self._build_ui(message, kind)

        self._fade_in = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade_in.setDuration(180)
        self._fade_in.setStartValue(0.0)
        self._fade_in.setEndValue(1.0)

        self._fade_out = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade_out.setDuration(220)
        self._fade_out.setStartValue(1.0)
        self._fade_out.setEndValue(0.0)
        self._fade_out.finished.connect(self.deleteLater)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close_out)

    def _build_ui(self, message: str, kind: str) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(8, self._scale), _scaled_int(12, self._scale), _scaled_int(8, self._scale))
        layout.setSpacing(_scaled_int(8, self._scale))

        icon = QLabel("●")
        icon.setObjectName("toastIcon")
        icon.setFixedSize(_scaled_int(14, self._scale), _scaled_int(14, self._scale))
        icon.setAlignment(Qt.AlignCenter)
        if kind == "warning":
            icon.setText("!")
        elif kind == "success":
            icon.setText("✓")
        elif kind == "error":
            icon.setText("×")

        text = QLabel(message)
        text.setWordWrap(False)
        text.setObjectName("toastText")
        text.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        layout.addWidget(icon)
        layout.addWidget(text, 1)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fade_in.start()
        self._timer.start(2200)

    def close_out(self) -> None:
        self._fade_out.start()


class RobotLoaderBadge(QWidget):
    def __init__(self, parent=None, scale: float = 1.0):
        super().__init__(parent)
        self._scale = scale
        self._pulse = 0.0
        self._blink = False
        self.setFixedSize(_scaled_int(104, self._scale), _scaled_int(104, self._scale))
        self._pulse_anim = QPropertyAnimation(self, b"pulse", self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setDuration(1500)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.setEasingCurve(QEasingCurve.InOutSine)
        self._pulse_anim.start()

        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(520)
        self._blink_timer.timeout.connect(self._toggle_blink)
        self._blink_timer.start()

    def _toggle_blink(self) -> None:
        self._blink = not self._blink
        self.update()

    def getPulse(self) -> float:
        return self._pulse

    def setPulse(self, value: float) -> None:
        self._pulse = value
        self.update()

    pulse = Property(float, getPulse, setPulse)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        pulse = 0.35 + (self._pulse * 0.65)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(14, 99, 156, int(34 + pulse * 60)))
        inset = _scaled_int(4, self._scale)
        painter.drawEllipse(rect.adjusted(inset, inset, -inset, -inset))

        # antenna
        painter.setPen(QPen(QColor("#8bd5ff"), 2))
        painter.drawLine(rect.center().x(), _scaled_int(10, self._scale), rect.center().x(), _scaled_int(24, self._scale))
        painter.setBrush(QColor("#f9fafb"))
        painter.drawEllipse(rect.center().x() - _scaled_int(4, self._scale), _scaled_int(6, self._scale), _scaled_int(8, self._scale), _scaled_int(8, self._scale))

        # head
        head = rect.adjusted(_scaled_int(18, self._scale), _scaled_int(24, self._scale), -_scaled_int(18, self._scale), -_scaled_int(24, self._scale))
        painter.setBrush(QColor("#2d2d30"))
        painter.setPen(QPen(QColor("#4b4b4b"), 1))
        painter.drawRoundedRect(head, 18, 18)

        # eyes
        eye_y = head.center().y() - _scaled_int(10, self._scale)
        eye_color = QColor("#9cdcfe") if not self._blink else QColor("#3a3d41")
        painter.setBrush(eye_color)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(head.center().x() - _scaled_int(19, self._scale), eye_y, _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(4, self._scale), _scaled_int(4, self._scale))
        painter.drawRoundedRect(head.center().x() + _scaled_int(7, self._scale), eye_y, _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(4, self._scale), _scaled_int(4, self._scale))

        # mouth / badge line
        painter.setBrush(QColor("#0e639c"))
        painter.drawRoundedRect(head.center().x() - _scaled_int(18, self._scale), head.center().y() + _scaled_int(10, self._scale), _scaled_int(36, self._scale), _scaled_int(8, self._scale), _scaled_int(4, self._scale), _scaled_int(4, self._scale))

        # body
        body = rect.adjusted(_scaled_int(30, self._scale), _scaled_int(56, self._scale), -_scaled_int(30, self._scale), -_scaled_int(16, self._scale))
        painter.setBrush(QColor("#1e1e1e"))
        painter.setPen(QPen(QColor("#3c3c3c"), 1))
        painter.drawRoundedRect(body, 10, 10)
        painter.setPen(QPen(QColor("#6b7280"), 2))
        painter.drawLine(body.left() + 10, body.bottom() - 8, body.right() - 10, body.bottom() - 8)
        painter.drawLine(body.left() + 14, body.bottom() - 4, body.left() + 14, body.bottom() + 4)
        painter.drawLine(body.right() - 14, body.bottom() - 4, body.right() - 14, body.bottom() + 4)


def _center_dialog_on_app_window(dialog: QWidget) -> None:
    """Center a dialog/message box over the EzyMailer window (kept on screen).

    Uses the top-level window's frame (global coordinates). A child widget's
    own frameGeometry() is relative to its parent, which is why dialogs
    opened from inside the dashboard used to land off-center.
    """
    parent = dialog.parentWidget()
    anchor = parent.window() if parent is not None else None
    if anchor is None or anchor is dialog or not anchor.isVisible():
        application = QApplication.instance()
        anchor = getattr(application, "main_window", None) or QApplication.activeWindow()
    if anchor is None or anchor is dialog or not anchor.isVisible():
        return
    center = anchor.frameGeometry().center()
    frame = dialog.frameGeometry()
    x = center.x() - frame.width() // 2
    y = center.y() - frame.height() // 2
    screen = anchor.screen() or QApplication.primaryScreen()
    if screen is not None:
        available = screen.availableGeometry()
        x = max(available.left(), min(x, available.right() - frame.width() + 1))
        y = max(available.top(), min(y, available.bottom() - frame.height() + 1))
    dialog.move(x, y)


class _DialogCenterer(QObject):
    """App-wide: every dialog and message box opens centered on the app window."""

    def eventFilter(self, obj, event) -> bool:
        if (
            event.type() == QEvent.Show
            and isinstance(obj, QDialog)
            and obj.isWindow()
            and not isinstance(obj, (LaunchLoaderDialog, QFileDialog))
        ):
            _center_dialog_on_app_window(obj)
        return False


class LaunchLoaderDialog(QDialog):
    def __init__(self, parent=None, scale: float = 1.0):
        super().__init__(parent)
        self._scale = scale
        self._status_prefix = "Preparing"
        self.setModal(False)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName("launchLoader")
        self._dots = 0
        self._build_ui()

        self._dot_timer = QTimer(self)
        self._dot_timer.setInterval(_scaled_int(260, self._scale))
        self._dot_timer.timeout.connect(self._animate_dots)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(_scaled_int(24, self._scale), _scaled_int(24, self._scale), _scaled_int(24, self._scale), _scaled_int(24, self._scale))
        root.setSpacing(0)

        root.addStretch()

        card = QFrame()
        card.setObjectName("loaderCard")
        card.setFixedWidth(_scaled_int(360, self._scale))
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(18, self._scale), _scaled_int(18, self._scale), _scaled_int(18, self._scale), _scaled_int(18, self._scale))
        card_layout.setSpacing(_scaled_int(10, self._scale))
        card_layout.setAlignment(Qt.AlignCenter)

        self.robot = RobotLoaderBadge(scale=self._scale)
        self.loader_title = QLabel("Launching browser windows")
        self.loader_title.setObjectName("loaderTitle")
        self.loader_title.setAlignment(Qt.AlignCenter)
        self.loader_subtitle = QLabel("Applying browser mode and launch preset.")
        self.loader_subtitle.setObjectName("loaderSubtitle")
        self.loader_subtitle.setAlignment(Qt.AlignCenter)
        self.loader_subtitle.setWordWrap(True)
        self.loader_status = QLabel("Preparing")
        self.loader_status.setObjectName("loaderStatus")
        self.loader_status.setAlignment(Qt.AlignCenter)
        self.loader_progress = QProgressBar()
        self.loader_progress.setObjectName("loaderProgress")
        self.loader_progress.setRange(0, 0)
        self.loader_progress.setValue(0)
        self.loader_progress.setTextVisible(True)

        card_layout.addWidget(self.robot, alignment=Qt.AlignCenter)
        card_layout.addWidget(self.loader_title)
        card_layout.addWidget(self.loader_subtitle)
        card_layout.addWidget(self.loader_progress)
        card_layout.addWidget(self.loader_status)

        root.addWidget(card, alignment=Qt.AlignCenter)
        root.addStretch()

    def set_message(self, title: str, subtitle: str | None = None, status_prefix: str | None = None) -> None:
        self.loader_title.setText(title)
        if subtitle:
            self.loader_subtitle.setText(subtitle)
        if status_prefix:
            self._status_prefix = status_prefix
            self.loader_status.setText(status_prefix)
        self.loader_progress.setRange(0, 0)
        self.loader_progress.setValue(0)

    def set_busy(self, title: str | None = None, subtitle: str | None = None, status_prefix: str = "Preparing") -> None:
        if title:
            self.loader_title.setText(title)
        if subtitle:
            self.loader_subtitle.setText(subtitle)
        self._status_prefix = status_prefix
        self.loader_status.setText(status_prefix)
        self.loader_progress.setRange(0, 0)
        self.loader_progress.setValue(0)

    def set_progress(self, value: int, total: int = 100, status_prefix: str | None = None) -> None:
        total = max(total, 1)
        value = max(0, min(value, total))
        self.loader_progress.setRange(0, total)
        self.loader_progress.setValue(value)
        if status_prefix:
            self._status_prefix = status_prefix
        self.loader_status.setText(self._status_prefix)

    def set_status_prefix(self, prefix: str) -> None:
        self._status_prefix = prefix
        self.loader_status.setText(prefix)

    def _animate_dots(self) -> None:
        self._dots = (self._dots + 1) % 4
        self.loader_status.setText(self._status_prefix + ("." * self._dots))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.frameGeometry())
        self._dot_timer.start()

    def closeEvent(self, event) -> None:
        self._dot_timer.stop()
        super().closeEvent(event)


class ConfirmDialog(QDialog):
    def __init__(self, parent: QWidget, title: str, message: str, scale: float = 1.0):
        super().__init__(parent)
        self._scale = scale
        self.setModal(True)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName("confirmDialog")
        self._build_ui(title, message)

    def _build_ui(self, title: str, message: str) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(16, self._scale), _scaled_int(16, self._scale), _scaled_int(16, self._scale), _scaled_int(16, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        card = QFrame()
        card.setObjectName("confirmCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(16, self._scale), _scaled_int(16, self._scale), _scaled_int(16, self._scale), _scaled_int(16, self._scale))
        card_layout.setSpacing(_scaled_int(10, self._scale))

        title_label = QLabel(title)
        title_label.setObjectName("confirmTitle")
        title_label.setAlignment(Qt.AlignCenter)
        message_label = QLabel(message)
        message_label.setObjectName("confirmText")
        message_label.setWordWrap(True)
        message_label.setAlignment(Qt.AlignCenter)

        buttons = QDialogButtonBox(QDialogButtonBox.Yes | QDialogButtonBox.No)
        buttons.button(QDialogButtonBox.Yes).setText("Confirm")
        buttons.button(QDialogButtonBox.No).setText("Cancel")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        card_layout.addWidget(title_label)
        card_layout.addWidget(message_label)
        card_layout.addWidget(buttons)
        layout.addWidget(card)


# Starter text of a new, untouched body tab (treated as empty by uploads).
_DEFAULT_BODY_TEXT = "Hello {{first_name}},\n\nThis is a body message."


class BodyDraftEditor(QWidget):
    contentChanged = Signal()
    titleChanged = Signal(str)
    modeChanged = Signal(str)
    previewRequested = Signal()

    def __init__(self, scale: float = 1.0):
        super().__init__()
        self._scale = scale
        self.draft_id: int | None = None
        self.local_draft_id: int | None = None
        self.local_only = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(10, self._scale), _scaled_int(10, self._scale), _scaled_int(10, self._scale), _scaled_int(10, self._scale))
        layout.setSpacing(_scaled_int(8, self._scale))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        title_row = QHBoxLayout()
        title_label = QLabel("Tab label")
        title_label.setObjectName("fieldLabel")
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("Tab label")
        self.title_input.setToolTip("Name this body tab")
        title_row.addWidget(title_label)
        title_row.addWidget(self.title_input, 1)
        layout.addLayout(title_row)

        mode_row = QHBoxLayout()
        mode_label = QLabel("Mode")
        mode_label.setObjectName("fieldLabel")
        self.plain_button = QPushButton("Plain Text")
        self.html_button = QPushButton("HTML Body")
        self.preview_button = QPushButton("Preview")
        self.plain_button.setCheckable(True)
        self.html_button.setCheckable(True)
        self.plain_button.setChecked(True)
        self._plain_group = QButtonGroup(self)
        self._plain_group.setExclusive(True)
        self._plain_group.addButton(self.plain_button)
        self._plain_group.addButton(self.html_button)
        self.plain_button.clicked.connect(lambda: self.set_mode("Normal Message"))
        self.html_button.clicked.connect(lambda: self.set_mode("HTML Message"))
        self.preview_button.setObjectName("secondaryButton")
        self.preview_button.setVisible(False)
        self.preview_button.clicked.connect(self.previewRequested.emit)
        mode_row.addWidget(mode_label)
        mode_row.addWidget(self.plain_button)
        mode_row.addWidget(self.html_button)
        mode_row.addStretch()
        mode_row.addWidget(self.preview_button)
        layout.addLayout(mode_row)

        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.plain_editor = QTextEdit()
        self.plain_editor.setObjectName("bodyEditor")
        self.plain_editor.setPlaceholderText("Type the plain text body here...")
        self.plain_editor.setToolTip("Compose the plain text body")
        self.plain_editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.html_editor = QTextEdit()
        self.html_editor.setObjectName("bodyEditor")
        self.html_editor.setPlaceholderText("<!-- Paste HTML body here -->")
        self.html_editor.setToolTip("Compose the HTML body")
        self.html_editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.stack.addWidget(self.plain_editor)
        self.stack.addWidget(self.html_editor)
        layout.addWidget(self.stack, 1)

        self.title_input.textChanged.connect(lambda _text: self.titleChanged.emit(self.title_text()))
        self.title_input.textChanged.connect(self.contentChanged.emit)
        self.plain_editor.textChanged.connect(self.contentChanged.emit)
        self.html_editor.textChanged.connect(self.contentChanged.emit)
        self.html_editor.textChanged.connect(self._sync_preview_button_state)
        self.modeChanged.connect(lambda _mode: self._sync_preview_button_state())
        self._sync_preview_button_state()

    def title_text(self) -> str:
        return self.title_input.text().strip()

    def mode_text(self) -> str:
        return "HTML Message" if self.html_button.isChecked() else "Normal Message"

    def set_mode(self, mode: str) -> None:
        self.plain_button.setChecked(mode != "HTML Message")
        self.html_button.setChecked(mode == "HTML Message")
        self.stack.setCurrentIndex(1 if mode == "HTML Message" else 0)
        self.modeChanged.emit(self.mode_text())
        self.contentChanged.emit()
        self._sync_preview_button_state()

    def set_content(self, title: str, mode: str, plain_text: str, html_text: str, *, local_only: bool = False) -> None:
        self.blockSignals(True)
        self.title_input.blockSignals(True)
        self.plain_editor.blockSignals(True)
        self.html_editor.blockSignals(True)
        try:
            self.local_only = local_only
            self.title_input.setText(title)
            self.plain_editor.setPlainText(plain_text)
            self.html_editor.setPlainText(html_text)
            self.set_mode(mode)
            self._sync_preview_button_state()
        finally:
            self.title_input.blockSignals(False)
            self.plain_editor.blockSignals(False)
            self.html_editor.blockSignals(False)
            self.blockSignals(False)

    def payload(self) -> dict[str, str]:
        return {
            "title": self.title_text(),
            "mode": self.mode_text(),
            "plain_text": self.plain_editor.toPlainText(),
            "html_text": self.html_editor.toPlainText(),
        }

    def _sync_preview_button_state(self) -> None:
        has_html = bool(self.html_editor.toPlainText().strip())
        self.preview_button.setVisible(self.mode_text() == "HTML Message" and has_html)


class AttachmentDraftEditor(QWidget):
    contentChanged = Signal()
    titleChanged = Signal(str)
    modeChanged = Signal(str)
    previewRequested = Signal()

    def __init__(self, scale: float = 1.0):
        super().__init__()
        self._scale = scale
        self.draft_id: int | None = None
        self.local_draft_id: int | None = None
        self.local_only = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(10, self._scale), _scaled_int(10, self._scale), _scaled_int(10, self._scale), _scaled_int(10, self._scale))
        layout.setSpacing(_scaled_int(8, self._scale))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        title_row = QHBoxLayout()
        title_label = QLabel("Tab label")
        title_label.setObjectName("fieldLabel")
        self.title_input = QLineEdit()
        self.title_input.setPlaceholderText("Tab label")
        self.title_input.setToolTip("Name this content tab")
        self.preview_button = QPushButton("Preview")
        self.preview_button.setObjectName("secondaryButton")
        self.preview_button.setVisible(False)
        self.preview_button.clicked.connect(self.previewRequested.emit)
        title_row.addWidget(title_label)
        title_row.addWidget(self.title_input, 1)
        title_row.addWidget(self.preview_button)
        layout.addLayout(title_row)

        mode_row = QHBoxLayout()
        mode_label = QLabel("Mode")
        mode_label.setObjectName("fieldLabel")
        self.html_button = QPushButton("HTML Code")
        self.text_button = QPushButton("Text Editor")
        self.html_button.setCheckable(True)
        self.text_button.setCheckable(True)
        self.html_button.setChecked(True)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_group.addButton(self.html_button)
        self._mode_group.addButton(self.text_button)
        self.html_button.clicked.connect(lambda: self.set_mode("HTML Code"))
        self.text_button.clicked.connect(lambda: self.set_mode("Text Editor"))
        mode_row.addWidget(mode_label)
        mode_row.addWidget(self.html_button)
        mode_row.addWidget(self.text_button)
        mode_row.addStretch()
        layout.addLayout(mode_row)

        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.html_editor = QTextEdit()
        self.html_editor.setObjectName("bodyEditor")
        self.html_editor.setPlaceholderText("<!-- Paste HTML content here -->")
        self.html_editor.setToolTip("Compose the HTML attachment content")
        self.html_editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.stack.addWidget(self.html_editor)

        rich_page = QWidget()
        rich_layout = QVBoxLayout(rich_page)
        rich_layout.setContentsMargins(0, 0, 0, 0)
        rich_layout.setSpacing(_scaled_int(6, self._scale))

        toolbar = QHBoxLayout()
        toolbar.setSpacing(_scaled_int(5, self._scale))
        self.font_combo = QFontComboBox()
        self.font_combo.setToolTip("Font family")
        self.font_combo.setMaximumWidth(_scaled_int(190, self._scale))
        self.font_size_combo = QComboBox()
        self.font_size_combo.addItems(["8", "9", "10", "11", "12", "14", "16", "18", "20", "24", "28", "32", "36", "48", "64", "72"])
        self.font_size_combo.setCurrentText("12")
        self.font_size_combo.setEditable(True)
        self.font_size_combo.setToolTip("Font size")
        self.font_size_combo.setMaximumWidth(_scaled_int(75, self._scale))
        self.bold_button = QPushButton()
        self.italic_button = QPushButton()
        self.underline_button = QPushButton()
        for button, tooltip in (
            (self.bold_button, "Bold"),
            (self.italic_button, "Italic"),
            (self.underline_button, "Underline"),
        ):
            button.setCheckable(True)
            button.setToolTip(tooltip)
        self.bold_button.setIcon(self._toolbar_icon("bold"))
        self.italic_button.setIcon(self._toolbar_icon("italic"))
        self.underline_button.setIcon(self._toolbar_icon("underline"))
        self.color_button = QPushButton()
        self.color_button.setIcon(self._toolbar_icon("color"))
        self.color_button.setToolTip("Text color")
        self.align_left_button = QPushButton()
        self.align_center_button = QPushButton()
        self.align_right_button = QPushButton()
        self.align_left_button.setIcon(self._toolbar_icon("align-left"))
        self.align_center_button.setIcon(self._toolbar_icon("align-center"))
        self.align_right_button.setIcon(self._toolbar_icon("align-right"))
        for button, tooltip in (
            (self.align_left_button, "Align paragraph left"),
            (self.align_center_button, "Center paragraph"),
            (self.align_right_button, "Align paragraph right"),
        ):
            button.setCheckable(True)
            button.setToolTip(tooltip)
        self._alignment_group = QButtonGroup(self)
        self._alignment_group.setExclusive(True)
        self._alignment_group.addButton(self.align_left_button)
        self._alignment_group.addButton(self.align_center_button)
        self._alignment_group.addButton(self.align_right_button)
        self.align_left_button.setChecked(True)
        self.bullet_list_button = QPushButton()
        self.bullet_list_button.setIcon(self._toolbar_icon("bullets"))
        self.bullet_list_button.setToolTip("Create a bulleted list")
        self.numbered_list_button = QPushButton()
        self.numbered_list_button.setIcon(self._toolbar_icon("numbered"))
        self.numbered_list_button.setToolTip("Create a numbered list")
        self.image_button = QPushButton()
        self.image_button.setIcon(self._toolbar_icon("image"))
        self.image_button.setToolTip("Embed an image at the cursor")
        self.variable_combo = QComboBox()
        self.variable_combo.addItems(
            [
                "{{first_name}}",
                "{{last_name}}",
                "{{name}}",
                "{{email}}",
                "{{subject}}",
                "$custom1",
                "$custom2",
            ]
        )
        self.variable_combo.setEditable(True)
        self.variable_combo.setToolTip("Choose or type a variable token")
        self.variable_combo.setMaximumWidth(_scaled_int(170, self._scale))
        self.insert_variable_button = QPushButton()
        self.insert_variable_button.setIcon(self._toolbar_icon("variable"))
        self.insert_variable_button.setToolTip("Insert the selected variable at the cursor")

        icon_buttons = (
            self.bold_button,
            self.italic_button,
            self.underline_button,
            self.color_button,
            self.align_left_button,
            self.align_center_button,
            self.align_right_button,
            self.bullet_list_button,
            self.numbered_list_button,
            self.image_button,
            self.insert_variable_button,
        )
        for button in icon_buttons:
            button.setFixedSize(_scaled_int(42, self._scale), _scaled_int(38, self._scale))
            button.setIconSize(QSize(_scaled_int(21, self._scale), _scaled_int(21, self._scale)))

        toolbar.addWidget(self.font_combo)
        toolbar.addWidget(self.font_size_combo)
        toolbar.addWidget(self.bold_button)
        toolbar.addWidget(self.italic_button)
        toolbar.addWidget(self.underline_button)
        toolbar.addWidget(self.color_button)
        toolbar.addWidget(self.align_left_button)
        toolbar.addWidget(self.align_center_button)
        toolbar.addWidget(self.align_right_button)
        toolbar.addWidget(self.bullet_list_button)
        toolbar.addWidget(self.numbered_list_button)
        toolbar.addStretch()
        rich_layout.addLayout(toolbar)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(_scaled_int(5, self._scale))
        self.undo_button = QPushButton()
        self.redo_button = QPushButton()
        self.clear_format_button = QPushButton()
        self.undo_button.setIcon(self._toolbar_icon("undo"))
        self.redo_button.setIcon(self._toolbar_icon("redo"))
        self.clear_format_button.setIcon(self._toolbar_icon("clear"))
        self.undo_button.setToolTip("Undo the last edit")
        self.redo_button.setToolTip("Redo the last edit")
        self.clear_format_button.setToolTip("Remove formatting from the selected text")
        self.undo_button.setEnabled(False)
        self.redo_button.setEnabled(False)
        for button in (self.undo_button, self.redo_button, self.clear_format_button):
            button.setFixedSize(_scaled_int(42, self._scale), _scaled_int(38, self._scale))
            button.setIconSize(QSize(_scaled_int(21, self._scale), _scaled_int(21, self._scale)))
        tools_row.addWidget(self.undo_button)
        tools_row.addWidget(self.redo_button)
        tools_row.addWidget(self.clear_format_button)
        tools_row.addWidget(self.image_button)
        tools_row.addStretch()
        tools_row.addWidget(self.variable_combo)
        tools_row.addWidget(self.insert_variable_button)
        rich_layout.addLayout(tools_row)

        self.rich_editor = QTextEdit()
        self.rich_editor.setObjectName("bodyEditor")
        self.rich_editor.setAcceptRichText(True)
        self.rich_editor.setPlaceholderText("Write and format attachment content here...")
        self.rich_editor.setToolTip("Rich text attachment editor")
        self.rich_editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        rich_layout.addWidget(self.rich_editor, 1)
        self.stack.addWidget(rich_page)
        layout.addWidget(self.stack, 1)

        self.title_input.textChanged.connect(lambda _text: self.titleChanged.emit(self.title_text()))
        self.title_input.textChanged.connect(self.contentChanged.emit)
        self.html_editor.textChanged.connect(self.contentChanged.emit)
        self.html_editor.textChanged.connect(self._sync_preview_button_state)
        self.rich_editor.textChanged.connect(self.contentChanged.emit)
        self.rich_editor.textChanged.connect(self._sync_preview_button_state)
        self.font_combo.currentFontChanged.connect(self._set_font_family)
        self.font_size_combo.currentTextChanged.connect(self._set_font_size)
        self.bold_button.toggled.connect(self._set_bold)
        self.italic_button.toggled.connect(self._set_italic)
        self.underline_button.toggled.connect(self._set_underline)
        self.color_button.clicked.connect(self._choose_text_color)
        self.align_left_button.clicked.connect(lambda: self._set_alignment(Qt.AlignLeft))
        self.align_center_button.clicked.connect(lambda: self._set_alignment(Qt.AlignHCenter))
        self.align_right_button.clicked.connect(lambda: self._set_alignment(Qt.AlignRight))
        self.bullet_list_button.clicked.connect(lambda: self._insert_list(QTextListFormat.ListDisc))
        self.numbered_list_button.clicked.connect(lambda: self._insert_list(QTextListFormat.ListDecimal))
        self.undo_button.clicked.connect(self.rich_editor.undo)
        self.redo_button.clicked.connect(self.rich_editor.redo)
        self.clear_format_button.clicked.connect(self._clear_formatting)
        self.rich_editor.undoAvailable.connect(self.undo_button.setEnabled)
        self.rich_editor.redoAvailable.connect(self.redo_button.setEnabled)
        self.rich_editor.cursorPositionChanged.connect(self._sync_alignment_controls)
        self.image_button.clicked.connect(self._insert_image)
        self.insert_variable_button.clicked.connect(self._insert_variable)
        self.modeChanged.connect(lambda _mode: self._sync_preview_button_state())
        self._sync_preview_button_state()

    def _toolbar_icon(self, kind: str, accent: QColor | None = None) -> QIcon:
        size = 24
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self.palette().buttonText().color()
        painter.setPen(QPen(color, 2, Qt.SolidLine, Qt.RoundCap))

        if kind.startswith("align-"):
            lengths = (16, 12, 16, 10)
            for row, length in enumerate(lengths):
                if kind == "align-center":
                    x = (size - length) // 2
                elif kind == "align-right":
                    x = size - 4 - length
                else:
                    x = 4
                y = 6 + row * 4
                painter.drawLine(x, y, x + length, y)
        elif kind in {"bullets", "numbered"}:
            painter.setFont(QFont("Sans Serif", 7, QFont.Bold))
            for row in range(3):
                y = 7 + row * 6
                if kind == "bullets":
                    painter.drawEllipse(3, y - 2, 3, 3)
                else:
                    painter.drawText(1, y + 2, str(row + 1))
                painter.drawLine(9, y, 21, y)
        elif kind == "image":
            painter.drawRect(3, 4, 18, 16)
            painter.drawEllipse(15, 7, 2, 2)
            painter.drawLine(5, 18, 10, 12)
            painter.drawLine(10, 12, 14, 16)
            painter.drawLine(14, 16, 17, 13)
            painter.drawLine(17, 13, 20, 17)
        else:
            symbols = {
                "bold": "B",
                "italic": "I",
                "underline": "U̲",
                "color": "A",
                "undo": "↶",
                "redo": "↷",
                "clear": "Tx̸",
                "variable": "{x}",
            }
            font = QFont("Sans Serif", 13)
            font.setBold(kind in {"bold", "variable"})
            font.setItalic(kind == "italic")
            painter.setFont(font)
            painter.drawText(pixmap.rect(), Qt.AlignCenter, symbols.get(kind, "•"))
            if kind == "color":
                painter.setPen(QPen(accent if accent and accent.isValid() else color, 3, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(6, 21, 18, 21)

        painter.end()
        return QIcon(pixmap)

    def title_text(self) -> str:
        return self.title_input.text().strip()

    def mode_text(self) -> str:
        return "Text Editor" if self.text_button.isChecked() else "HTML Code"

    def set_mode(self, mode: str) -> None:
        normalized = "Text Editor" if mode == "Text Editor" else "HTML Code"
        self.html_button.setChecked(normalized == "HTML Code")
        self.text_button.setChecked(normalized == "Text Editor")
        self.stack.setCurrentIndex(1 if normalized == "Text Editor" else 0)
        self.modeChanged.emit(normalized)
        self.contentChanged.emit()
        self._sync_preview_button_state()

    def set_content(
        self,
        title: str,
        html_text: str,
        *,
        mode: str = "HTML Code",
        rich_html: str = "",
        local_only: bool = False,
    ) -> None:
        self.blockSignals(True)
        self.title_input.blockSignals(True)
        self.html_editor.blockSignals(True)
        self.rich_editor.blockSignals(True)
        try:
            self.local_only = local_only
            self.title_input.setText(title)
            self.html_editor.setPlainText(html_text)
            self.rich_editor.setHtml(rich_html) if rich_html.strip() else self.rich_editor.clear()
            self.set_mode(mode)
            self._sync_preview_button_state()
        finally:
            self.title_input.blockSignals(False)
            self.html_editor.blockSignals(False)
            self.rich_editor.blockSignals(False)
            self.blockSignals(False)

    def payload(self) -> dict[str, str]:
        return {
            "title": self.title_text(),
            "mode": self.mode_text(),
            "html_text": self.html_editor.toPlainText(),
            "rich_html": self.rich_editor.toHtml() if self._rich_has_content() else "",
        }

    def content_html(self) -> str:
        if self.mode_text() == "Text Editor":
            return self.rich_editor.toHtml() if self._rich_has_content() else ""
        return self.html_editor.toPlainText()

    def has_content(self) -> bool:
        return bool(self.content_html().strip())

    def _rich_has_content(self) -> bool:
        if self.rich_editor.toPlainText().strip():
            return True
        return "<img" in self.rich_editor.toHtml().lower()

    def _merge_char_format(self, char_format: QTextCharFormat) -> None:
        cursor = self.rich_editor.textCursor()
        cursor.mergeCharFormat(char_format)
        self.rich_editor.mergeCurrentCharFormat(char_format)
        self.rich_editor.setFocus()

    def _set_font_family(self, font: QFont) -> None:
        char_format = QTextCharFormat()
        char_format.setFontFamily(font.family())
        self._merge_char_format(char_format)

    def _set_font_size(self, value: str) -> None:
        try:
            size = float(value)
        except (TypeError, ValueError):
            return
        if size <= 0:
            return
        char_format = QTextCharFormat()
        char_format.setFontPointSize(size)
        self._merge_char_format(char_format)

    def _set_bold(self, enabled: bool) -> None:
        char_format = QTextCharFormat()
        char_format.setFontWeight(QFont.Bold if enabled else QFont.Normal)
        self._merge_char_format(char_format)

    def _set_italic(self, enabled: bool) -> None:
        char_format = QTextCharFormat()
        char_format.setFontItalic(enabled)
        self._merge_char_format(char_format)

    def _set_underline(self, enabled: bool) -> None:
        char_format = QTextCharFormat()
        char_format.setFontUnderline(enabled)
        self._merge_char_format(char_format)

    def _choose_text_color(self) -> None:
        color = QColorDialog.getColor(self.rich_editor.textColor(), self, "Choose text color")
        if not color.isValid():
            return
        char_format = QTextCharFormat()
        char_format.setForeground(color)
        self._merge_char_format(char_format)
        self.color_button.setIcon(self._toolbar_icon("color", color))

    def _set_alignment(self, alignment: Qt.AlignmentFlag) -> None:
        self.rich_editor.setAlignment(alignment)
        self._sync_alignment_controls()
        self.rich_editor.setFocus()

    def _sync_alignment_controls(self) -> None:
        alignment = self.rich_editor.alignment()
        self.align_center_button.setChecked(bool(alignment & Qt.AlignHCenter))
        self.align_right_button.setChecked(bool(alignment & Qt.AlignRight))
        if not self.align_center_button.isChecked() and not self.align_right_button.isChecked():
            self.align_left_button.setChecked(True)

    def _insert_list(self, style: QTextListFormat.Style) -> None:
        cursor = self.rich_editor.textCursor()
        list_format = QTextListFormat()
        list_format.setStyle(style)
        cursor.createList(list_format)
        self.rich_editor.setTextCursor(cursor)
        self.rich_editor.setFocus()

    def _clear_formatting(self) -> None:
        cursor = self.rich_editor.textCursor()
        char_format = QTextCharFormat()
        if cursor.hasSelection():
            cursor.setCharFormat(char_format)
        else:
            self.rich_editor.setCurrentCharFormat(char_format)
        self.rich_editor.setTextCursor(cursor)
        self.rich_editor.setFocus()

    def _insert_image(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Upload image",
            "",
            "Images (*.png *.jpg *.jpeg *.gif *.webp *.bmp);;All files (*)",
        )
        if not file_path:
            return
        self._insert_image_file(Path(file_path))

    def _insert_image_file(self, path: Path) -> bool:
        try:
            if not path.is_file():
                raise ValueError("The selected image does not exist.")
            if path.stat().st_size > 50 * 1024 * 1024:
                raise ValueError("Please choose an image smaller than 50 MB.")

            from PIL import Image, ImageOps

            with Image.open(path) as source_image:
                image = ImageOps.exif_transpose(source_image)
                resampling = getattr(Image, "Resampling", Image)
                image.thumbnail((1600, 1600), resampling.LANCZOS)
                width, height = image.size
                output = BytesIO()
                has_alpha = image.mode in {"RGBA", "LA"} or "transparency" in image.info
                if has_alpha:
                    image.convert("RGBA").save(output, format="PNG", optimize=True)
                    mime_type = "image/png"
                else:
                    image.convert("RGB").save(output, format="JPEG", quality=88, optimize=True)
                    mime_type = "image/jpeg"
            encoded = base64.b64encode(output.getvalue()).decode("ascii")
        except Exception as exc:
            QMessageBox.warning(self, "Unable to upload image", str(exc))
            return False

        image_html = (
            f'<img src="data:{mime_type};base64,{encoded}" '
            f'alt="{html.escape(path.stem)}" width="{width}" height="{height}" '
            'style="max-width:100%; height:auto;" />'
        )
        self.rich_editor.textCursor().insertHtml(image_html)
        self.rich_editor.setFocus()
        return True

    def _insert_variable(self) -> None:
        token = self.variable_combo.currentText().strip()
        if not token:
            return
        self.rich_editor.textCursor().insertText(token)
        self.rich_editor.setFocus()

    def _sync_preview_button_state(self) -> None:
        self.preview_button.setVisible(self.has_content())

class SubjectDraftsDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        auth_token: str,
        scale: float = 1.0,
        on_changed=None,
    ):
        super().__init__(parent)
        self._scale = scale
        self._auth_token = auth_token
        self._on_changed = on_changed
        self._loading_subjects = False
        self.setWindowTitle("Subjects")
        self.setModal(True)
        self.setObjectName("confirmDialog")
        self.setMinimumSize(_scaled_int(900, self._scale), _scaled_int(660, self._scale))
        self._build_ui()
        self.resize(_scaled_int(1060, self._scale), _scaled_int(760, self._scale))
        self._load_subjects()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        header = QLabel("Manage Subjects")
        header.setObjectName("sectionTitle")
        subtitle = QLabel("Click any subject to edit inline. Use the cross button to remove a row.")
        subtitle.setObjectName("sectionSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(header)
        layout.addWidget(subtitle)

        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(
            _scaled_int(12, self._scale),
            _scaled_int(12, self._scale),
            _scaled_int(12, self._scale),
            _scaled_int(12, self._scale),
        )
        card_layout.setSpacing(_scaled_int(8, self._scale))

        toolbar = QHBoxLayout()
        toolbar.setSpacing(_scaled_int(8, self._scale))
        self.new_button = QPushButton("New")
        self.import_button = QPushButton("Import CSV")
        self.remove_all_button = QPushButton("Remove All")
        toolbar.addWidget(self.new_button)
        toolbar.addWidget(self.import_button)
        toolbar.addWidget(self.remove_all_button)
        toolbar.addStretch()
        card_layout.addLayout(toolbar)

        self.subject_table = QTableWidget(0, 2)
        self.subject_table.setObjectName("subjectTable")
        self.subject_table.setHorizontalHeaderLabels(["Subject", ""])
        self.subject_table.verticalHeader().setVisible(False)
        self.subject_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.subject_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.subject_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.subject_table.itemChanged.connect(self._on_item_changed)
        self.subject_table.cellClicked.connect(self._on_cell_clicked)
        self.subject_table.horizontalHeader().setStretchLastSection(False)
        self.subject_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.subject_table.setColumnWidth(1, _scaled_int(44, self._scale))
        card_layout.addWidget(self.subject_table, 1)

        self.count_label = QLabel(_subject_count_text(0))
        self.count_label.setObjectName("sectionSubtitle")
        card_layout.addWidget(self.count_label)
        layout.addWidget(card, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Done")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.new_button.clicked.connect(self._new_subject)
        self.import_button.clicked.connect(self._import_subjects_from_csv)
        self.remove_all_button.clicked.connect(self._delete_all_subjects)

    def selected_subject(self) -> str:
        current_item = self.subject_table.currentItem()
        if current_item is None:
            return ""
        return self._table_item_subject(current_item).strip()

    def _table_item_record_id(self, item: QTableWidgetItem | None) -> int | None:
        if item is None:
            return None
        value = item.data(Qt.UserRole)
        return int(value) if value else None

    def _table_item_subject(self, item: QTableWidgetItem | None) -> str:
        if item is None:
            return ""
        return str(item.data(Qt.UserRole + 2) or "")

    def _set_item_data(
        self,
        item: QTableWidgetItem,
        record_id: int | None,
        title: str,
        subject: str,
        *,
        local_only: bool = False,
        local_draft_id: int | None = None,
    ) -> None:
        item.setData(Qt.UserRole, record_id)
        item.setData(Qt.UserRole + 1, title)
        item.setData(Qt.UserRole + 2, subject)
        item.setData(ROLE_LOCAL_ONLY, local_only)
        item.setData(ROLE_LOCAL_DRAFT_ID, local_draft_id)
        item.setText(subject or title or "Untitled Subject")
        item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsEditable)

    def _set_row_remove_button(self, row: int) -> None:
        button = QPushButton("×")
        button.setObjectName("dangerButton")
        button.setToolTip("Remove subject")
        button.setFixedSize(_scaled_int(28, self._scale), _scaled_int(28, self._scale))
        button.clicked.connect(lambda _checked=False, r=row: self._delete_subject_row(r))
        container = QWidget()
        row_layout = QHBoxLayout(container)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setAlignment(Qt.AlignCenter)
        row_layout.addWidget(button)
        self.subject_table.setCellWidget(row, 1, container)

    def _refresh_remove_buttons(self) -> None:
        for row in range(self.subject_table.rowCount()):
            self._set_row_remove_button(row)

    def _selected_subject_row(self) -> int:
        item = self.subject_table.currentItem()
        if item is None:
            return -1
        return self.subject_table.row(item)

    def _update_count_label(self) -> None:
        self.count_label.setText(_subject_count_text(self.subject_table.rowCount()))

    def _notify_parent_subjects_changed(self) -> None:
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
            return
        parent = self.parentWidget()
        if parent is not None and hasattr(parent, "_load_subjects"):
            try:
                parent._load_subjects()
            except Exception:
                pass

    def _commit_active_subject_row(self) -> None:
        row = self._selected_subject_row()
        if row < 0:
            return
        item = self.subject_table.item(row, 0)
        if item is None:
            return
        subject = item.text().strip()
        if not subject:
            return
        self._save_subject_row(row, subject)

    def _delete_subject_row(self, row: int) -> None:
        if row < 0 or row >= self.subject_table.rowCount():
            return
        self.subject_table.removeRow(row)
        self._refresh_remove_buttons()
        if self.subject_table.rowCount() > 0:
            self.subject_table.setCurrentCell(min(row, self.subject_table.rowCount() - 1), 0)
        self._update_count_label()
        self._save_subject_state()
        self._notify_parent_subjects_changed()

    def _new_subject(self) -> None:
        self._commit_active_subject_row()
        if self.subject_table.rowCount() >= MAX_SUBJECTS:
            self._update_count_label()
            return
        self._loading_subjects = True
        self.subject_table.blockSignals(True)
        try:
            row = self.subject_table.rowCount()
            self.subject_table.insertRow(row)
            item = QTableWidgetItem()
            self._set_item_data(item, None, "Subject", "")
            self.subject_table.setItem(row, 0, item)
            self._set_row_remove_button(row)
            self.subject_table.setCurrentCell(row, 0)
        finally:
            self.subject_table.blockSignals(False)
            self._loading_subjects = False
        self._update_count_label()
        item = self.subject_table.item(self.subject_table.currentRow(), 0)
        if item is not None:
            self.subject_table.editItem(item)

    def _delete_all_subjects(self) -> None:
        if self.subject_table.rowCount() == 0:
            return
        reply = QMessageBox.question(
            self,
            "Remove All Subjects",
            "Remove every subject from the list?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        try:
            _delete_ui_state(LOCAL_SUBJECT_STATE_KEY)
        except Exception:
            return
        self.subject_table.blockSignals(True)
        try:
            self.subject_table.setRowCount(0)
        finally:
            self.subject_table.blockSignals(False)
        self._update_count_label()
        self._notify_parent_subjects_changed()

    def _import_subjects_from_csv(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Subjects CSV",
            "",
            "CSV files (*.csv);;All files (*)",
        )
        if not file_path:
            return

        path = Path(file_path)
        imported_subjects: list[str] = []
        try:
            if path.suffix.lower() != ".csv":
                raise ValueError("Please choose a CSV file.")
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle)
                for row in reader:
                    for value in row:
                        subject = str(value or "").strip()
                        if subject:
                            imported_subjects.append(subject)
            if len(imported_subjects) > 100:
                raise ValueError("CSV can contain at most 100 subjects.")
            if self.subject_table.rowCount() + len(imported_subjects) > MAX_SUBJECTS:
                raise ValueError("Total subjects cannot exceed 100.")
            for subject in imported_subjects:
                if len(subject) > 300:
                    raise ValueError("Each subject must be 300 characters or less.")
        except Exception:
            self.count_label.setText("Unable to import CSV")
            return

        if not imported_subjects:
            self.count_label.setText("No subjects found in CSV")
            return

        if self.subject_table.rowCount() >= MAX_SUBJECTS:
            self.count_label.setText(_subject_count_text(self.subject_table.rowCount()))
            return

        added = 0
        self._loading_subjects = True
        self.subject_table.blockSignals(True)
        try:
            current_rows = self._subject_rows()
            if self.subject_table.rowCount() + len(imported_subjects) > MAX_SUBJECTS:
                raise ValueError("Total subjects cannot exceed 100.")
            if len(current_rows) + len(imported_subjects) > MAX_SUBJECTS:
                raise ValueError("Total subjects cannot exceed 100.")
            for subject in imported_subjects:
                if len(subject) > 300:
                    raise ValueError("Each subject must be 300 characters or less.")
            rows = current_rows[:]
            for subject in imported_subjects:
                rows.append({"title": subject[:64] or "Subject", "subject": subject})
            self._apply_subject_rows(rows)
            added = len(imported_subjects)
        finally:
            self.subject_table.blockSignals(False)
            self._loading_subjects = False
        self._refresh_remove_buttons()
        self._update_count_label()
        self._notify_parent_subjects_changed()

    def _load_subjects(self) -> None:
        filtered_rows = self._subject_rows()
        selected_index = int(_load_ui_state(LOCAL_SUBJECT_STATE_KEY).get("selected_index") or -1)
        if not filtered_rows:
            filtered_rows = []
        self._loading_subjects = True
        self.subject_table.blockSignals(True)
        try:
            self._apply_subject_rows(filtered_rows, selected_index=selected_index)
        finally:
            self.subject_table.blockSignals(False)
            self._loading_subjects = False

        self._update_count_label()

    def _subject_rows(self) -> list[dict[str, object]]:
        payload = _load_ui_state(LOCAL_SUBJECT_STATE_KEY)
        rows = payload.get("subjects") or []
        result: list[dict[str, object]] = []
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                subject = str(row.get("subject") or row.get("title") or "").strip()
                if not subject:
                    continue
                result.append(
                    {
                        "title": str(row.get("title") or subject[:64] or "Subject"),
                        "subject": subject,
                    }
                )
        return result

    def _apply_subject_rows(self, rows: list[dict[str, object]], *, selected_index: int = -1) -> None:
        self.subject_table.setRowCount(0)
        for row in rows:
            row_index = self.subject_table.rowCount()
            self.subject_table.insertRow(row_index)
            item = QTableWidgetItem()
            title = str(row.get("title") or row.get("subject") or "Subject")
            subject = str(row.get("subject") or row.get("title") or "")
            self._set_item_data(item, None, title, subject, local_only=True, local_draft_id=None)
            self.subject_table.setItem(row_index, 0, item)
            self._set_row_remove_button(row_index)
        if self.subject_table.rowCount() > 0:
            if 0 <= selected_index < self.subject_table.rowCount():
                self.subject_table.setCurrentCell(selected_index, 0)
            else:
                self.subject_table.setCurrentCell(self.subject_table.rowCount() - 1, 0)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading_subjects:
            return
        if item is None:
            return
        row = self.subject_table.row(item)
        if row < 0 or self.subject_table.column(item) != 0:
            return
        self._save_subject_row(row, item.text().strip())

    def _on_cell_clicked(self, row: int, column: int) -> None:
        if self._loading_subjects or row < 0 or column != 0:
            return
        item = self.subject_table.item(row, 0)
        if item is None:
            return
        self.subject_table.editItem(item)

    def _save_subject_row(self, row: int, subject_text: str | None = None) -> None:
        if self._loading_subjects or row < 0 or row >= self.subject_table.rowCount():
            return
        item = self.subject_table.item(row, 0)
        if item is None:
            return
        subject = (subject_text if subject_text is not None else item.text()).strip()
        if not subject:
            return
        if len(subject) > 300:
            self.count_label.setText("Subject must be 300 characters or less")
            return
        if not self._table_item_record_id(item) and self.subject_table.rowCount() >= MAX_SUBJECTS:
            self.count_label.setText(_subject_count_text(self.subject_table.rowCount()))
            return
        title = subject[:64] or "Subject"
        try:
            self.subject_table.blockSignals(True)
            try:
                self._set_item_data(item, None, title, subject, local_only=True, local_draft_id=None)
            finally:
                self.subject_table.blockSignals(False)
            self._update_count_label()
            self._save_subject_state()
        except Exception:
            return

        self._notify_parent_subjects_changed()

    def _save_subject_state(self) -> None:
        rows: list[dict[str, object]] = []
        for row in range(self.subject_table.rowCount()):
            item = self.subject_table.item(row, 0)
            if item is None:
                continue
            subject = item.text().strip()
            if not subject:
                continue
            rows.append({"title": subject[:64] or "Subject", "subject": subject})
        _upsert_ui_state(
            LOCAL_SUBJECT_STATE_KEY,
            {
                "subjects": rows,
                "selected_index": self.subject_table.currentRow(),
            },
        )


class OutputOptionsDialog(QDialog):
    def __init__(self, parent=None, scale: float = 1.0):
        super().__init__(parent)
        self._scale = scale
        self.setWindowTitle("Export Options")
        self.setModal(True)
        self.setObjectName("outputDialog")
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        layout.addWidget(self._dialog_card("EXPORT FORMAT", [
            "PDF document",
            "Excel spreadsheet (XLSX)",
            "Excel template (XLTX)",
            "PowerPoint presentation (PPTX)",
            "PowerPoint slideshow (PPSX)",
            "Word document (DOCX)",
        ]))

        file_card = QFrame()
        file_card.setObjectName("dialogCard")
        file_layout = QVBoxLayout(file_card)
        file_layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        file_layout.setSpacing(_scaled_int(8, self._scale))
        title = QLabel("FILE NAME")
        title.setObjectName("sectionTitle")
        file_layout.addWidget(title)

        self.auto_name = QRadioButton("Auto-generate a unique name")
        self.custom_name = QRadioButton("Use a custom name:")
        self.auto_name.setChecked(True)
        file_layout.addWidget(self.auto_name)
        custom_row = QHBoxLayout()
        self.custom_name_input = QLineEdit()
        self.custom_name_input.setPlaceholderText("Enter file name")
        custom_row.addWidget(self.custom_name)
        custom_row.addWidget(self.custom_name_input, 1)
        custom_row.addWidget(QLabel(".pptx"))
        file_layout.addLayout(custom_row)
        layout.addWidget(file_card)

        image_card = QFrame()
        image_card.setObjectName("dialogCard")
        image_layout = QVBoxLayout(image_card)
        image_layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        image_layout.setSpacing(_scaled_int(8, self._scale))
        image_title = QLabel("IMAGE")
        image_title.setObjectName("sectionTitle")
        image_layout.addWidget(image_title)
        image_layout.addWidget(QLabel("Image format used to capture the preview before export."))
        image_layout.addWidget(QLabel("Supported formats: PNG, JPG, WEBP"))
        layout.addWidget(image_card)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.adjustSize()
        _center_dialog_on_app_window(self)

    def _dialog_card(self, title: str, options: list[str]) -> QFrame:
        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        card_layout.setSpacing(_scaled_int(8, self._scale))
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        card_layout.addWidget(title_label)
        for option in options:
            card_layout.addWidget(QRadioButton(option))
        return card


class DataTabSettingsDialog(QDialog):
    def __init__(self, parent=None, scale: float = 1.0, auto_delete_sent: bool = True):
        super().__init__(parent)
        self._scale = scale
        self.setWindowTitle("Customer Emails Settings")
        self.setModal(True)
        self.setObjectName("outputDialog")
        self.auto_delete_checkbox = QCheckBox("Automatically delete an email once it has been sent")
        self.auto_delete_checkbox.setChecked(bool(auto_delete_sent))
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        card_layout.setSpacing(_scaled_int(8, self._scale))
        title = QLabel("AUTO EMAIL DELETE")
        title.setObjectName("sectionTitle")
        card_layout.addWidget(title)
        hint = QLabel(
            "When enabled, each recipient is removed from the Customer Emails list right "
            "after its email is sent, so the list always shows only the addresses still "
            "waiting to be sent."
        )
        hint.setObjectName("sectionSubtitle")
        hint.setWordWrap(True)
        card_layout.addWidget(hint)
        card_layout.addWidget(self.auto_delete_checkbox)
        layout.addWidget(card)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.adjustSize()
        _center_dialog_on_app_window(self)


class SmtpTestDialog(QDialog):
    """Send one test email from a single SMTP credential using the current setup."""

    _EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    def __init__(self, parent=None, scale: float = 1.0, account_email: str = "", test_email: str = "", send_fn=None):
        super().__init__(parent)
        self._scale = scale
        self._send_fn = send_fn
        self.setWindowTitle(f"Send test — {account_email}")
        self.setModal(True)
        self.setObjectName("outputDialog")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, scale), _scaled_int(14, scale), _scaled_int(14, scale), _scaled_int(14, scale))
        layout.setSpacing(_scaled_int(10, scale))

        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(12, scale), _scaled_int(12, scale), _scaled_int(12, scale), _scaled_int(12, scale))
        card_layout.setSpacing(_scaled_int(8, scale))
        title = QLabel("SEND TEST EMAIL")
        title.setObjectName("sectionTitle")
        card_layout.addWidget(title)
        hint = QLabel(
            f"Sends one email from {account_email} using the current setup: sender name, "
            "subject, body and attachment (tags filled in)."
        )
        hint.setObjectName("sectionSubtitle")
        hint.setWordWrap(True)
        card_layout.addWidget(hint)
        self.email_input = QLineEdit(test_email)
        self.email_input.setPlaceholderText("Enter your email id")
        self.email_input.returnPressed.connect(self._send)
        card_layout.addWidget(self.email_input)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status_label.setVisible(False)
        card_layout.addWidget(self.status_label)
        layout.addWidget(card)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.send_button = buttons.addButton("Send test", QDialogButtonBox.ActionRole)
        self.send_button.setObjectName("primaryButton")
        self.send_button.clicked.connect(self._send)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setMinimumWidth(_scaled_int(420, scale))

    def _show_status(self, text: str, color: str) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")
        self.status_label.setVisible(True)

    def _send(self) -> None:
        email = self.email_input.text().strip()
        if not self._EMAIL.match(email):
            self._show_status("Enter a valid email address.", "#f48771")
            return
        if self._send_fn is None:
            return
        self.send_button.setEnabled(False)
        self.email_input.setEnabled(False)
        self._show_status(f"Sending test email to {email}…", "#9e9e9e")
        task = self._send_fn(email)
        if task is None:
            self.send_button.setEnabled(True)
            self.email_input.setEnabled(True)
            return
        task.succeeded.connect(lambda name, e=email: self._finished(f"Test email sent to {e}" + (f" as \"{name}\"" if name else "") + ".", "#89d185"))
        task.failed.connect(lambda message: self._finished(f"Test failed: {message}", "#f48771"))
        task.start()

    def _finished(self, text: str, color: str) -> None:
        try:
            self._show_status(text, color)
            self.send_button.setEnabled(True)
            self.email_input.setEnabled(True)
        except RuntimeError:
            pass  # dialog was closed before the send finished; the activity log has the result


class SmtpErrorsDialog(QDialog):
    """Every failed send attempt (and any lane-stopping error) for one SMTP credential."""

    def __init__(self, parent=None, scale: float = 1.0, account: "SmtpAccountHandle | None" = None):
        super().__init__(parent)
        self._scale = scale
        self.cleared = False
        email = (getattr(account, "account_email", "") or getattr(account, "title", "")) if account is not None else ""
        self.setWindowTitle(f"Errors — {email}")
        self.setModal(True)
        self.setObjectName("outputDialog")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, scale), _scaled_int(14, scale), _scaled_int(14, scale), _scaled_int(14, scale))
        layout.setSpacing(_scaled_int(10, scale))

        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(12, scale), _scaled_int(12, scale), _scaled_int(12, scale), _scaled_int(12, scale))
        card_layout.setSpacing(_scaled_int(8, scale))
        title = QLabel("SENDING ERRORS")
        title.setObjectName("sectionTitle")
        card_layout.addWidget(title)
        summary = QLabel(email)
        summary.setObjectName("sectionSubtitle")
        summary.setWordWrap(True)
        card_layout.addWidget(summary)
        if account is not None and account.halt_reason:
            halted = QLabel(f"Stopped sending: {account.halt_reason}")
            halted.setWordWrap(True)
            halted.setStyleSheet("color: #f48771;")
            card_layout.addWidget(halted)
        lines = [f"[{when}] {recipient}\n    {message}" for when, recipient, message in (account.errors if account else [])]
        self.text = QPlainTextEdit("\n\n".join(lines) if lines else "No errors recorded.")
        self.text.setReadOnly(True)
        self.text.setMinimumSize(_scaled_int(520, scale), _scaled_int(260, scale))
        card_layout.addWidget(self.text)
        layout.addWidget(card)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        copy_button = buttons.addButton("Copy", QDialogButtonBox.ActionRole)
        copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        clear_button = buttons.addButton("Clear errors", QDialogButtonBox.ResetRole)
        clear_button.setEnabled(bool(lines))
        clear_button.clicked.connect(self._clear)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _clear(self) -> None:
        self.cleared = True
        self.accept()


class SmtpConnectionDialog(QDialog):
    def __init__(self, parent=None, scale: float = 1.0, host: str = "", port: int = 587, security: str = "Auto"):
        super().__init__(parent)
        self._scale = scale
        self.setWindowTitle("SMTP Connection")
        self.setModal(True)
        self.setObjectName("outputDialog")
        self.host_input = QLineEdit(host)
        self.host_input.setPlaceholderText(smtp_sender.DEFAULT_HOST)
        self.host_input.setToolTip("SMTP server address, e.g. smtp.gmail.com")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(int(port))
        self.port_spin.setToolTip("587 for TLS (STARTTLS), 465 for SSL, 25 for plain")
        self.security_combo = QComboBox()
        self.security_combo.addItems(list(smtp_sender.SECURITY_OPTIONS))
        self.security_combo.setCurrentText(security)
        self.security_combo.setToolTip("Auto picks by port: 465 → SSL, 587 → TLS, others → TLS when available")
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        card_layout.setSpacing(_scaled_int(8, self._scale))
        title = QLabel("SMTP SERVER")
        title.setObjectName("sectionTitle")
        card_layout.addWidget(title)
        hint = QLabel("Every SMTP credential connects to this server when a campaign starts.")
        hint.setObjectName("sectionSubtitle")
        hint.setWordWrap(True)
        card_layout.addWidget(hint)
        form = QFormLayout()
        form.setSpacing(_scaled_int(8, self._scale))
        form.addRow("Server", self.host_input)
        form.addRow("Port", self.port_spin)
        form.addRow("Security", self.security_combo)
        card_layout.addLayout(form)
        layout.addWidget(card)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
        defaults_button = buttons.addButton("Restore defaults", QDialogButtonBox.ResetRole)
        defaults_button.setToolTip(f"{smtp_sender.DEFAULT_HOST} • {smtp_sender.DEFAULT_PORT} • Auto")
        defaults_button.clicked.connect(self._restore_defaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setMinimumWidth(_scaled_int(380, self._scale))

    def _restore_defaults(self) -> None:
        self.host_input.setText(smtp_sender.DEFAULT_HOST)
        self.port_spin.setValue(smtp_sender.DEFAULT_PORT)
        self.security_combo.setCurrentText("Auto")

    def values(self) -> tuple[str, int, str]:
        return (
            self.host_input.text().strip() or smtp_sender.DEFAULT_HOST,
            int(self.port_spin.value()),
            self.security_combo.currentText(),
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.adjustSize()
        _center_dialog_on_app_window(self)


class FileFormatDialog(QDialog):
    def __init__(
        self,
        parent=None,
        scale: float = 1.0,
        selected_format: str = "PDF document",
        file_name_mode: str = "auto",
        file_name_value: str = "",
    ):
        super().__init__(parent)
        self._scale = scale
        self._selected_format = selected_format
        self._file_name_mode = file_name_mode
        self._file_name_value = file_name_value
        self.setWindowTitle("Choose File Format")
        self.setModal(True)
        self.setObjectName("outputDialog")
        self._buttons: list[QCheckBox] = []
        self._random_checkbox: QCheckBox | None = None
        self.auto_name: QRadioButton | None = None
        self.custom_name: QRadioButton | None = None
        self.custom_name_input: QLineEdit | None = None
        self.file_extension_label: QLabel | None = None
        self._selected_formats_cache: list[str] = []
        self._build_ui()
        self._apply_initial_selection()
        self._wire_exclusive_selection()
        self._apply_initial_file_name_selection()
        self._sync_file_name_controls()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        card = QFrame()
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        card_layout.setSpacing(_scaled_int(8, self._scale))

        title = QLabel("FILE FORMAT")
        title.setObjectName("sectionTitle")
        card_layout.addWidget(title)
        supported = QLabel("Supported: PDF, DOCX, XLSX, XLTX, PPTX, PPSX")
        supported.setObjectName("sectionHint")
        supported.setWordWrap(True)
        card_layout.addWidget(supported)

        self._random_checkbox = QCheckBox("Random format")
        self._random_checkbox.setToolTip("Choose a random format from the selected file types")
        self._random_checkbox.toggled.connect(self._handle_random_toggled)
        card_layout.addWidget(self._random_checkbox)

        for label in [
            "PDF document",
            "Excel spreadsheet (XLSX)",
            "Excel template (XLTX)",
            "PowerPoint presentation (PPTX)",
            "PowerPoint slideshow (PPSX)",
            "Word document (DOCX)",
        ]:
            button = QCheckBox(label)
            if label == self._selected_format:
                button.setChecked(True)
            button.toggled.connect(self._handle_format_toggled)
            self._buttons.append(button)
            card_layout.addWidget(button)

        layout.addWidget(card)

        file_card = QFrame()
        file_card.setObjectName("dialogCard")
        file_layout = QVBoxLayout(file_card)
        file_layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        file_layout.setSpacing(_scaled_int(8, self._scale))

        file_title = QLabel("FILE NAME")
        file_title.setObjectName("sectionTitle")
        file_layout.addWidget(file_title)

        self.auto_name = QRadioButton("Auto-generate a unique name")
        self.custom_name = QRadioButton("Use a custom name")
        self.auto_name.setChecked(True)
        self.auto_name.toggled.connect(self._sync_file_name_controls)
        self.custom_name.toggled.connect(self._sync_file_name_controls)
        file_layout.addWidget(self.auto_name)

        custom_row = QHBoxLayout()
        custom_row.setContentsMargins(0, 0, 0, 0)
        custom_row.setSpacing(_scaled_int(8, self._scale))
        self.custom_name_input = QLineEdit()
        self.custom_name_input.setPlaceholderText("Enter file name or tags, e.g. report-$subject-$name")
        self.custom_name_input.setToolTip("Tags like $custom1, $subject, $name, and {{first_name}} are allowed")
        self.file_extension_label = QLabel(self._format_extension())
        custom_row.addWidget(self.custom_name)
        custom_row.addWidget(self.custom_name_input, 1)
        custom_row.addWidget(self.file_extension_label)
        file_layout.addLayout(custom_row)
        layout.addWidget(file_card)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _apply_initial_selection(self) -> None:
        if self._random_checkbox is None:
            return
        current = (self._selected_format or "").strip()
        if not current:
            return
        if current == "Random format":
            self._random_checkbox.setChecked(True)
            return
        current_values = {part.strip() for part in current.split(",") if part.strip()}
        for button in self._buttons:
            if button.text() in current_values:
                button.setChecked(True)

    def _wire_exclusive_selection(self) -> None:
        # Keep the random option mutually exclusive with specific file formats.
        if self._random_checkbox is not None:
            self._random_checkbox.setTristate(False)
        for button in self._buttons:
            button.setTristate(False)

    def _handle_random_toggled(self, checked: bool) -> None:
        if not checked:
            return
        for button in self._buttons:
            if button.isChecked():
                button.blockSignals(True)
                try:
                    button.setChecked(False)
                finally:
                    button.blockSignals(False)
        self._sync_file_name_controls()

    def _handle_format_toggled(self, checked: bool) -> None:
        if not checked or self._random_checkbox is None:
            return
        if self._random_checkbox.isChecked():
            self._random_checkbox.blockSignals(True)
            try:
                self._random_checkbox.setChecked(False)
            finally:
                self._random_checkbox.blockSignals(False)
        self._sync_file_name_controls()

    def selected_format(self) -> str:
        formats = self.selected_formats()
        if not formats and self._random_checkbox is not None and self._random_checkbox.isChecked():
            return "Random format"
        if not formats:
            return self._selected_format
        if len(formats) == 1:
            return formats[0]
        return ", ".join(formats)

    def selected_formats(self) -> list[str]:
        if self._random_checkbox is not None and self._random_checkbox.isChecked():
            return ["Random format"]
        selected = [button.text() for button in self._buttons if button.isChecked()]
        if selected:
            self._selected_formats_cache = list(selected)
            return selected
        if self._selected_formats_cache:
            return list(self._selected_formats_cache)
        current = (self._selected_format or "").strip()
        if not current:
            return []
        return [part.strip() for part in current.split(",") if part.strip()]

    def _format_extension(self) -> str:
        selected = self.selected_formats()
        if not selected or selected == ["Random format"]:
            return ".out"
        if len(selected) != 1:
            return ".out"
        mapping = {
            "PDF document": ".pdf",
            "Excel spreadsheet (XLSX)": ".xlsx",
            "Excel template (XLTX)": ".xltx",
            "PowerPoint presentation (PPTX)": ".pptx",
            "PowerPoint slideshow (PPSX)": ".ppsx",
            "Word document (DOCX)": ".docx",
        }
        return mapping.get(selected[0], ".out")

    def _sync_file_name_controls(self) -> None:
        auto_checked = bool(self.auto_name and self.auto_name.isChecked())
        if self.custom_name_input is not None:
            self.custom_name_input.setEnabled(not auto_checked)
        if self.file_extension_label is not None:
            selected = self.selected_formats()
            if not selected:
                label = ".out"
            elif selected == ["Random format"]:
                label = "Random"
            elif len(selected) == 1:
                label = self._format_extension()
            else:
                label = "Multiple"
            self.file_extension_label.setText(label)

    def _apply_initial_file_name_selection(self) -> None:
        if self.auto_name is None or self.custom_name is None:
            return
        if str(self._file_name_mode or "").strip().lower() == "custom":
            self.custom_name.setChecked(True)
            if self.custom_name_input is not None:
                self.custom_name_input.setText(self._file_name_value)
        else:
            self.auto_name.setChecked(True)
            if self.custom_name_input is not None and self._file_name_value:
                self.custom_name_input.setText(self._file_name_value)

    def uses_custom_file_name(self) -> bool:
        return bool(self.custom_name and self.custom_name.isChecked())

    def selected_file_name_base(self, default_base: str) -> str:
        if self.uses_custom_file_name():
            custom_value = ""
            if self.custom_name_input is not None:
                custom_value = self.custom_name_input.text().strip()
            return custom_value or default_base
        return default_base


class _BackgroundTask(QObject):
    """Runs one blocking callable on a plain thread and reports back on the
    Qt main thread (the signals are queued across threads automatically,
    since this QObject lives on the thread that created it)."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], object], parent: QObject | None = None):
        super().__init__(parent)
        self._fn = fn

    def start(self) -> None:
        threading.Thread(target=self._run, name="ezymailer-preview-task", daemon=True).start()

    def _run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:
            self.failed.emit(str(exc) or exc.__class__.__name__)
            return
        self.succeeded.emit(result)


class NativeWebPreviewWidget(QWidget):
    """Embeds macOS's native WebKit engine (same engine as Safari/Mail)
    directly inside a Qt widget for the HTML preview dialog — real,
    standards-compliant rendering (flexbox/grid/gradients/tables), without
    bundling a second copy of Chromium into the app just for this (see
    QWebEngineView, reverted for doubling the app's install size) and
    without opening it as a separate OS window (see the subprocess
    approach, reverted for not looking like part of the app).

    Embedding a native NSView inside a Qt-hosted NSView on macOS needs the
    three non-default widget attributes set in __init__ below — without
    them, Qt's own compositing paints over the embedded WKWebView every
    frame, leaving it blank. Confirmed by live testing, not documentation.

    Without WebKit (Windows), the page is rendered to an image by
    `image_renderer` — the same headless Chromium that renders the real
    attachment — and shown in a scroll area. If that isn't available
    (Chromium not downloaded yet, or the render fails), it falls back to
    Qt's own basic HTML viewer so the preview is never blank.
    """

    def __init__(self, parent: QWidget | None = None, image_renderer: Callable[[str], bytes] | None = None):
        super().__init__(parent)
        self._web_view = None
        self._pending_html: str | None = None
        self._image_renderer = image_renderer
        self._render_generation = 0
        self._render_tasks: list[_BackgroundTask] = []
        self._pixmap: QPixmap | None = None
        self._zoom = 1.0
        if _NATIVE_WEBVIEW_AVAILABLE:
            self.setAttribute(Qt.WA_NativeWindow, True)
            self.setAttribute(Qt.WA_PaintOnScreen, True)
            self.setAttribute(Qt.WA_NoSystemBackground, True)
            self.setAutoFillBackground(False)
            return

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._status_label = QLabel("")
        self._status_label.setObjectName("previewMeta")
        self._status_label.setWordWrap(True)
        self._status_label.setVisible(False)
        layout.addWidget(self._status_label)
        self._image_label = QLabel()
        self._image_label.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self._image_scroll = QScrollArea()
        self._image_scroll.setWidget(self._image_label)
        self._image_scroll.setWidgetResizable(False)
        self._image_scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self._image_scroll.setStyleSheet("QScrollArea { background: #ffffff; border: none; }")
        layout.addWidget(self._image_scroll, 1)
        self._text_browser = QTextBrowser()
        self._text_browser.setOpenExternalLinks(False)
        self._text_browser.setVisible(False)
        layout.addWidget(self._text_browser, 1)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if _NATIVE_WEBVIEW_AVAILABLE and self._web_view is None:
            self._embed_web_view()

    def _embed_web_view(self) -> None:
        try:
            ns_view = objc.objc_object(c_void_p=int(self.winId()))
            web_view = WKWebView.alloc().initWithFrame_(ns_view.bounds())
            web_view.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
            ns_view.addSubview_(web_view)
            self._web_view = web_view
            if self._pending_html is not None:
                web_view.loadHTMLString_baseURL_(self._pending_html, None)
                self._pending_html = None
        except Exception:
            self._web_view = None

    def load_html(self, html: str) -> None:
        if not _NATIVE_WEBVIEW_AVAILABLE:
            self._render_as_image(html or "")
            return
        if self._web_view is not None:
            self._web_view.loadHTMLString_baseURL_(html or "", None)
        else:
            self._pending_html = html

    def _render_as_image(self, html: str) -> None:
        self._render_generation += 1
        if self._image_renderer is None:
            self._show_text_fallback(html, "")
            return
        generation = self._render_generation
        self._status_label.setText("Rendering preview…")
        self._status_label.setVisible(True)
        task = _BackgroundTask(lambda: self._image_renderer(html), self)
        self._render_tasks.append(task)

        def done(result: object, g: int = generation, t: _BackgroundTask = task) -> None:
            self._render_tasks.remove(t)
            if g != self._render_generation:
                return
            pixmap = QPixmap()
            if not isinstance(result, (bytes, bytearray)) or not pixmap.loadFromData(bytes(result)):
                self._show_text_fallback(html, "Showing a simplified preview (image render failed).")
                return
            self._pixmap = pixmap
            self._status_label.setVisible(False)
            self._text_browser.setVisible(False)
            self._image_scroll.setVisible(True)
            self._apply_image_zoom()

        def failed(message: str, g: int = generation, t: _BackgroundTask = task) -> None:
            self._render_tasks.remove(t)
            if g == self._render_generation:
                self._show_text_fallback(html, f"Showing a simplified preview — full rendering is unavailable: {message}")

        task.succeeded.connect(done)
        task.failed.connect(failed)
        task.start()

    def _show_text_fallback(self, html: str, message: str) -> None:
        self._pixmap = None
        self._status_label.setText(message)
        self._status_label.setVisible(bool(message))
        self._image_scroll.setVisible(False)
        self._text_browser.setHtml(html)
        self._text_browser.setVisible(True)

    def _apply_image_zoom(self) -> None:
        if self._pixmap is None:
            return
        # The render is taken at up to 2400px wide; fit it to the viewport
        # width at 100% so it reads like the page, then scale from there.
        # Always leave room for the vertical scrollbar, which appears only
        # after the (tall) image is set and would otherwise force a
        # horizontal one.
        viewport_width = max(200, self._image_scroll.width() - self._image_scroll.verticalScrollBar().sizeHint().width() - 4)
        target_width = max(100, int(min(self._pixmap.width(), viewport_width) * self._zoom))
        scaled = self._pixmap.scaledToWidth(target_width, Qt.SmoothTransformation)
        self._image_label.setPixmap(scaled)
        self._image_label.resize(scaled.size())

    def set_zoom(self, factor: float) -> None:
        if not _NATIVE_WEBVIEW_AVAILABLE:
            self._zoom = factor
            self._apply_image_zoom()
            font = self._text_browser.font()
            font.setPointSizeF(max(6.0, 10.0 * factor))
            self._text_browser.setFont(font)
            return
        if self._web_view is not None:
            try:
                self._web_view.setPageZoom_(factor)
            except Exception:
                pass

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not _NATIVE_WEBVIEW_AVAILABLE:
            self._apply_image_zoom()
            return
        if self._web_view is not None:
            try:
                ns_view = objc.objc_object(c_void_p=int(self.winId()))
                self._web_view.setFrame_(ns_view.bounds())
            except Exception:
                pass


class HtmlPreviewDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        title: str,
        html: str,
        source_label: str = "",
        scale: float = 1.0,
        *,
        raw_html: str | None = None,
        ai_enabled: Callable[[], bool] | None = None,
        design_with_ai: Callable[[str, str], str] | None = None,
        on_save: Callable[[str], None] | None = None,
        image_renderer: Callable[[str], bytes] | None = None,
        on_download: Callable[[str], None] | None = None,
    ):
        super().__init__(parent)
        self._scale = scale
        self._image_renderer = image_renderer
        self._on_download = on_download
        self.setModal(False)
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setObjectName("previewDialog")
        self._source_html = html
        # The raw, un-substituted template source (tags like {{name}} intact).
        # Design with AI edits and Save always operate on this, never on the
        # tag-substituted preview, so a save can never bake sample values in.
        self._raw_html = raw_html if raw_html is not None else html
        self._source_visible = False
        self._zoom_factor = 1.0
        self._ai_enabled_check = ai_enabled
        self._design_with_ai = design_with_ai
        self._on_save = on_save
        self._ai_busy = False
        self._build_ui(title, source_label, html)

    def _build_ui(self, title: str, source_label: str, html: str) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        card = QFrame()
        card.setObjectName("previewCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(_scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale), _scaled_int(14, self._scale))
        card_layout.setSpacing(_scaled_int(10, self._scale))

        header_row = QHBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        header_row.addWidget(title_label)
        header_row.addStretch()

        design_ai_button = QPushButton("Design with AI")
        design_ai_button.setObjectName("secondaryButton")
        design_ai_button.setFixedHeight(_scaled_int(28, self._scale))
        design_ai_button.clicked.connect(self._design_with_ai_clicked)
        design_ai_button.setVisible(self._design_with_ai is not None and self._on_save is not None)
        self.design_ai_button = design_ai_button
        header_row.addWidget(design_ai_button)

        reload_button = QPushButton("Reload")
        reload_button.setObjectName("secondaryButton")
        reload_button.setFixedHeight(_scaled_int(28, self._scale))
        reload_button.setToolTip("Reload the preview from the current HTML source")
        reload_button.clicked.connect(self._reload_preview)

        source_button = QPushButton("Source")
        source_button.setObjectName("secondaryButton")
        source_button.setFixedHeight(_scaled_int(28, self._scale))
        source_button.setCheckable(True)
        source_button.setToolTip("Show or hide the raw HTML source")
        source_button.clicked.connect(self._toggle_source_view)
        self.source_button = source_button

        zoom_out_button = QPushButton("A-")
        zoom_out_button.setObjectName("secondaryButton")
        zoom_out_button.setFixedHeight(_scaled_int(28, self._scale))
        zoom_out_button.setToolTip("Zoom out the rendered preview")
        zoom_out_button.clicked.connect(lambda: self._zoom_preview(-1))

        zoom_reset_button = QPushButton("100%")
        zoom_reset_button.setObjectName("secondaryButton")
        zoom_reset_button.setFixedHeight(_scaled_int(28, self._scale))
        zoom_reset_button.setToolTip("Reset the preview zoom level")
        zoom_reset_button.clicked.connect(self._reset_zoom)

        zoom_in_button = QPushButton("A+")
        zoom_in_button.setObjectName("secondaryButton")
        zoom_in_button.setFixedHeight(_scaled_int(28, self._scale))
        zoom_in_button.setToolTip("Zoom in the rendered preview")
        zoom_in_button.clicked.connect(lambda: self._zoom_preview(1))

        for button in (reload_button, source_button, zoom_out_button, zoom_reset_button, zoom_in_button):
            header_row.addWidget(button)

        download_button = QPushButton("Download PDF")
        download_button.setObjectName("primaryButton")
        download_button.setFixedHeight(_scaled_int(28, self._scale))
        download_button.setToolTip("Save this preview as the exact PDF that gets attached when sending")
        download_button.clicked.connect(self._download_clicked)
        download_button.setVisible(self._on_download is not None)
        self.download_button = download_button
        header_row.addWidget(download_button)

        save_button = QPushButton("Save")
        save_button.setObjectName("primaryButton")
        save_button.setFixedHeight(_scaled_int(28, self._scale))
        save_button.setToolTip("Save the AI-redesigned HTML back to the editor")
        save_button.clicked.connect(self._save_clicked)
        save_button.setVisible(False)
        self.save_button = save_button
        header_row.addWidget(save_button)

        close_button = QPushButton("Close")
        close_button.setObjectName("secondaryButton")
        close_button.setFixedHeight(_scaled_int(28, self._scale))
        close_button.clicked.connect(self.close)
        header_row.addWidget(close_button)
        card_layout.addLayout(header_row)

        self._refresh_ai_button_state()

        if source_label:
            meta_label = QLabel(source_label)
            meta_label.setObjectName("previewMeta")
            meta_label.setWordWrap(True)
            card_layout.addWidget(meta_label)

        self.preview_browser = NativeWebPreviewWidget(image_renderer=self._image_renderer)
        self.preview_browser.setObjectName("previewBrowser")
        self.preview_browser.load_html(html)
        card_layout.addWidget(self.preview_browser, 1)

        self.source_view = QTextEdit()
        self.source_view.setObjectName("sourceEditor")
        self.source_view.setReadOnly(True)
        self.source_view.setPlainText(html)
        self.source_view.setVisible(False)
        self.source_view.setMinimumHeight(_scaled_int(180, self._scale))
        card_layout.addWidget(self.source_view)

        layout.addWidget(card)
        self.resize(_scaled_int(920, self._scale), _scaled_int(680, self._scale))

    def _reload_preview(self) -> None:
        self.preview_browser.load_html(self._source_html)
        self.source_view.setPlainText(self._source_html)

    def _toggle_source_view(self, checked: bool) -> None:
        self._source_visible = checked
        self.source_view.setVisible(checked)

    def _refresh_ai_button_state(self) -> None:
        if not hasattr(self, "design_ai_button"):
            return
        available = self._design_with_ai is not None and self._on_save is not None
        self.design_ai_button.setVisible(available)
        if not available:
            return
        connected = bool(self._ai_enabled_check and self._ai_enabled_check())
        self.design_ai_button.setEnabled(connected and not self._ai_busy)
        self.design_ai_button.setToolTip(
            "Ask AI to redesign this content" if connected else "Connect an AI provider first"
        )

    def notify_ai_connection_changed(self) -> None:
        """Called by the controller whenever AI connect/disconnect happens."""
        self._refresh_ai_button_state()

    def _design_with_ai_clicked(self) -> None:
        if self._design_with_ai is None or self._ai_busy:
            return
        instructions, ok = QInputDialog.getMultiLineText(
            self,
            "Design with AI",
            "Describe the design changes you want. Only what you describe here will change.",
        )
        if not ok or not instructions.strip():
            return

        self._ai_busy = True
        self._refresh_ai_button_state()
        self.design_ai_button.setText("Designing…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            new_html = self._design_with_ai(self._raw_html, instructions.strip())
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self._ai_busy = False
            self.design_ai_button.setText("Design with AI")
            self._refresh_ai_button_state()
            QMessageBox.warning(self, "Design with AI failed", str(exc))
            return

        QApplication.restoreOverrideCursor()
        self._ai_busy = False
        self.design_ai_button.setText("Design with AI")
        self._refresh_ai_button_state()

        self._raw_html = new_html
        self._source_html = new_html
        self.preview_browser.load_html(new_html)
        self.source_view.setPlainText(new_html)
        self.source_view.setVisible(True)
        self.source_button.setChecked(True)
        self._source_visible = True
        self.save_button.setVisible(True)

    def _save_clicked(self) -> None:
        if self._on_save is None:
            return
        try:
            self._on_save(self._raw_html)
        except Exception as exc:
            QMessageBox.warning(self, "Save failed", str(exc))
            return
        self.save_button.setVisible(False)

    def _download_clicked(self) -> None:
        if self._on_download is not None:
            self._on_download(self._source_html)

    def _zoom_preview(self, step: int) -> None:
        self._zoom_factor = min(3.0, max(0.25, self._zoom_factor + step * 0.1))
        self.preview_browser.set_zoom(self._zoom_factor)

    def _reset_zoom(self) -> None:
        self._zoom_factor = 1.0
        self.preview_browser.set_zoom(1.0)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # No adjustSize() here: NativeWebPreviewWidget has no meaningful
        # sizeHint of its own (it's a native NSView, not a normal Qt widget),
        # so adjustSize() would shrink the whole dialog down to just its
        # header — the explicit resize() in _build_ui is the real size we
        # want; only centering happens here.
        _center_dialog_on_app_window(self)


class LoginPage(QWidget):
    def __init__(self, on_login, scale: float = 1.0):
        super().__init__()
        self.on_login = on_login
        self._scale = scale
        self.username_input = QLineEdit()
        self.password_input = QLineEdit()
        self.error_label = QLabel("")
        self.login_button = QPushButton("Sign In")
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(_scaled_int(10, self._scale), _scaled_int(10, self._scale), _scaled_int(10, self._scale), _scaled_int(10, self._scale))
        root.setSpacing(0)

        shell = QFrame()
        shell.setObjectName("loginShell")
        shell.setFixedWidth(_scaled_int(380, self._scale))
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(_scaled_int(20, self._scale), _scaled_int(20, self._scale), _scaled_int(20, self._scale), _scaled_int(20, self._scale))
        shell_layout.setSpacing(_scaled_int(10, self._scale))

        header = QHBoxLayout()
        header.setSpacing(_scaled_int(8, self._scale))
        logo = AnimatedLogoBadge(scale=self._scale)
        logo.setFixedSize(_scaled_int(42, self._scale), _scaled_int(42, self._scale))

        title_block = QVBoxLayout()
        title_block.setSpacing(0)
        brand = QLabel("EzySMTP")
        brand.setObjectName("loginAppName")
        kicker = QLabel("AI Automation Workspace")
        kicker.setObjectName("loginKicker")
        title_block.addWidget(brand)
        title_block.addWidget(kicker)

        header.addStretch()
        header.addWidget(logo)
        header.addLayout(title_block)
        header.addStretch()

        intro = QLabel("Sign in to continue")
        intro.setObjectName("loginTitle")
        intro.setAlignment(Qt.AlignCenter)

        subtitle = QLabel("Secure sign in.")
        subtitle.setObjectName("loginSubtitle")
        subtitle.setAlignment(Qt.AlignCenter)
        subtitle.setWordWrap(True)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        form.setFormAlignment(Qt.AlignTop)
        form.setHorizontalSpacing(_scaled_int(10, self._scale))
        form.setVerticalSpacing(_scaled_int(8, self._scale))

        self.username_input.setPlaceholderText("Username")
        self.username_input.setText("")
        self.username_input.setToolTip("Enter your login username")
        self.password_input.setPlaceholderText("Password")
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setText("")
        self.password_input.setToolTip("Enter your login password")
        for field in (self.username_input, self.password_input):
            field.setMinimumHeight(_scaled_int(32, self._scale))
            field.setMinimumWidth(_scaled_int(220, self._scale))

        form.addRow("Username", self.username_input)
        form.addRow("Password", self.password_input)

        self.error_label.setObjectName("loginError")
        self.error_label.setWordWrap(True)
        self.error_label.setAlignment(Qt.AlignCenter)

        self.login_button.setObjectName("primaryButton")
        self.login_button.setMinimumHeight(_scaled_int(36, self._scale))
        self.login_button.clicked.connect(lambda: self._attempt_login())
        self.login_button.setToolTip("Authenticate and open the workspace")

        shell_layout.addLayout(header)
        shell_layout.addWidget(intro)
        shell_layout.addWidget(subtitle)
        shell_layout.addLayout(form)
        shell_layout.addWidget(self.error_label)
        shell_layout.addWidget(self.login_button)

        root.addWidget(shell, alignment=Qt.AlignHCenter)

        self.username_input.returnPressed.connect(self._attempt_login)
        self.password_input.returnPressed.connect(self._attempt_login)

    def _show_login_error(self, message: str, title: str = "Login failed") -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        QApplication.processEvents()
        QMessageBox.warning(self, title, message)

    def _set_busy(self, busy: bool) -> None:
        self.username_input.setEnabled(not busy)
        self.password_input.setEnabled(not busy)
        self.login_button.setEnabled(not busy)
        self.login_button.setText("Signing In..." if busy else "Sign In")
        if busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        else:
            QApplication.restoreOverrideCursor()

    def _attempt_login(self) -> None:
        username = self.username_input.text().strip()
        password = self.password_input.text()

        if not username or not password:
            self._show_login_error("Please enter both a username and password.")
            return
        if re.search(r"\s", username):
            self._show_login_error("Username cannot contain whitespace.")
            return

        self.error_label.setText("")
        self._set_busy(True)
        QApplication.processEvents()
        payload: dict[str, object] | None = None
        try:
            payload = api_login(
                username,
                password,
                timeout=15.0,
                device_fingerprint=_device_fingerprint(),
                device_name=_device_name(),
            )
        except urllib.error.HTTPError as exc:
            message = "The username or password is incorrect."
            retry_with_force = False
            try:
                error_payload = json.loads(exc.read().decode("utf-8"))
                if exc.code == 409:
                    message = str(
                        error_payload.get("detail", {}).get("message")
                        if isinstance(error_payload.get("detail"), dict)
                        else error_payload.get("detail", message)
                    )
                    retry_with_force = True
                else:
                    detail = error_payload.get("detail")
                    if isinstance(detail, dict):
                        message = str(detail.get("error") or detail.get("message") or message)
                    else:
                        message = str(detail or message)
            except Exception:
                pass
            if not retry_with_force:
                self._show_login_error(message)
                return
            reply = QMessageBox.question(
                self,
                "Logged in on another device",
                (
                    f"{message}\n\n"
                    "If you continue, the other device will be logged out, "
                    "and this device will reload the campaign workspace from the dedicated database."
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                self._show_login_error("Login cancelled.")
                return
            try:
                payload = api_login(
                    username,
                    password,
                    timeout=15.0,
                    device_fingerprint=_device_fingerprint(),
                    device_name=_device_name(),
                    force_logout_other_device=True,
                )
            except urllib.error.HTTPError as retry_exc:
                retry_message = "The username or password is incorrect."
                try:
                    retry_payload = json.loads(retry_exc.read().decode("utf-8"))
                    detail = retry_payload.get("detail")
                    if isinstance(detail, dict):
                        retry_message = str(detail.get("error") or detail.get("message") or retry_message)
                    else:
                        retry_message = str(detail or retry_message)
                except Exception:
                    pass
                self._show_login_error(retry_message)
                return
            except Exception:
                self._show_login_error("Unable to reach the admin login API.", "Connection error")
                return
            # The forced retry succeeded: fall through and open the
            # workspace now instead of making the user click Sign In again.
        except Exception:
            self._show_login_error("Unable to reach the admin login API.", "Connection error")
            return
        finally:
            self._set_busy(False)

        if payload is None:
            return
        if not payload.get("ok"):
            self._show_login_error(str(payload.get("error", "Login failed.")))
            return
        user = payload.get("user") or {}
        self.on_login(
            str(user.get("username", username)),
            str(payload.get("access_token", "")),
            str(user.get("role", "")),
            True,
        )


class LineNumberArea(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:
        self.editor.paint_line_numbers(event)


class LineNumberPlainTextEdit(QPlainTextEdit):
    """Plain-text editor with a synchronized line-number gutter."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.line_number_area = LineNumberArea(self)
        self.blockCountChanged.connect(self._update_line_number_area_width)
        self.updateRequest.connect(self._update_line_number_area)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self._update_line_number_area_width(0)
        self._highlight_current_line()

    def line_number_area_width(self) -> int:
        digits = len(str(max(1, self.blockCount())))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_line_number_area_width(self, _new_block_count: int) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def _update_line_number_area(self, rect, dy: int) -> None:
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), self.line_number_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_line_number_area_width(0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.line_number_area.setGeometry(
            0,
            0,
            self.line_number_area_width(),
            self.height(),
        )

    def _highlight_current_line(self) -> None:
        extra = QTextEdit.ExtraSelection()
        light = self.palette().base().color().lightness() > 150
        extra.format.setBackground(QColor("#eef2f7" if light else "#2a2d2e"))
        extra.format.setProperty(QTextFormat.FullWidthSelection, True)
        extra.cursor = self.textCursor()
        extra.cursor.clearSelection()
        self.setExtraSelections([extra])
        self.line_number_area.update()

    def paint_line_numbers(self, event) -> None:
        painter = QPainter(self.line_number_area)
        light = self.palette().base().color().lightness() > 150
        painter.fillRect(event.rect(), QColor("#eef2f7" if light else "#181818"))
        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = int(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + int(self.blockBoundingRect(block).height())
        current_block = self.textCursor().blockNumber()

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if block_number == current_block:
                    painter.setPen(QColor("#1f2937" if light else "#d4d4d4"))
                else:
                    painter.setPen(QColor("#64748b" if light else "#858585"))
                if block_number == current_block:
                    painter.setFont(QFont(self.font().family(), self.font().pointSize(), QFont.Bold))
                else:
                    painter.setFont(self.font())
                painter.drawText(
                    0,
                    top,
                    self.line_number_area.width() - 5,
                    int(self.fontMetrics().height()),
                    Qt.AlignRight,
                    str(block_number + 1),
                )
            block = block.next()
            top = bottom
            bottom = top + int(self.blockBoundingRect(block).height())
            block_number += 1


# Fixed wordlist for the $word12 / $word24 dynamic tags. Words are chosen
# from this list with `secrets.choice` (CSPRNG), never `random`.
_DYNAMIC_TAG_WORDLIST: tuple[str, ...] = (
    "orbit", "maple", "quiet", "amber", "cobalt", "delta", "ember", "frost",
    "grove", "haven", "ionic", "juniper", "kestrel", "lumen", "meadow", "nectar",
    "onyx", "prairie", "quartz", "raven", "summit", "tundra", "umbra", "velvet",
    "willow", "xenon", "yarrow", "zephyr", "anchor", "birch", "cedar", "dune",
    "echo", "falcon", "granite", "harbor", "indigo", "jasper", "karst", "lagoon",
    "marsh", "nimbus", "opal", "pebble", "quill", "ridge", "slate", "thicket",
    "urban", "valley", "wharf", "yonder", "zenith", "alder", "basalt", "canyon",
    "drift", "estuary", "fjord", "glacier", "hollow", "islet", "jungle", "knoll",
    "ledge", "moor", "north", "outcrop", "plateau", "quay", "reef", "shoal",
    "trail", "upland", "vista", "wetland", "aspen", "bluff", "coast", "eddy",
    "elm", "field", "gorge", "highland", "inlet", "jetty", "knot", "lake",
    "mesa", "notch", "oasis", "peak", "quarry", "ravine", "sound", "timber",
    "vale", "wood", "yard", "zone", "arch", "bay", "cliff", "dale",
)

# Base tokens eligible for a "$L<name>" (forced lowercase) / "$U<name>"
# (forced uppercase) variant — see _generate_random_tag_value.
_CASE_VARIANT_BASE_TOKENS = frozenset(
    {"$hex8", "$hex16", "$token16", "$token32", "$uuid", "$word12", "$word24"}
)

# Small curated label/name pools with no OS-provided equivalent — shared
# constants so _generate_random_tag_value (single-sample preview) and the
# per-campaign _UniquePicker pool (see _campaign_task_factory) draw from
# exactly the same values.
_TAG_LAST_NAMES: tuple[str, ...] = ("Johnson", "Patel", "Smith", "Brown", "Lee", "Walker", "Garcia", "Kim")
_TAG_ORDER_LABELS: tuple[str, ...] = ("Order No", "Receipt No", "Invoice No", "Reference No", "Confirmation No", "Ticket No")
_TAG_PRODUCT_LABELS: tuple[str, ...] = ("Service", "Product", "Plan", "Subscription", "Package", "Membership")
_TAG_DURATION_LABELS: tuple[str, ...] = ("Duration", "Validity", "Term", "Coverage", "Tenure", "Period")
_TAG_RESPTIME_LABELS: tuple[str, ...] = (
    "Up to 24 hours", "Within 1 business day", "Up to 48 hours",
    "Within 2 hours", "Same day", "Up to 72 hours",
)
_TAG_TOTAL_LABELS: tuple[str, ...] = ("Total", "Amount Due", "Balance", "Value", "Grand Total", "Sum")

# Real, well-known global companies across tech, finance, retail, auto,
# airlines, energy, pharma, media and more — for the $company sample tag.
# There's no OS-provided company database (unlike names/cities/words), so
# this is a hand-curated list, kept wide-ranging on purpose for variety.
_TAG_COMPANY_NAMES: tuple[str, ...] = (
    "Google", "Apple", "Microsoft", "Amazon", "Meta", "Netflix", "Tesla", "IBM",
    "Oracle", "Intel", "Nvidia", "Samsung", "Sony", "LG Electronics", "Adobe",
    "Salesforce", "SAP", "Cisco", "Dell", "HP", "Lenovo", "Xiaomi", "Huawei",
    "ByteDance", "Tencent", "Alibaba", "Baidu", "Spotify", "Uber", "Airbnb",
    "Snap", "PayPal", "Block", "Shopify", "Zoom", "Slack", "Dropbox",
    "Atlassian", "Palantir", "ServiceNow", "Workday", "Twilio", "Stripe",
    "JPMorgan Chase", "Goldman Sachs", "Morgan Stanley", "Bank of America",
    "Citigroup", "Wells Fargo", "HSBC", "Barclays", "Deutsche Bank", "UBS",
    "Visa", "Mastercard", "American Express", "BlackRock", "Vanguard", "Fidelity",
    "Walmart", "Target", "Costco", "The Home Depot", "IKEA", "Zara", "H&M",
    "Nike", "Adidas", "Puma", "Under Armour", "Starbucks", "McDonald's", "KFC",
    "Subway", "Coca-Cola", "PepsiCo", "Nestle", "Unilever", "Procter & Gamble",
    "Colgate-Palmolive", "L'Oreal", "Johnson & Johnson",
    "Toyota", "Honda", "Ford", "General Motors", "Volkswagen", "BMW",
    "Mercedes-Benz", "Audi", "Hyundai", "Kia", "Nissan", "Ferrari", "Porsche",
    "Volvo", "Tata Motors",
    "Delta Air Lines", "United Airlines", "American Airlines", "Emirates",
    "Qatar Airways", "Lufthansa", "British Airways", "Singapore Airlines",
    "Air France",
    "AT&T", "Verizon", "T-Mobile", "Vodafone", "Orange", "Deutsche Telekom",
    "China Mobile",
    "ExxonMobil", "Chevron", "Shell", "BP", "TotalEnergies",
    "General Electric", "Siemens", "Honeywell", "3M", "Boeing", "Airbus",
    "Lockheed Martin",
    "Pfizer", "Moderna", "Roche", "Novartis", "AstraZeneca", "Merck",
    "GlaxoSmithKline", "Sanofi",
    "Disney", "Warner Bros. Discovery", "Comcast", "Paramount", "Sony Pictures",
)

# Spanish given names + surnames for the $spanishname tag. Stock macOS/Windows
# ship no Spanish name list (macOS's /usr/share/dict/propernames is English
# only), so these are built in. A full name is "<given> <surname> <surname>"
# (Spanish naming convention); _spanish_name_pool() below pairs every given
# name with every surname, so the pool is far larger than 2,000 names.
_TAG_SPANISH_FIRST_NAMES: tuple[str, ...] = tuple(dict.fromkeys((
    # Female
    "María", "Carmen", "Josefa", "Isabel", "Ana", "Dolores", "Pilar", "Teresa", "Lucía", "Laura",
    "Marta", "Cristina", "Elena", "Paula", "Sara", "Raquel", "Rosa", "Antonia", "Francisca", "Concepción",
    "Mercedes", "Rocío", "Beatriz", "Silvia", "Patricia", "Julia", "Irene", "Alba", "Andrea", "Natalia",
    "Sofía", "Valentina", "Camila", "Isabella", "Daniela", "Gabriela", "Mariana", "Carolina", "Fernanda", "Paola",
    "Verónica", "Claudia", "Adriana", "Alejandra", "Angélica", "Bárbara", "Carla", "Diana", "Eva", "Inés",
    "Lorena", "Manuela", "Marina", "Mónica", "Nuria", "Olivia", "Pamela", "Rebeca", "Susana", "Tamara",
    "Victoria", "Ximena", "Yolanda", "Amparo", "Araceli", "Aurora", "Blanca", "Catalina", "Clara", "Consuelo",
    "Débora", "Elisa", "Emilia", "Esperanza", "Estela", "Fabiola", "Gloria", "Graciela", "Guadalupe", "Inmaculada",
    "Jimena", "Karina", "Leticia", "Lidia", "Lourdes", "Luisa", "Magdalena", "Margarita", "Milagros", "Miriam",
    "Noelia", "Ofelia", "Piedad", "Regina", "Renata", "Rosario", "Salomé", "Soledad", "Sonia", "Trinidad",
    "Valeria", "Vanesa", "Viviana", "Zulema", "Abril", "Agustina", "Alicia", "Almudena", "Anabel", "Belén",
    "Brenda", "Candela", "Celia", "Cecilia", "Dayana", "Delia", "Denise", "Dulce", "Edith", "Elvira",
    "Emma", "Erika", "Evelyn", "Flor", "Genoveva", "Helena", "Ivana", "Jazmín", "Jessica", "Joana",
    "Judith", "Julieta", "Kiara", "Laia", "Leonor", "Liliana", "Lola", "Lucrecia", "Luz", "Macarena",
    "Maite", "Malena", "Marisol", "Marisa", "Matilde", "Micaela", "Montserrat", "Nadia", "Nerea", "Nicole",
    "Noemí", "Paloma", "Priscila", "Rafaela", "Rita", "Roxana", "Sabrina", "Selena", "Tatiana", "Úrsula",
    "Vera", "Yesenia", "Yasmín", "Zoe",
    # Male
    "José", "Antonio", "Manuel", "Francisco", "Juan", "David", "Javier", "Daniel", "Carlos", "Miguel",
    "Rafael", "Pedro", "Ángel", "Alejandro", "Fernando", "Luis", "Sergio", "Pablo", "Jorge", "Alberto",
    "Álvaro", "Adrián", "Diego", "Andrés", "Rubén", "Enrique", "Ramón", "Vicente", "Ignacio", "Iván",
    "Óscar", "Raúl", "Víctor", "Marcos", "Mario", "Santiago", "Mateo", "Sebastián", "Nicolás", "Emiliano",
    "Matías", "Samuel", "Benjamín", "Joaquín", "Tomás", "Gonzalo", "Martín", "Lucas", "Leonardo", "Gabriel",
    "Cristian", "Eduardo", "Ricardo", "Roberto", "Héctor", "Gustavo", "Guillermo", "Hugo", "Julián", "Felipe",
    "Esteban", "Alfonso", "Alfredo", "Armando", "Arturo", "Augusto", "Bernardo", "Camilo", "César", "Claudio",
    "Cristóbal", "Damián", "Darío", "Domingo", "Edgar", "Edmundo", "Efraín", "Elías", "Emilio", "Ernesto",
    "Eugenio", "Fabián", "Federico", "Fidel", "Gerardo", "Germán", "Gilberto", "Gregorio", "Ismael", "Jaime",
    "Jesús", "Jonás", "Leandro", "Lorenzo", "Maximiliano", "Mauricio", "Moisés", "Nelson", "Néstor", "Octavio",
    "Orlando", "Pascual", "Patricio", "Rodrigo", "Rogelio", "Rolando", "Salvador", "Saúl", "Simón", "Teodoro",
    "Ulises", "Valentín", "Wilfredo", "Xavier", "Yago", "Zacarías", "Abel", "Abraham", "Adolfo", "Aitor",
    "Alan", "Alonso", "Anselmo", "Baltasar", "Bruno", "Cayetano", "Ciro", "Cornelio", "Dante", "Elián",
    "Ezequiel", "Fausto", "Florencio", "Genaro", "Gael", "Hernán", "Horacio", "Iker", "Isaac", "Isidro",
    "Joel", "Josué", "Kevin", "Lisandro", "Marcelo", "Mariano", "Nahuel", "Noé", "Omar", "Osvaldo",
    "Pelayo", "Reinaldo", "Renato", "Ariel", "Bastián", "Bautista", "Ciriaco", "Dionisio", "Eloy", "Facundo",
)))
_TAG_SPANISH_SURNAMES: tuple[str, ...] = tuple(dict.fromkeys((
    "García", "Fernández", "González", "Rodríguez", "López", "Martínez", "Sánchez", "Pérez", "Gómez", "Martín",
    "Jiménez", "Ruiz", "Hernández", "Díaz", "Moreno", "Muñoz", "Álvarez", "Romero", "Alonso", "Gutiérrez",
    "Navarro", "Torres", "Domínguez", "Vázquez", "Ramos", "Gil", "Ramírez", "Serrano", "Blanco", "Molina",
    "Morales", "Suárez", "Ortega", "Delgado", "Castro", "Ortiz", "Rubio", "Marín", "Sanz", "Núñez",
    "Iglesias", "Medina", "Garrido", "Cortés", "Castillo", "Santos", "Lozano", "Guerrero", "Cano", "Prieto",
    "Méndez", "Cruz", "Calvo", "Gallego", "Vidal", "León", "Márquez", "Herrera", "Peña", "Flores",
    "Cabrera", "Campos", "Vega", "Fuentes", "Carrasco", "Díez", "Caballero", "Reyes", "Nieto", "Aguilar",
    "Pascual", "Santana", "Herrero", "Lorenzo", "Montero", "Hidalgo", "Giménez", "Ibáñez", "Ferrer", "Durán",
    "Santiago", "Benítez", "Mora", "Vicente", "Vargas", "Arias", "Carmona", "Crespo", "Román", "Pastor",
    "Soto", "Sáez", "Velasco", "Moya", "Soler", "Parra", "Esteban", "Bravo", "Gallardo", "Rojas",
    "Pardo", "Merino", "Franco", "Espinosa", "Izquierdo", "Lara", "Rivas", "Silva", "Rivera", "Casado",
    "Arroyo", "Redondo", "Camacho", "Rey", "Vera", "Robles", "Aguirre", "Bermúdez", "Sandoval", "Salazar",
    "Zamora", "Valdés", "Mendoza", "Guzmán", "Contreras", "Cárdenas", "Ávila", "Paredes", "Palacios", "Villalobos",
    "Figueroa", "Acosta", "Bautista", "Ponce", "Quintero", "Escobar", "Miranda", "Maldonado", "Solís", "Trujillo",
    "Ibarra", "Barrera", "Cervantes", "Montes", "Orozco", "Salinas", "Valencia", "Villanueva", "Zúñiga", "Beltrán",
    "Lugo", "Aranda", "Ochoa", "Olivares", "Padilla", "Pineda", "Rangel", "Rosales", "Tapia", "Valdez",
    "Villegas", "Yáñez", "Zavala", "Alarcón", "Bustos", "Cisneros", "Córdoba", "Duarte", "Echeverría", "Estrada",
    "Galindo", "Godoy", "Ledesma", "Luna", "Macías", "Meza", "Naranjo", "Olmos", "Osorio", "Pacheco",
    "Quiroga", "Rincón", "Saavedra", "Tovar", "Uribe", "Varela", "Velázquez", "Zapata", "Bernal", "Bonilla",
    "Carvajal", "Cordero", "Correa", "Fajardo", "Feliciano", "Gaitán", "Gamboa", "Garza", "Guerra", "Henríquez",
    "Huerta", "Lucero", "Mejía", "Mesa", "Nava", "Noriega", "Oliva", "Peralta", "Portillo", "Quesada",
    "Ríos", "Sepúlveda", "Toledo", "Ureña", "Vallejo", "Zambrano",
)))


# There's no database bundled with this app, but stock macOS already ships
# a large English dictionary and a proper-names list (BSD heritage, present
# on every Mac — nothing to install), so these read straight from disk
# instead of relying on small hand-picked lists. `secrets.choice` still
# does the actual (CSPRNG) picking; these just widen the pool it picks
# from. Each is read once per process and cached — @lru_cache also makes
# the fallback-on-missing-file behavior safe to call from any thread.
@functools.lru_cache(maxsize=1)
def _os_word_pool() -> tuple[str, ...]:
    """$word12 / $word24: macOS's word list, or the bundled dictionary where
    the OS has none (Windows) — same filter either way."""
    try:
        raw = Path("/usr/share/dict/words").read_text(encoding="utf-8", errors="ignore")
        words = [w.strip().lower() for w in raw.splitlines() if w.strip().isalpha() and 3 <= len(w.strip()) <= 10]
        if len(words) >= 1000:
            return tuple(words)
    except Exception:
        pass
    bundled = tuple(
        dict.fromkeys(w.lower() for w in _bundled_dictionary_words() if w.isalpha() and 3 <= len(w) <= 10)
    )
    return bundled if len(bundled) >= 1000 else _DYNAMIC_TAG_WORDLIST


@functools.lru_cache(maxsize=1)
def _bundled_dictionary_words() -> tuple[str, ...]:
    # A bundled 464k-entry English word list (dwyl/english-words, public
    # domain), gzipped in packaging/assets and shipped via --add-data into
    # the bundle's "assets" folder. Empty if the file is somehow missing.
    candidates = [Path(__file__).resolve().parent / "packaging" / "assets" / "dictionary.txt.gz"]
    if getattr(sys, "frozen", False):
        candidates.insert(0, Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets" / "dictionary.txt.gz")
    for candidate in candidates:
        try:
            with gzip.open(candidate, "rt", encoding="utf-8") as handle:
                words = tuple(line.strip() for line in handle if line.strip())
            if len(words) >= 1000:
                return words
        except Exception:
            continue
    return ()


@functools.lru_cache(maxsize=1)
def _dictionary_pool() -> tuple[str, ...]:
    # $dictionary: the bundled word list, or the OS one if the file is missing.
    return _bundled_dictionary_words() or _os_word_pool()


@functools.lru_cache(maxsize=1)
def _bundled_names() -> dict[str, tuple[str, ...]]:
    # $name / $fullname draw from a bundled list (packaging/assets/names.json.gz):
    # 1,000 first names (US SSA baby names 1940-2008) x 1,000 surnames (US
    # Census 2010), both public domain — one million combinations on every
    # platform. Windows has no OS name list to fall back on.
    candidates = [Path(__file__).resolve().parent / "packaging" / "assets" / "names.json.gz"]
    if getattr(sys, "frozen", False):
        candidates.insert(0, Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets" / "names.json.gz")
    for candidate in candidates:
        try:
            with gzip.open(candidate, "rt", encoding="utf-8") as handle:
                data = json.load(handle)
            first = tuple(str(name) for name in data.get("first", []) if str(name).strip())
            last = tuple(str(name) for name in data.get("last", []) if str(name).strip())
            if len(first) >= 100 and len(last) >= 100:
                return {"first": first, "last": last}
        except Exception:
            continue
    return {}


_TAG_EMAIL_DOMAINS: tuple[str, ...] = (
    "gmail.com", "outlook.com", "yahoo.com", "hotmail.com", "icloud.com", "aol.com", "proton.me",
)
_TAG_URL_SUFFIXES: tuple[str, ...] = (".com", ".net", ".org", ".co", ".io")


def _last_name_pool() -> tuple[str, ...]:
    return _bundled_names().get("last") or _TAG_LAST_NAMES


@functools.lru_cache(maxsize=1)
def _first_name_pool() -> tuple[str, ...]:
    bundled = _bundled_names().get("first")
    if bundled:
        return bundled
    try:
        raw = Path("/usr/share/dict/propernames").read_text(encoding="utf-8", errors="ignore")
        names = [n.strip() for n in raw.splitlines() if n.strip().isalpha()]
        if len(names) >= 50:
            return tuple(names)
    except Exception:
        pass
    return ("Alice", "Maya", "Jordan", "Sam", "Taylor", "Riley", "Angel", "Noah")


@functools.lru_cache(maxsize=1)
def _os_city_pool() -> tuple[str, ...]:
    # The IANA timezone database ("Region/City") is bundled with Python's
    # own zoneinfo support and ships on every Mac — its city segments
    # double nicely as a large list of real, well-known city names.
    try:
        import zoneinfo

        cities: set[str] = set()
        for zone in zoneinfo.available_timezones():
            if "/" not in zone or zone.startswith(("Etc/", "SystemV/")):
                continue
            city = zone.rsplit("/", 1)[-1].replace("_", " ")
            if re.fullmatch(r"[A-Z][a-z]+(?:[ '-][A-Z][a-z]+)*", city) and len(city) >= 4:
                cities.add(city)
        if len(cities) >= 50:
            return tuple(sorted(cities))
    except Exception:
        pass
    # Windows has no system time zone database: use the same city list,
    # generated from it on macOS and bundled in packaging/assets/cities.json.gz.
    candidates = [Path(__file__).resolve().parent / "packaging" / "assets" / "cities.json.gz"]
    if getattr(sys, "frozen", False):
        candidates.insert(0, Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets" / "cities.json.gz")
    for candidate in candidates:
        try:
            with gzip.open(candidate, "rt", encoding="utf-8") as handle:
                bundled = tuple(str(city) for city in json.load(handle).get("cities", []) if str(city).strip())
            if len(bundled) >= 50:
                return bundled
        except Exception:
            continue
    return ("Seattle", "Austin", "Denver", "Miami", "Chennai", "Berlin")


@functools.lru_cache(maxsize=1)
def _spanish_name_pool() -> tuple[str, ...]:
    # Every given name x every surname (well over 2,000 distinct names).
    return tuple(f"{first} {surname}" for first in _TAG_SPANISH_FIRST_NAMES for surname in _TAG_SPANISH_SURNAMES)


def _spanish_full_name(first_and_surname: str) -> str:
    # Adds the second surname (Spanish names carry two), never repeating the first.
    while True:
        second = secrets.choice(_TAG_SPANISH_SURNAMES)
        if not first_and_surname.endswith(f" {second}"):
            return f"{first_and_surname} {second}"


# Attachment images are rendered at least 800px wide, so a narrow centered
# card (e.g. a 600px receipt) ends up with wide empty bands on both sides.
_SIDE_GAP_MIN_PX = 80
_SIDE_GAP_KEEP_PX = 32
_SIDE_GAP_TOLERANCE = 6


def _trim_side_gaps(image):
    """Crop empty left/right bands off a rendered page image.

    A band counts as empty while every column in it is one flat colour (same
    across its full height and matching its neighbours), so shadows, borders
    and any real content stop the scan. Only gaps of at least
    _SIDE_GAP_MIN_PX are trimmed, leaving _SIDE_GAP_KEEP_PX of margin.
    """
    rgb = image.convert("RGB")
    width, height = rgb.size

    def gap(from_left: bool) -> int:
        base = None
        count = 0
        columns = range(width) if from_left else range(width - 1, -1, -1)
        for x in columns:
            extrema = rgb.crop((x, 0, x + 1, height)).getextrema()
            if any(high - low > _SIDE_GAP_TOLERANCE for low, high in extrema):
                break
            color = tuple((low + high) // 2 for low, high in extrema)
            if base is None:
                base = color
            elif any(abs(a - b) > _SIDE_GAP_TOLERANCE for a, b in zip(color, base)):
                break
            count += 1
        return count

    left = gap(True)
    right = gap(False)
    if left + right >= width:
        return image
    crop_left = left - _SIDE_GAP_KEEP_PX if left >= _SIDE_GAP_MIN_PX else 0
    crop_right = right - _SIDE_GAP_KEEP_PX if right >= _SIDE_GAP_MIN_PX else 0
    if crop_left <= 0 and crop_right <= 0:
        return image
    return image.crop((max(0, crop_left), 0, width - max(0, crop_right), height))


# Every attachment page is A4 portrait; content is fitted to the page width.
_ATTACHMENT_PAGE_IN = (8.27, 11.69)
_ATTACHMENT_BLANK_TOLERANCE = 6


def _attachment_page_slices(image, aspect: float) -> list:
    """Split a rendered image into portrait page strips (height <= width * aspect).

    Cuts prefer a blank row near the page boundary so lines of text aren't
    sliced in half, and a trailing all-blank remainder doesn't get its own page.
    """
    width, height = image.size
    page_px = max(1, int(round(width * aspect)))
    if height <= page_px:
        return [image]
    rgb = image.convert("RGB")

    def is_flat(box) -> bool:
        return all(high - low <= _ATTACHMENT_BLANK_TOLERANCE for low, high in rgb.crop(box).getextrema())

    slices = []
    top = 0
    window = int(page_px * 0.15)
    while height - top > page_px:
        cut = top + page_px
        for y in range(cut, cut - window, -1):
            if y > top and is_flat((0, y, width, y + 1)):
                cut = y
                break
        slices.append(image.crop((0, top, width, cut)))
        top = cut
    if not is_flat((0, top, width, height)):
        slices.append(image.crop((0, top, width, height)))
    return slices


def _jpeg_stream(image):
    from io import BytesIO

    stream = BytesIO()
    image.convert("RGB").save(stream, format="JPEG", quality=92, optimize=True)
    stream.seek(0)
    return stream


class _ElidingLabel(QLabel):
    """A QLabel that elides its text with "…" to whatever width the layout
    actually gives it, instead of imposing the full text's width as a
    minimum. Used by the dynamic-tag cards so one long sample value or
    description can never force its grid column wider than the other two —
    the tag grid stays a fixed 3 columns and adjusts to the window's actual
    width, like a spreadsheet column, with no horizontal scrolling.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._full_text = ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setFullText(text)

    def setFullText(self, text: str) -> None:
        self._full_text = str(text or "")
        self._apply_elide()

    def fullText(self) -> str:
        return self._full_text

    def _apply_elide(self) -> None:
        metrics = self.fontMetrics()
        elided = metrics.elidedText(self._full_text, Qt.ElideRight, max(self.width(), 1))
        QLabel.setText(self, elided)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def minimumSizeHint(self) -> QSize:
        return QSize(20, self.fontMetrics().height())

    def sizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        return QSize(metrics.averageCharWidth() * 12, metrics.height())


class _UniquePicker:
    """Hands out values from a fixed pool via `secrets` (CSPRNG) without
    repeating one until every other value in the pool has been used —
    so a bulk campaign send doesn't show two different recipients the same
    random name/city/label. One instance is built per campaign send (see
    DashboardPage._campaign_task_factory) and shared across all recipients,
    so it's locked for thread-safety since multiple browser-window workers
    pull from it concurrently.

    A pool only has so many distinct values, so once a campaign has more
    recipients than the pool size, values necessarily start repeating again
    — there's no way around that without inventing more values — but every
    value is still guaranteed to appear once before any value repeats.
    """

    def __init__(self, pool: Sequence[str]):
        self._pool = [str(item) for item in pool if str(item).strip()]
        self._remaining: list[str] = []
        self._lock = threading.Lock()

    def next(self) -> str:
        if not self._pool:
            return ""
        with self._lock:
            if not self._remaining:
                self._remaining = list(self._pool)
                secrets.SystemRandom().shuffle(self._remaining)
            return self._remaining.pop()


class DashboardPage(QWidget):
    # Cocoa/AppKit windowing calls (screen geometry, window placement) and
    # widget reads are main-thread-only on macOS. The API JSON account-prep
    # worker runs on a background QThread but still needs to open real
    # browser windows, so it marshals that one call onto the GUI thread
    # through this signal instead of calling _launch_browser_process directly.
    #
    # This uses a plain (non-blocking) queued connection plus a
    # threading.Event on the request object, not Qt.BlockingQueuedConnection:
    # PySide6's blocking queued connections wait on a Qt-internal semaphore
    # without reliably releasing the GIL, so the receiving thread's Python
    # slot can never run and the two threads deadlock. threading.Event.wait()
    # releases the GIL correctly while blocked, which avoids that deadlock.
    _launch_browser_process_requested = Signal(object)

    def __init__(self, state: AppState, on_logout, notify, scale: float = 1.0):
        super().__init__()
        self.state = state
        self.on_logout = on_logout
        self.notify = notify
        self._scale = scale
        self.session_list = QListWidget()
        self.smtp_section = QWidget()
        self.smtp_settings_button = QPushButton("⚙")
        self.smtp_connection_summary = QLabel("")
        self.smtp_upload_button = QPushButton("Upload")
        self.smtp_sample_button = QPushButton("Sample")
        self.smtp_clear_button = QPushButton("Clear")
        self.smtp_capacity_label = QLabel("")
        self.smtp_limit_spin = QSpinBox()
        self.smtp_sender_name_combo = QComboBox()
        self.smtp_sender_name_input = QLineEdit()
        self._smtp_save_timer = QTimer(self)
        self._smtp_save_timer.setSingleShot(True)
        self._smtp_save_timer.setInterval(400)
        self.normal_message_button = QPushButton("Plain Text")
        self.html_message_button = QPushButton("HTML Body")
        self.data_summary_labels: dict[str, QLabel] = {}
        self.subject_drafts_list = QListWidget()
        self.subject_toggle_button = QPushButton("More")
        self.subject_new_button = QPushButton("New Subject")
        self.subject_import_button = QPushButton("Import CSV")
        self.subject_count_label = QLabel(_subject_count_text(0))
        self.body_tabs = QTabWidget()
        self.body_add_button = QPushButton("+")
        self.body_upload_button = QPushButton("Upload")
        self.body_refresh_button = QPushButton("Reset Body")
        self.attach_tabs = QTabWidget()
        self.attach_add_button = QPushButton("+")
        self.attach_upload_button = QPushButton("Upload")
        self.attach_reset_button = QPushButton("Reset Content")
        self.attach_convert_checkbox = QCheckBox("Convert")
        self.attach_choose_format_button = QPushButton("Choose Format")
        self.attach_format_value = "PDF document"
        self.attach_file_name_mode = "auto"
        self.attach_file_name_value = ""
        self.attach_format_label = QLabel(self._attachment_format_summary(self.attach_format_value))
        self.pending_emails_editor = LineNumberPlainTextEdit()
        self.subject_input = QLineEdit()
        self.body_editor = QTextEdit()
        self.html_message_editor = QTextEdit()
        self.html_editor = QTextEdit()
        # Runtime logs use QPlainTextEdit: it is substantially cheaper and
        # more stable than rebuilding QTextDocument rich-text layouts while
        # multiple campaign signals arrive.
        self.send_log_view = QPlainTextEdit()
        self.progress_bar = QProgressBar()
        self.active_windows_value = QLabel("0")
        self.campaign_progress_text = QLabel("0 / 0 sent")
        self.start_campaign_button = QPushButton("Start Campaign")
        self.campaign_pause_button = QPushButton("Pause Campaign")
        self.campaign_cancel_button = QPushButton("Cancel Campaign")
        self.campaign_pause_button.setVisible(False)
        self.campaign_cancel_button.setVisible(False)
        self.campaign_reset_all_button = QPushButton("Reset All")
        self.launch_preset_label = QLabel("Default")
        self.custom1_input = QLineEdit()
        self.custom2_input = QLineEdit()
        self.customer_email_input = QLineEdit()
        self.customer_variable_key_input = QLineEdit()
        self.customer_variable_value_input = QLineEdit()
        self.customer_variables_table = QTableWidget(0, 3)
        self.customer_variables_save_button = QPushButton("Save/Update")
        self.customer_variables_delete_button = QPushButton("Delete Selected")
        self.customer_variables_refresh_button = QPushButton("Refresh")
        self.customer_variables_clear_button = QPushButton("Clear")
        self.admin_tabs = QTabWidget()
        self.admin_users_table = QTableWidget(0, 8)
        self.admin_activity_table = QTableWidget(0, 7)
        self.admin_login_history_table = QTableWidget(0, 9)
        self.admin_refresh_users_button = QPushButton("Refresh Users")
        self.admin_refresh_activity_button = QPushButton("Refresh Activity")
        self.admin_refresh_login_button = QPushButton("Refresh Login History")
        self.admin_create_user_button = QPushButton("Create User")
        self.admin_save_user_button = QPushButton("Save User")
        self.admin_activate_user_button = QPushButton("Activate")
        self.admin_deactivate_user_button = QPushButton("Deactivate")
        self.admin_reset_password_button = QPushButton("Reset Password")
        self.admin_reset_device_button = QPushButton("Reset Device")
        self.admin_selected_user_id = QLineEdit()
        self.admin_username_input = QLineEdit()
        self.admin_display_name_input = QLineEdit()
        self.admin_role_input = QLineEdit()
        self.admin_valid_until_input = QLineEdit()
        self.admin_new_password_input = QLineEdit()
        self.admin_clear_device_checkbox = QCheckBox("Clear device binding")
        self.admin_access_label = QLabel("")
        self.sender_limit = QSpinBox()
        self.delay_from = QDoubleSpinBox()
        self.delay_to = QDoubleSpinBox()
        self.retry_count = QSpinBox()
        self.retry_enable_checkbox = QCheckBox("Enable")
        self.automatic_send_checkbox = QCheckBox("Automatic (no delay)")
        self.fast_compose_checkbox = QCheckBox("Reuse one warm Gmail tab (faster, lower CPU)")
        self._campaign_threads: list[QThread] = []
        self._api_accounts: list[ApiAccountHandle] = []
        self._smtp_accounts: list[SmtpAccountHandle] = []
        # host/port/security frozen at Start Campaign; workers read only this.
        self._smtp_campaign_config: dict[str, object] = {}
        self._lane_queue: SmtpRecipientQueue | None = None
        self._lane_task_factory: Callable[[str], dict[str, str]] | None = None
        self._lane_name_pickers: dict[str, "_UniquePicker"] = {}
        self._lane_taken_names: set[str] = set()
        # lane (worker) id → its Active Sessions row, for the current campaign.
        self._lane_row_of: dict[str, object] = {}
        self._sender_names_dirty = False
        self.api_sender_name_combo = QComboBox()
        self.api_sender_name_input = QLineEdit()
        self._smtp_test_tasks: list[_BackgroundTask] = []
        self._api_account_prep_thread: QThread | None = None
        self._api_account_prep_worker: ApiAccountPrepWorker | None = None
        self._campaign_workers: dict[str, CampaignSendWorker] = {}
        self._campaign_running_workers: set[str] = set()
        self._campaign_worker_queue: list[dict[str, object]] = []
        self._campaign_worker_order: list[str] = []
        self._campaign_worker_progress: dict[str, int] = {}
        self._campaign_worker_totals: dict[str, int] = {}
        self._campaign_lane_parents: dict[str, str] = {}
        self._campaign_send_log_entries: list[str] = []
        self._rendered_send_log_entries: tuple[str, ...] = ()
        self._rendered_activity_log_entries: tuple[str, ...] = ()
        self._campaign_queue_dir: Path | None = None
        self._campaign_ui_refresh_timer = QTimer(self)
        self._campaign_ui_refresh_timer.setSingleShot(True)
        self._campaign_ui_refresh_timer.setInterval(200)
        self._campaign_ui_refresh_timer.timeout.connect(self._flush_campaign_runtime_ui)
        self._log_scroll_timer = QTimer(self)
        self._log_scroll_timer.setSingleShot(True)
        self._log_scroll_timer.setInterval(0)
        self._log_scroll_timer.timeout.connect(self._scroll_runtime_logs_to_end)
        self._campaign_pause_event = threading.Event()
        self._campaign_cancel_event = threading.Event()
        self._campaign_active = False
        self._campaign_paused = False
        self._campaign_total = 0
        self._campaign_completed = 0
        self._campaign_send_mode = "Parallel"
        self.ai_provider_combo = QComboBox()
        self.ai_api_key_input = QLineEdit()
        self.ai_connect_button = QPushButton("Connect")
        self.ai_status_label = QLabel("Not connected")
        self.ai_model_combo = QComboBox()
        self.delay_fixed_radio = QRadioButton("Fixed")
        self.delay_random_radio = QRadioButton("Auto (system-oriented)")
        self.delay_human_radio = QRadioButton("Human-like pattern")
        self.send_seq_radio = QRadioButton("Sequential")
        self.send_rand_radio = QRadioButton("Random shuffle")
        self.window_parallel_radio = QRadioButton("Parallel (all windows at once)")
        self.window_sequential_radio = QRadioButton("Sequential (one window at a time)")
        self._available_ai_models: list[str] = []
        self.window_mode_group = QButtonGroup(self)
        self.delay_type_group = QButtonGroup(self)
        self.send_order_group = QButtonGroup(self)
        self.body_mode_group = QButtonGroup(self)
        self._pending_campaign_payload: dict[str, object] | None = None
        self._first_uploaded_body: BodyDraftEditor | None = None
        self._subject_body_save_timer = QTimer(self)
        self._subject_body_save_timer.setSingleShot(True)
        self._subject_body_save_timer.setInterval(700)
        self._subject_body_save_timer.timeout.connect(self._persist_subject_body_state)
        self._attachment_save_timer = QTimer(self)
        self._attachment_save_timer.setSingleShot(True)
        self._attachment_save_timer.setInterval(700)
        self._attachment_save_timer.timeout.connect(self._persist_attachment_state)
        self._pending_emails_save_timer = QTimer(self)
        self._pending_emails_save_timer.setSingleShot(True)
        self._pending_emails_save_timer.setInterval(700)
        self._pending_emails_save_timer.timeout.connect(self._persist_pending_emails_state)
        self._tags_save_timer = QTimer(self)
        self._tags_save_timer.setSingleShot(True)
        self._tags_save_timer.setInterval(700)
        self._tags_save_timer.timeout.connect(self._persist_tags_state)
        self._settings_save_timer = QTimer(self)
        self._settings_save_timer.setSingleShot(True)
        self._settings_save_timer.setInterval(700)
        self._settings_save_timer.timeout.connect(self._persist_sending_settings_state)
        self._subject_manager_dialog: SubjectDraftsDialog | None = None
        self._workspace_loading = False
        self._active_attachment_widget: AttachmentDraftEditor | None = None
        self._tag_value_labels: dict[str, QLabel] = {}
        self._tag_definitions: list[dict[str, str]] = self._default_tag_definitions()
        self._row_animations: list[QPropertyAnimation] = []
        self._floating_windows: list[QDialog] = []
        self._browser_sessions: list[BrowserSessionHandle] = []
        self._subject_list_visible = False
        self._pending_launch_target: int | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        sidebar = self._build_sidebar()
        content = self._build_content()

        body.addWidget(sidebar)
        body.addWidget(content, 1)

        root.addLayout(body, 1)

        self.refresh()
        self._apply_navigation_icons()

    def _card(self, title: str, subtitle: str | None = None) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("panelCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)

        if title:
            title_label = QLabel(title)
            title_label.setObjectName("sectionTitle")
            layout.addWidget(title_label)

        if subtitle:
            subtitle_label = QLabel(subtitle)
            subtitle_label.setObjectName("sectionSubtitle")
            subtitle_label.setWordWrap(True)
            layout.addWidget(subtitle_label)

        return card, layout

    def _section_title(self, title: str, subtitle: str | None = None) -> QWidget:
        frame = QFrame()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)

        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        layout.addWidget(title_label)

        if subtitle:
            subtitle_label = QLabel(subtitle)
            subtitle_label.setObjectName("sectionSubtitle")
            subtitle_label.setWordWrap(True)
            layout.addWidget(subtitle_label)

        return frame

    def _tab_scroll(self, content: QWidget) -> QScrollArea:
        content.setObjectName("tabPage")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setObjectName("tabScroll")
        scroll.setWidget(content)
        return scroll

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(_scaled_int(300, self._scale))
        sidebar.setMaximumWidth(_scaled_int(320, self._scale))

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(_scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale), _scaled_int(12, self._scale))
        layout.setSpacing(_scaled_int(10, self._scale))

        smtp_section_layout = QVBoxLayout(self.smtp_section)
        smtp_section_layout.setContentsMargins(0, 0, 0, 0)
        smtp_section_layout.setSpacing(_scaled_int(10, self._scale))
        smtp_section_layout.addWidget(self._build_smtp_connection_card())
        smtp_section_layout.addWidget(self._build_smtp_credentials_card())

        sessions_card, sessions_layout = self._card("Active Sessions", "SMTP credentials and their sending progress.")
        self.sessions_subtitle_label = sessions_card.findChild(QLabel, "sectionSubtitle")
        self.session_list.setObjectName("sessionList")
        self.session_list.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        sessions_layout.addWidget(self.session_list)

        layout.addWidget(self.smtp_section)
        layout.addWidget(sessions_card, 2)
        self._apply_sending_mode_visibility()

        return sidebar

    def _build_smtp_connection_card(self) -> QWidget:
        card, layout = self._card("")
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        title = QLabel("SMTP Connection")
        title.setObjectName("sectionTitle")
        header_row.addWidget(title, 1)
        self.smtp_settings_button.setObjectName("secondaryButton")
        self.smtp_settings_button.setFixedWidth(_scaled_int(30, self._scale))
        self.smtp_settings_button.setToolTip("SMTP server, port and security")
        self.smtp_settings_button.setCursor(Qt.PointingHandCursor)
        self.smtp_settings_button.clicked.connect(self._open_smtp_connection_settings)
        header_row.addWidget(self.smtp_settings_button, 0, Qt.AlignTop)
        layout.addLayout(header_row)
        self.smtp_connection_summary.setObjectName("sectionSubtitle")
        self.smtp_connection_summary.setWordWrap(True)
        layout.addWidget(self.smtp_connection_summary)
        self._smtp_save_timer.timeout.connect(self._persist_browser_state)
        self._refresh_smtp_connection_summary()
        return card

    def _refresh_smtp_connection_summary(self) -> None:
        self.smtp_connection_summary.setText(
            f"{self.state.smtp_host}:{self.state.smtp_port} • {self.state.smtp_security}"
        )

    def _open_smtp_connection_settings(self) -> None:
        if self._campaign_active:
            self.notify("Wait for the campaign to finish before changing the SMTP server")
            return
        dialog = SmtpConnectionDialog(
            self,
            scale=self._scale,
            host=self.state.smtp_host,
            port=int(self.state.smtp_port),
            security=self.state.smtp_security,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        host, port, security = dialog.values()
        if (host, port, security) == (self.state.smtp_host, int(self.state.smtp_port), self.state.smtp_security):
            return
        self.state.smtp_host, self.state.smtp_port, self.state.smtp_security = host, port, security
        self._refresh_smtp_connection_summary()
        self._persist_browser_state()
        self._log_action(f"SMTP server set to {host}:{port} ({security})")

    def _build_smtp_credentials_card(self) -> QWidget:
        card, layout = self._card("")
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        title = QLabel("SMTP Credentials")
        title.setObjectName("sectionTitle")
        header_row.addWidget(title, 1)
        self.smtp_sample_button.setFlat(True)
        self.smtp_sample_button.setCursor(Qt.PointingHandCursor)
        self.smtp_sample_button.setToolTip("Download a sample CSV showing the upload format (email, password)")
        self.smtp_sample_button.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0 2px; color: #4fa3ff; text-decoration: underline; }"
            "QPushButton:hover { color: #7cbcff; }"
        )
        self.smtp_sample_button.clicked.connect(self._download_smtp_sample)
        header_row.addWidget(self.smtp_sample_button, 0, Qt.AlignVCenter)
        layout.addLayout(header_row)
        self.smtp_capacity_label.setObjectName("sectionHint")
        layout.addWidget(self.smtp_capacity_label)

        buttons_row = QHBoxLayout()
        self.smtp_upload_button.setObjectName("secondaryButton")
        self.smtp_upload_button.setToolTip("Upload CSV or Excel (.xlsx, .xls) files with Email and Password columns")
        self.smtp_upload_button.clicked.connect(lambda: self._upload_smtp_credentials())
        self._apply_button_icon(self.smtp_upload_button, QStyle.SP_DialogOpenButton)
        self.smtp_clear_button.setObjectName("secondaryButton")
        self.smtp_clear_button.setToolTip("Remove every SMTP credential")
        self.smtp_clear_button.clicked.connect(lambda: self._clear_smtp_credentials())
        self._apply_button_icon(self.smtp_clear_button, QStyle.SP_BrowserReload)
        buttons_row.addWidget(self.smtp_upload_button)
        buttons_row.addWidget(self.smtp_clear_button)
        layout.addLayout(buttons_row)

        self._configure_limit_spin(self.smtp_limit_spin, "Maximum emails each sender sends in one campaign — the same value as Settings → Per-sender limit (per SMTP credential)")
        layout.addWidget(self._labeled_value_row("Per sender limit", self.smtp_limit_spin))

        self.smtp_sender_name_combo.addItems(list(smtp_sender.SENDER_NAME_OPTIONS))
        for index, option in enumerate(smtp_sender.SENDER_NAME_OPTIONS):
            self.smtp_sender_name_combo.setItemData(index, smtp_sender.SENDER_NAME_TOOLTIPS[option], Qt.ToolTipRole)
        self.smtp_sender_name_combo.setCurrentText(self.state.smtp_sender_name_mode)
        self.smtp_sender_name_combo.setToolTip(
            "Name shown as the sender. Auto keeps one fixed random name per credential."
        )
        self.smtp_sender_name_combo.currentTextChanged.connect(self._smtp_settings_changed)
        layout.addWidget(self._labeled_value_row("Sender Name", self.smtp_sender_name_combo))
        self.smtp_sender_name_input.setText(self.state.smtp_sender_name_custom)
        self.smtp_sender_name_input.setPlaceholderText("Type a sender name")
        self.smtp_sender_name_input.setToolTip("Used as the sender name for every credential")
        self.smtp_sender_name_input.textChanged.connect(self._smtp_settings_changed)
        layout.addWidget(self.smtp_sender_name_input)
        self._refresh_smtp_section()
        return card

    def _build_content(self) -> QWidget:
        content = QFrame()
        content.setObjectName("contentArea")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(_scaled_int(8, self._scale), _scaled_int(8, self._scale), _scaled_int(8, self._scale), _scaled_int(8, self._scale))
        layout.setSpacing(_scaled_int(8, self._scale))

        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainTabs")
        self.tabs.addTab(self._build_data_tab(), "Data")
        self.tabs.addTab(self._build_subject_body_tab(), "Subject + Body")
        self.tabs.addTab(self._build_html_content_tab(), "Attach Content")
        self.tabs.addTab(self._build_settings_tab(), "Settings")
        self.tabs.addTab(self._build_tags_tab(), "Tags")
        self.tabs.addTab(self._build_blaster_tab(), "Campaign")
        for index, tip in enumerate(
            [
                "Customer database and pending email list",
                "Subject and message composition",
                "HTML content and attachment setup",
                "Sending and runtime settings",
                "Dynamic tag management",
                "Launch and progress controls",
            ]
        ):
            self.tabs.setTabToolTip(index, tip)

        layout.addWidget(self.tabs)
        return content

    def _build_data_tab(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setSpacing(_scaled_int(10, self._scale))

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.addWidget(self._section_title("CUSTOMER EMAILS"), 1)
        self.data_settings_button = QPushButton("⚙")
        self.data_settings_button.setObjectName("secondaryButton")
        self.data_settings_button.setFixedWidth(_scaled_int(30, self._scale))
        self.data_settings_button.setToolTip("Customer email list settings")
        self.data_settings_button.setCursor(Qt.PointingHandCursor)
        self.data_settings_button.clicked.connect(self._open_data_tab_settings)
        header_row.addWidget(self.data_settings_button, 0, Qt.AlignTop)
        page_layout.addLayout(header_row)

        self.pending_emails_editor.setPlaceholderText("Paste email addresses here, one per line...")
        self.pending_emails_editor.setObjectName("bodyEditor")
        self.pending_emails_editor.setMinimumHeight(_scaled_int(360, self._scale))
        self.pending_emails_editor.setToolTip("Paste recipient email addresses, one per line")
        self.pending_emails_editor.installEventFilter(self)
        self.pending_emails_editor.textChanged.connect(self._schedule_pending_emails_save)
        self.pending_emails_editor.textChanged.connect(self._refresh_pending_email_summary)
        page_layout.addWidget(self.pending_emails_editor, 1)

        filter_card, filter_layout = self._card(
            "EMAIL DOMAIN FILTER", "Choose whether to accept only Gmail addresses or allow all domains and aliases."
        )
        filter_row = QHBoxLayout()
        self.standard_email_radio = QRadioButton("Gmail only (@gmail.com)")
        self.mix_email_radio = QRadioButton("All domains and aliases")
        self.standard_email_radio.setChecked(False)
        self.standard_email_radio.setToolTip("Accept only Gmail addresses")
        self.mix_email_radio.setChecked(True)
        self.mix_email_radio.setToolTip("Allow all domains and aliases")
        filter_row.addWidget(self.standard_email_radio)
        filter_row.addWidget(self.mix_email_radio)
        filter_row.addStretch()
        filter_layout.addLayout(filter_row)

        actions_row = QHBoxLayout()
        self.data_load_button = QPushButton("Load from File")
        self.data_load_button.setObjectName("secondaryButton")
        self.data_clear_button = QPushButton("Clear List")
        self.data_clear_button.setObjectName("secondaryButton")
        self.data_validate_button = QPushButton("Validate and Count")
        self.data_validate_button.setObjectName("primaryButton")
        self.data_load_button.setToolTip("Load recipient emails from a file")
        self.data_clear_button.setToolTip("Clear the current recipient list")
        self.data_validate_button.setToolTip("Validate the list and count the results")
        self.data_load_button.clicked.connect(self._load_pending_emails_from_file)
        self.data_clear_button.clicked.connect(self._clear_pending_emails)
        self.data_validate_button.clicked.connect(self._validate_pending_emails)
        actions_row.addWidget(self.data_load_button)
        actions_row.addWidget(self.data_clear_button)
        actions_row.addWidget(self.data_validate_button)
        actions_row.addStretch()
        filter_layout.addLayout(actions_row)

        counts_row = QHBoxLayout()
        for key, label_text in (
            ("total", "Total"),
            ("valid", "Valid"),
            ("filter_count", "Filter Count"),
            ("duplicates", "Duplicates"),
        ):
            value = QLabel("0")
            value.setObjectName("countValue")
            self.data_summary_labels[key] = value
            card = QFrame()
            card.setObjectName("miniStat")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(_scaled_int(10, self._scale), _scaled_int(8, self._scale), _scaled_int(10, self._scale), _scaled_int(8, self._scale))
            stat_label = QLabel(label_text)
            stat_label.setObjectName("miniStatLabel")
            card_layout.addWidget(stat_label)
            card_layout.addWidget(value)
            counts_row.addWidget(card)
        counts_row.addStretch()
        filter_layout.addLayout(counts_row)

        page_layout.addWidget(filter_card)
        return self._tab_scroll(page)

    def _build_subject_body_tab(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setSpacing(_scaled_int(10, self._scale))

        subject_card, subject_layout = self._card("SUBJECT + BODY", "Keep the active subject visible. Use More to manage all subjects.")
        subject_box = QVBoxLayout()
        subject_box.setSpacing(_scaled_int(8, self._scale))

        subject_row = QHBoxLayout()
        subject_label = QLabel("Subject")
        subject_label.setObjectName("fieldLabel")
        self.subject_input = QLineEdit()
        self.subject_input.setPlaceholderText("Type your subject here")
        self.subject_input.setToolTip("Edit the active subject")
        self.subject_input.setMaxLength(300)
        self.subject_toggle_button.setObjectName("secondaryButton")
        self.subject_toggle_button.setToolTip("Open the subject manager modal")
        self.subject_toggle_button.setVisible(False)
        self.subject_toggle_button.clicked.connect(self._open_subject_manager)
        self._apply_button_icon(self.subject_toggle_button, QStyle.SP_TitleBarMenuButton)
        subject_row.addWidget(subject_label)
        subject_row.addWidget(self.subject_input, 1)
        subject_row.addWidget(self.subject_toggle_button)
        subject_box.addLayout(subject_row)

        subject_toolbar = QHBoxLayout()
        self.subject_new_button.setObjectName("secondaryButton")
        self.subject_new_button.clicked.connect(self._new_subject_draft)
        self.subject_new_button.setToolTip("Start a new subject")
        self._apply_button_icon(self.subject_new_button, QStyle.SP_FileDialogNewFolder)
        subject_toolbar.addWidget(self.subject_new_button)
        self.subject_import_button.setObjectName("secondaryButton")
        self.subject_import_button.clicked.connect(self._load_subject_from_file)
        self.subject_import_button.setToolTip("Import subject rows from a CSV file")
        self._apply_button_icon(self.subject_import_button, QStyle.SP_DialogOpenButton)
        subject_toolbar.addWidget(self.subject_import_button)
        subject_toolbar.addStretch()
        subject_box.addLayout(subject_toolbar)
        subject_box.addWidget(self.subject_count_label)
        subject_layout.addLayout(subject_box)

        body_card, body_layout = self._card("BODY TABS", "Each body opens in a closable browser-style tab.")
        body_header = QHBoxLayout()
        body_title = QLabel("Bodies")
        body_title.setObjectName("sectionSubtitle")
        body_header.addWidget(body_title)
        body_header.addStretch()
        self.body_add_button.setObjectName("secondaryButton")
        self.body_add_button.setFixedWidth(_scaled_int(34, self._scale))
        self.body_add_button.setToolTip("Add a new body")
        self.body_add_button.clicked.connect(self._new_body_draft_tab)
        self._apply_button_icon(self.body_add_button, QStyle.SP_FileDialogNewFolder)
        self.body_upload_button.setObjectName("secondaryButton")
        self.body_upload_button.clicked.connect(self._upload_body_files)
        self.body_upload_button.setToolTip("Upload CSV text bodies or HTML body files")
        self._apply_button_icon(self.body_upload_button, QStyle.SP_DialogOpenButton)
        self.body_refresh_button.setObjectName("secondaryButton")
        self.body_refresh_button.clicked.connect(self.load_user_workspace)
        self.body_refresh_button.setToolTip("Reset the body workspace to a single active body tab")
        self._apply_button_icon(self.body_refresh_button, QStyle.SP_BrowserReload)
        body_header.addWidget(self.body_add_button)
        body_header.addWidget(self.body_upload_button)
        body_header.addWidget(self.body_refresh_button)
        body_layout.addLayout(body_header)

        self.body_tabs.setTabsClosable(True)
        self.body_tabs.setMovable(True)
        self.body_tabs.setDocumentMode(True)
        self.body_tabs.setUsesScrollButtons(True)
        self.body_tabs.tabCloseRequested.connect(self._remove_body_draft_tab)
        self.body_tabs.currentChanged.connect(self._on_body_tab_changed)
        self.body_tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        body_layout.addWidget(self.body_tabs, 1)

        page_layout.addWidget(subject_card)
        page_layout.addWidget(body_card, 1)
        self.subject_input.textChanged.connect(lambda _text: self._schedule_subject_body_save())
        return self._tab_scroll(page)

    def _build_html_content_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(_scaled_int(10, self._scale))

        content_card, content_layout = self._card("", None)
        content_header = QHBoxLayout()
        content_header.setContentsMargins(0, 0, 0, 0)
        content_header.setSpacing(_scaled_int(8, self._scale))
        content_label = QLabel("ATTACHMENT CONTENT")
        content_label.setObjectName("sectionTitle")
        content_header.addWidget(content_label)
        content_header.addStretch()
        content_hint = QLabel("Use HTML Code or the rich Text Editor, then choose an output format before sending.")
        content_hint.setObjectName("sectionHint")
        content_hint.setWordWrap(True)
        content_layout.addWidget(content_hint)
        self.attach_add_button.setObjectName("secondaryButton")
        self.attach_add_button.setFixedWidth(_scaled_int(34, self._scale))
        self.attach_add_button.setToolTip("Add a new attachment content tab")
        self.attach_add_button.clicked.connect(self._new_attachment_draft_tab)
        self._apply_button_icon(self.attach_add_button, QStyle.SP_FileDialogNewFolder)
        self.attach_upload_button.setObjectName("secondaryButton")
        self.attach_upload_button.clicked.connect(self._upload_attachment_files)
        self.attach_upload_button.setToolTip("Upload HTML files and create tabs")
        self._apply_button_icon(self.attach_upload_button, QStyle.SP_DialogOpenButton)
        self.attach_reset_button.setObjectName("secondaryButton")
        self.attach_reset_button.clicked.connect(self._reset_attachment_tabs)
        self.attach_reset_button.setToolTip("Reset attachments to a single blank tab")
        self._apply_button_icon(self.attach_reset_button, QStyle.SP_BrowserReload)
        content_header.addWidget(self.attach_add_button)
        content_header.addWidget(self.attach_upload_button)
        content_header.addWidget(self.attach_reset_button)
        content_layout.addLayout(content_header)

        self.attach_tabs.setTabsClosable(True)
        self.attach_tabs.setMovable(True)
        self.attach_tabs.setDocumentMode(True)
        self.attach_tabs.setUsesScrollButtons(True)
        self.attach_tabs.tabCloseRequested.connect(self._remove_attachment_draft_tab)
        self.attach_tabs.currentChanged.connect(self._on_attachment_tab_changed)
        self.attach_tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        content_layout.addWidget(self.attach_tabs, 1)

        export_card, export_layout = self._card("ATTACHMENT FORMAT OPTIONS", "Choose the file format and conversion behavior for the active attachment content.")
        export_form = QFormLayout()
        export_form.setLabelAlignment(Qt.AlignLeft)

        self.attach_convert_checkbox.setChecked(True)
        self.attach_convert_checkbox.setToolTip("Enable file conversion options")
        self.attach_convert_checkbox.toggled.connect(self._sync_attachment_convert_controls)
        convert_row = QHBoxLayout()
        convert_row.setContentsMargins(0, 0, 0, 0)
        convert_row.setSpacing(_scaled_int(10, self._scale))
        convert_label = QLabel("Convert")
        convert_label.setObjectName("fieldLabel")
        convert_row.addWidget(convert_label)
        convert_row.addWidget(self.attach_convert_checkbox)
        convert_row.addStretch()
        export_form.addRow(self._wrap_layout(convert_row))

        self.attach_format_label.setObjectName("sectionSubtitle")
        self.attach_choose_format_button.setObjectName("secondaryButton")
        self.attach_choose_format_button.clicked.connect(self._choose_attachment_file_format)
        self.attach_choose_format_button.setToolTip("Open a modal to choose one or more export file formats")
        self._apply_button_icon(self.attach_choose_format_button, QStyle.SP_DialogApplyButton)
        format_row = QHBoxLayout()
        format_row.setContentsMargins(0, 0, 0, 0)
        format_row.setSpacing(_scaled_int(8, self._scale))
        format_row.addWidget(self.attach_choose_format_button)
        format_row.addWidget(self.attach_format_label)
        format_row.addStretch()
        self.attach_format_row_widget = self._wrap_layout(format_row)
        export_form.addRow("File format", self.attach_format_row_widget)
        self.attach_format_row_label = export_form.labelForField(self.attach_format_row_widget)

        export_layout.addLayout(export_form)
        self._sync_attachment_convert_controls(self.attach_convert_checkbox.isChecked())

        layout.addWidget(content_card, 1)
        layout.addWidget(export_card)
        if self.attach_tabs.count() == 0:
            self._add_attachment_draft_tab(select=True)
        self._sync_active_attachment_widget_refs()
        self._update_attachment_tab_controls()
        return self._tab_scroll(page)

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(_scaled_int(10, self._scale))

        header = self._section_title("SENDING SETTINGS")
        layout.addWidget(header)

        send_card, send_layout = self._card("Sending Settings", "Tune the execution behavior for each sender.")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.sender_limit.setRange(1, SENDER_LIMIT_MAX)
        self.sender_limit.setValue(300)
        self.sender_limit.setObjectName("windowSpin")
        self.sender_limit.setToolTip("Set the maximum emails per sender")
        self.delay_from.setDecimals(1)
        self.delay_from.setRange(0.0, 60.0)
        self.delay_from.setSingleStep(0.1)
        self.delay_from.setValue(DEFAULT_SEND_DELAY_SECONDS)
        self.delay_to.setDecimals(1)
        self.delay_to.setRange(0.0, 60.0)
        self.delay_to.setSingleStep(0.1)
        self.delay_to.setValue(DEFAULT_SEND_DELAY_SECONDS)
        self.retry_count.setRange(0, 20)
        self.retry_count.setValue(3)
        self.delay_from.setToolTip("Minimum delay between emails")
        self.delay_to.setToolTip("Maximum delay between emails")
        self.retry_count.setToolTip("Number of retry attempts for failed sends")

        form.addRow("Per-sender limit", self.sender_limit)
        self.automatic_send_checkbox.setChecked(False)
        self.automatic_send_checkbox.setToolTip(
            "Send the next assigned email immediately; configured delays are ignored"
        )
        form.addRow("Fast sending", self.automatic_send_checkbox)
        self.fast_compose_checkbox.setChecked(True)
        self.fast_compose_checkbox.setToolTip(
            "Open Gmail's inline Compose popup on an already-loaded tab instead of "
            "reloading the whole Gmail page for every email. Much less CPU and memory "
            "on low-core machines. Falls back to URL compose automatically if the "
            "inline Compose form cannot be driven."
        )
        form.addRow("Fast compose", self.fast_compose_checkbox)
        delay_row = QHBoxLayout()
        delay_row.addWidget(QLabel("Delay between emails"))
        delay_row.addWidget(self.delay_from)
        delay_row.addWidget(QLabel("to"))
        delay_row.addWidget(self.delay_to)
        delay_row.addWidget(QLabel("seconds (random range)"))
        delay_holder = QFrame()
        delay_holder.setLayout(delay_row)
        form.addRow(delay_holder)
        send_layout.addLayout(form)

        delay_type_row = QHBoxLayout()
        self.delay_fixed_radio.setToolTip("Use the same delay for every send")
        self.delay_random_radio.setToolTip("Automatically choose a random delay within the configured range for every email")
        self.delay_human_radio.setToolTip("Use a human-like delay pattern")
        self.delay_type_group = QButtonGroup(self)
        self.delay_type_group.setExclusive(True)
        for button in (self.delay_fixed_radio, self.delay_random_radio, self.delay_human_radio):
            self.delay_type_group.addButton(button)
            delay_type_row.addWidget(button)
        delay_type_row.addStretch()
        send_layout.addWidget(self._labeled_value_row("Delay type", self._wrap_layout(delay_type_row)))

        retry_row = QHBoxLayout()
        self.retry_enable_checkbox.setChecked(True)
        self.retry_enable_checkbox.setToolTip("Enable retry handling for failed sends")
        retry_row.addWidget(self.retry_enable_checkbox)
        retry_row.addWidget(self.retry_count)
        retry_row.addWidget(QLabel("retries"))
        retry_row.addStretch()
        send_layout.addWidget(self._labeled_value_row("Retry failed sends", self._wrap_layout(retry_row)))

        order_row = QHBoxLayout()
        self.send_seq_radio.setToolTip("Send in list order")
        self.send_rand_radio.setToolTip("Shuffle the send order")
        self.send_order_group = QButtonGroup(self)
        self.send_order_group.setExclusive(True)
        for button in (self.send_seq_radio, self.send_rand_radio):
            self.send_order_group.addButton(button)
            order_row.addWidget(button)
        order_row.addStretch()
        send_layout.addWidget(self._labeled_value_row("Email send order", self._wrap_layout(order_row)))

        window_mode_row = QHBoxLayout()
        self.window_parallel_radio.setToolTip("Launch and send in parallel")
        self.window_sequential_radio.setToolTip("Rotate through windows one at a time")
        self.window_mode_group = QButtonGroup(self)
        self.window_mode_group.setExclusive(True)
        for button in (self.window_parallel_radio, self.window_sequential_radio):
            self.window_mode_group.addButton(button)
            window_mode_row.addWidget(button)
        window_mode_row.addStretch()
        send_layout.addWidget(self._labeled_value_row("Window send mode", self._wrap_layout(window_mode_row)))

        layout.addWidget(send_card)

        ai_card, ai_layout = self._card("AI ASSISTANT", "Connect an AI provider to unlock model selection.")
        ai_form = QFormLayout()
        ai_form.setLabelAlignment(Qt.AlignLeft)
        ai_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        ai_form.setHorizontalSpacing(_scaled_int(16, self._scale))
        ai_form.setVerticalSpacing(_scaled_int(12, self._scale))

        self.ai_provider_combo.clear()
        self.ai_provider_combo.addItems(["ChatGPT", "Claude", "DeepSeek"])
        self.ai_provider_combo.setCurrentText(self.state.ai_provider)
        self.ai_provider_combo.setToolTip("Select the AI provider")
        self.ai_provider_combo.currentTextChanged.connect(lambda _value: self._on_ai_provider_changed())
        self.ai_provider_combo.setMinimumWidth(_scaled_int(240, self._scale))
        self.ai_provider_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.ai_api_key_input.setPlaceholderText("Enter API key")
        self.ai_api_key_input.setEchoMode(QLineEdit.Password)
        self.ai_api_key_input.setToolTip("Enter the provider API key")
        self.ai_api_key_input.setMinimumWidth(_scaled_int(240, self._scale))
        self.ai_api_key_input.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.ai_model_combo.setEnabled(False)
        self.ai_model_combo.setToolTip("Choose a model after connecting")
        self.ai_model_combo.currentTextChanged.connect(lambda _value: self._on_ai_model_changed())
        self.ai_model_combo.setMinimumWidth(_scaled_int(240, self._scale))
        self.ai_model_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.ai_connect_button.setObjectName("primaryButton")
        self.ai_connect_button.clicked.connect(lambda: self._connect_ai_provider())
        self.ai_connect_button.setToolTip("Validate the API key and connect")
        self.ai_connect_button.setMinimumWidth(_scaled_int(140, self._scale))
        self.ai_connect_button.setCursor(Qt.PointingHandCursor)

        self.ai_status_label.setObjectName("windowPill")
        self.ai_status_label.setAlignment(Qt.AlignCenter)
        self.ai_status_label.setMinimumHeight(_scaled_int(32, self._scale))
        self.ai_status_label.setMinimumWidth(_scaled_int(140, self._scale))
        self.ai_status_label.setText("Not connected")

        ai_form.addRow("Provider", self.ai_provider_combo)
        ai_form.addRow("API key", self.ai_api_key_input)
        ai_form.addRow("", self.ai_connect_button)
        ai_form.addRow("Model", self.ai_model_combo)
        ai_form.addRow("Status", self.ai_status_label)
        ai_layout.addLayout(ai_form)
        layout.addWidget(ai_card)

        save_button = QPushButton("Save Settings")
        save_button.setObjectName("primaryButton")
        save_button.clicked.connect(lambda: self._save_sending_settings())
        save_button.setToolTip("Save the current sending settings")
        self._apply_button_icon(save_button, QStyle.SP_DialogSaveButton)
        layout.addWidget(save_button, alignment=Qt.AlignLeft)
        layout.addStretch()

        self.sender_limit.valueChanged.connect(self._sender_limit_changed)
        self.delay_from.valueChanged.connect(lambda _value: self._schedule_sending_settings_save())
        self.delay_to.valueChanged.connect(lambda _value: self._schedule_sending_settings_save())
        self.retry_count.valueChanged.connect(lambda _value: self._schedule_sending_settings_save())
        self.retry_enable_checkbox.toggled.connect(lambda _value: self._schedule_sending_settings_save())
        self.fast_compose_checkbox.toggled.connect(self._on_fast_compose_toggled)
        self.automatic_send_checkbox.toggled.connect(self._on_automatic_sending_toggled)
        self.delay_type_group.buttonToggled.connect(lambda *_args: self._schedule_sending_settings_save())
        self.send_order_group.buttonToggled.connect(lambda *_args: self._schedule_sending_settings_save())
        self.window_mode_group.buttonToggled.connect(lambda *_args: self._schedule_sending_settings_save())
        self.ai_provider_combo.currentTextChanged.connect(lambda _value: self._schedule_sending_settings_save())
        self.ai_api_key_input.textEdited.connect(lambda _value: self._on_ai_api_key_changed())
        self.ai_model_combo.currentTextChanged.connect(lambda _value: self._schedule_sending_settings_save())

        self._refresh_ai_models()
        self._sync_ai_connection_ui()
        self._sync_automatic_sending_ui()

        return self._tab_scroll(page)

    def _on_automatic_sending_toggled(self, _checked: bool) -> None:
        self._sync_automatic_sending_ui()
        self._schedule_sending_settings_save()

    def _on_fast_compose_toggled(self, checked: bool) -> None:
        self.state.fast_compose = bool(checked)
        self._schedule_sending_settings_save()

    def _sync_automatic_sending_ui(self) -> None:
        delay_enabled = not self.automatic_send_checkbox.isChecked()
        for widget in (
            self.delay_from,
            self.delay_to,
            self.delay_fixed_radio,
            self.delay_random_radio,
            self.delay_human_radio,
        ):
            widget.setEnabled(delay_enabled)

    def _refresh_ai_models(self) -> None:
        self.ai_model_combo.blockSignals(True)
        self.ai_model_combo.clear()
        self.ai_model_combo.addItems(self._available_ai_models)
        if self.state.ai_model and self.state.ai_model in self._available_ai_models:
            self.ai_model_combo.setCurrentText(self.state.ai_model)
        elif self._available_ai_models:
            self.ai_model_combo.setCurrentIndex(0)
            self.state.ai_model = self.ai_model_combo.currentText()
        self.ai_model_combo.blockSignals(False)

    def _sync_ai_connection_ui(self) -> None:
        connected = self.state.ai_connected
        self.ai_model_combo.setEnabled(connected and bool(self._available_ai_models))
        self.ai_connect_button.setText("Reconnect" if connected else "Connect")
        self.ai_connect_button.setEnabled(True)
        if connected:
            self.ai_status_label.setText("Connected")
            self.ai_status_label.setStyleSheet(
                "QLabel { background:#12351e; color:#7dff9a; border:1px solid #1e7a3a; border-radius:8px; padding:4px 10px; font-weight:700; }"
            )
        else:
            self.ai_status_label.setText("Not connected")
            self.ai_status_label.setStyleSheet(
                "QLabel { background:#2a1d1d; color:#f0a0a0; border:1px solid #7a3131; border-radius:8px; padding:4px 10px; font-weight:700; }"
            )
        self.ai_model_combo.blockSignals(True)
        if connected and self.state.ai_model:
            index = self.ai_model_combo.findText(self.state.ai_model)
            if index >= 0:
                self.ai_model_combo.setCurrentIndex(index)
        self.ai_model_combo.blockSignals(False)

        for window in list(self._floating_windows):
            if isinstance(window, HtmlPreviewDialog):
                window.notify_ai_connection_changed()

    def _current_sending_settings_payload(self) -> dict[str, object]:
        delay_type = "Auto (system-oriented)"
        if self.delay_fixed_radio.isChecked():
            delay_type = "Fixed"
        elif self.delay_human_radio.isChecked():
            delay_type = "Human-like pattern"

        email_send_order = "Sequential"
        if self.send_rand_radio.isChecked():
            email_send_order = "Random shuffle"

        window_send_mode = "Parallel"
        if self.window_sequential_radio.isChecked():
            window_send_mode = "Sequential"

        return {
            "sender_limit": int(self.sender_limit.value()),
            "delay_from": float(self.delay_from.value()),
            "delay_to": float(self.delay_to.value()),
            "retry_count": int(self.retry_count.value()),
            "retry_enabled": bool(self.retry_enable_checkbox.isChecked()),
            "automatic_no_delay": bool(self.automatic_send_checkbox.isChecked()),
            "automatic_no_delay_default_version": SENDING_DEFAULTS_VERSION,
            "delay_type": delay_type,
            "email_send_order": email_send_order,
            "window_send_mode": window_send_mode,
            "fast_compose": bool(self.fast_compose_checkbox.isChecked()),
            "ai_provider": self.ai_provider_combo.currentText().strip() or "ChatGPT",
            "ai_api_key": self.ai_api_key_input.text(),
            "ai_model": self.ai_model_combo.currentText().strip(),
            "ai_connected": bool(self.state.ai_connected),
            "available_models": list(self._available_ai_models),
        }

    def _apply_sending_settings_payload(self, payload: dict[str, object]) -> None:
        def _as_int(value: object, default: int) -> int:
            try:
                return int(float(value))
            except Exception:
                return default

        def _as_float(value: object, default: float) -> float:
            try:
                return float(value)
            except Exception:
                return default

        def _as_bool(value: object, default: bool) -> bool:
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            if isinstance(value, str):
                lowered = value.strip().lower()
                if lowered in {"1", "true", "yes", "on"}:
                    return True
                if lowered in {"0", "false", "no", "off"}:
                    return False
            return default

        def _block(widget: QWidget, value: Callable[[], None]) -> None:
            widget.blockSignals(True)
            try:
                value()
            finally:
                widget.blockSignals(False)

        sender_limit = _as_int(payload.get("sender_limit"), 300)
        retry_count = _as_int(payload.get("retry_count"), 3)
        retry_enabled = _as_bool(payload.get("retry_enabled"), True)
        defaults_version = _as_int(payload.get("automatic_no_delay_default_version"), 0)
        if defaults_version < SENDING_DEFAULTS_VERSION:
            # Saved under older defaults: move to a fixed 0.1 s delay.
            delay_from = delay_to = DEFAULT_SEND_DELAY_SECONDS
            automatic_no_delay = False
            delay_type = "Fixed"
        else:
            delay_from = _as_float(payload.get("delay_from"), DEFAULT_SEND_DELAY_SECONDS)
            delay_to = _as_float(payload.get("delay_to"), DEFAULT_SEND_DELAY_SECONDS)
            automatic_no_delay = _as_bool(payload.get("automatic_no_delay"), False)
            delay_type = str(payload.get("delay_type") or "Fixed")
        if delay_type == "Random range":
            delay_type = "Auto (system-oriented)"
        email_send_order = str(payload.get("email_send_order") or "Sequential")
        window_send_mode = str(payload.get("window_send_mode") or "Parallel")
        fast_compose = _as_bool(payload.get("fast_compose"), True)
        ai_provider = str(payload.get("ai_provider") or "ChatGPT")
        ai_api_key = str(payload.get("ai_api_key") or "")
        ai_model = str(payload.get("ai_model") or "")
        ai_connected = _as_bool(payload.get("ai_connected"), False)
        available_models_raw = payload.get("available_models")
        available_models = available_models_raw if isinstance(available_models_raw, list) else []

        _block(self.sender_limit, lambda: self.sender_limit.setValue(sender_limit))
        _block(self.delay_from, lambda: self.delay_from.setValue(delay_from))
        _block(self.delay_to, lambda: self.delay_to.setValue(delay_to))
        _block(self.retry_count, lambda: self.retry_count.setValue(retry_count))
        _block(self.retry_enable_checkbox, lambda: self.retry_enable_checkbox.setChecked(retry_enabled))
        _block(self.automatic_send_checkbox, lambda: self.automatic_send_checkbox.setChecked(automatic_no_delay))
        _block(self.fast_compose_checkbox, lambda: self.fast_compose_checkbox.setChecked(fast_compose))

        _block(self.delay_fixed_radio, lambda: self.delay_fixed_radio.setChecked(delay_type == "Fixed"))
        _block(self.delay_random_radio, lambda: self.delay_random_radio.setChecked(delay_type == "Auto (system-oriented)"))
        _block(self.delay_human_radio, lambda: self.delay_human_radio.setChecked(delay_type == "Human-like pattern"))
        if not any((self.delay_fixed_radio.isChecked(), self.delay_random_radio.isChecked(), self.delay_human_radio.isChecked())):
            self.delay_fixed_radio.setChecked(True)

        _block(self.send_seq_radio, lambda: self.send_seq_radio.setChecked(email_send_order != "Random shuffle"))
        _block(self.send_rand_radio, lambda: self.send_rand_radio.setChecked(email_send_order == "Random shuffle"))

        _block(self.window_parallel_radio, lambda: self.window_parallel_radio.setChecked(window_send_mode != "Sequential"))
        _block(self.window_sequential_radio, lambda: self.window_sequential_radio.setChecked(window_send_mode == "Sequential"))

        _block(self.ai_provider_combo, lambda: self.ai_provider_combo.setCurrentText(ai_provider))
        _block(self.ai_api_key_input, lambda: self.ai_api_key_input.setText(ai_api_key))

        self.state.sender_limit = sender_limit
        self._sender_limit_changed_quiet(sender_limit)
        self.state.delay_from = delay_from
        self.state.delay_to = delay_to
        self.state.retry_count = retry_count
        self.state.retry_enabled = retry_enabled
        self.state.automatic_no_delay = automatic_no_delay
        self.state.delay_type = delay_type
        self.state.email_send_order = email_send_order
        self.state.window_send_mode = window_send_mode
        self.state.fast_compose = fast_compose
        self.state.ai_provider = ai_provider
        self.state.ai_api_key = ai_api_key
        self.state.ai_model = ai_model
        self.state.ai_connected = ai_connected
        self._available_ai_models = [str(item) for item in available_models if str(item).strip()]
        self.state.ai_available_models = list(self._available_ai_models)

        self._refresh_ai_models()
        self._sync_ai_connection_ui()
        self._sync_automatic_sending_ui()

    def _load_sending_settings_state(self, mysql_settings_map: dict[str, object] | None = None) -> None:
        local_payload = _load_ui_state(LOCAL_SETTINGS_STATE_KEY)
        payload: dict[str, object] = {}
        if isinstance(mysql_settings_map, dict):
            payload.update(mysql_settings_map)
        if isinstance(local_payload, dict):
            payload.update(local_payload)
        self._apply_sending_settings_payload(payload)

    def _schedule_sending_settings_save(self) -> None:
        if self._workspace_loading:
            return
        self._settings_save_timer.start()

    def _persist_sending_settings_state(self) -> None:
        if self._workspace_loading:
            return
        payload = self._current_sending_settings_payload()
        _upsert_ui_state(LOCAL_SETTINGS_STATE_KEY, payload)
        self.state.sender_limit = int(payload["sender_limit"])
        self.state.delay_from = float(payload["delay_from"])
        self.state.delay_to = float(payload["delay_to"])
        self.state.retry_count = int(payload["retry_count"])
        self.state.retry_enabled = bool(payload["retry_enabled"])
        self.state.automatic_no_delay = bool(payload["automatic_no_delay"])
        self.state.delay_type = str(payload["delay_type"])
        self.state.email_send_order = str(payload["email_send_order"])
        self.state.window_send_mode = str(payload["window_send_mode"])
        self.state.ai_provider = str(payload["ai_provider"])
        self.state.ai_api_key = str(payload["ai_api_key"])
        self.state.ai_model = str(payload["ai_model"])
        self.state.ai_connected = bool(payload["ai_connected"])
        self.state.ai_available_models = [str(item) for item in payload.get("available_models") or []]
        self._available_ai_models = list(self.state.ai_available_models)
        if self.state.logged_in and self.state.username:
            username = self.state.username
            remote_settings = list(payload.items())

            def persist_remote_settings() -> None:
                try:
                    for key, value in remote_settings:
                        upsert_setting(username, str(key), value)
                except Exception:
                    pass

            threading.Thread(
                target=persist_remote_settings,
                name="ezymailer-settings-save",
                daemon=True,
            ).start()

    def _save_sending_settings(self) -> None:
        self._persist_sending_settings_state()
        self._log_action("Saved sending settings")
        self.notify("Settings saved")

    def _set_ai_busy(self, busy: bool) -> None:
        self.ai_provider_combo.setEnabled(not busy)
        self.ai_api_key_input.setEnabled(not busy)
        self.ai_model_combo.setEnabled((not busy) and self.state.ai_connected and bool(self._available_ai_models))
        self.ai_connect_button.setEnabled(not busy)
        if busy:
            self.ai_connect_button.setText("Connecting...")
            self.ai_connect_button.setStyleSheet(
                "QPushButton#primaryButton { background:#a87917; color:#ffffff; border:none; }"
            )
            QApplication.setOverrideCursor(Qt.WaitCursor)
        else:
            self.ai_connect_button.setStyleSheet("")
            QApplication.restoreOverrideCursor()

    def _on_ai_provider_changed(self) -> None:
        self.state.ai_provider = self.ai_provider_combo.currentText() or "ChatGPT"
        self.state.ai_connected = False
        self.state.ai_model = ""
        self._available_ai_models = []
        self._refresh_ai_models()
        self._sync_ai_connection_ui()
        self._log_action(f"AI provider selected: {self.state.ai_provider}")
        self._schedule_sending_settings_save()

    def _on_ai_api_key_changed(self) -> None:
        api_key = self.ai_api_key_input.text()
        self.state.ai_api_key = api_key
        self.state.ai_connected = False
        self.state.ai_model = ""
        self._available_ai_models = []
        self._refresh_ai_models()
        self._sync_ai_connection_ui()
        self._schedule_sending_settings_save()

    def _connect_ai_provider(self) -> None:
        provider = self.ai_provider_combo.currentText() or "ChatGPT"
        api_key = self.ai_api_key_input.text().strip()
        self.state.ai_api_key = api_key
        if not api_key:
            self.state.ai_connected = False
            self.state.ai_model = ""
            self._available_ai_models = []
            self._refresh_ai_models()
            self._sync_ai_connection_ui()
            self.notify("Enter an API key to connect")
            self._persist_sending_settings_state()
            return

        self._set_ai_busy(True)
        QApplication.processEvents()
        self.state.ai_provider = provider
        self.state.ai_connected = False
        self.state.ai_model = ""
        self._available_ai_models = []
        self._refresh_ai_models()
        self._sync_ai_connection_ui()

        try:
            models = AIValidationWorker(provider, api_key)._fetch_models()
        except Exception as exc:
            self.state.ai_connected = False
            self.state.ai_model = ""
            self._available_ai_models = []
            self._refresh_ai_models()
            self._sync_ai_connection_ui()
            self._set_ai_busy(False)
            self._log_action(f"AI connection failed: {exc}")
            self._persist_sending_settings_state()
            self.notify("AI connection failed")
            return

        self.state.ai_provider = provider
        self.state.ai_connected = True
        self._available_ai_models = models
        self._refresh_ai_models()
        if self._available_ai_models:
            if not self.state.ai_model or self.state.ai_model not in self._available_ai_models:
                self.state.ai_model = self._available_ai_models[0]
            self.ai_model_combo.setCurrentText(self.state.ai_model)
        self._sync_ai_connection_ui()
        self._set_ai_busy(False)
        self._log_action(f"Connected AI provider: {provider}")
        self._persist_sending_settings_state()
        self.notify(f"{provider} connected")

    def _on_ai_model_changed(self) -> None:
        if not self.ai_model_combo.isEnabled():
            return
        self.state.ai_model = self.ai_model_combo.currentText().strip()
        if self.state.ai_model:
            self._log_action(f"AI model selected: {self.state.ai_model}")
            self._schedule_sending_settings_save()

    def _build_blaster_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(_scaled_int(10, self._scale))

        header = self._section_title("CAMPAIGN SENDING CONTROL", "Send emails from all open Gmail windows.")
        layout.addWidget(header)

        controls_card, controls_layout = self._card("Active Gmail Windows")
        windows_row = QHBoxLayout()
        windows_row.addWidget(QLabel("Active Gmail Windows:"))
        self.active_windows_value.setObjectName("windowPill")
        self.active_windows_value.setToolTip("Count of active browser windows")
        windows_row.addWidget(self.active_windows_value)
        windows_row.addStretch()
        refresh_button = QPushButton("Refresh")
        refresh_button.setObjectName("secondaryButton")
        refresh_button.clicked.connect(lambda: self._log_action("Refreshed active Gmail windows"))
        refresh_button.setToolTip("Refresh the active Gmail window count")
        self._apply_button_icon(refresh_button, QStyle.SP_BrowserReload)
        windows_row.addWidget(refresh_button)
        self.campaign_reset_all_button.setObjectName("secondaryButton")
        self.campaign_reset_all_button.clicked.connect(self._reset_campaign_form_state)
        self.campaign_reset_all_button.setToolTip("Clear recipient data, subject/body, and attachment content")
        self._apply_button_icon(self.campaign_reset_all_button, QStyle.SP_BrowserReload)
        windows_row.addWidget(self.campaign_reset_all_button)
        controls_layout.addLayout(windows_row)

        controls_layout.addWidget(QLabel("Campaign Progress:"))
        self.progress_bar.setRange(0, 100)
        if not self._campaign_active:
            self.progress_bar.setValue(0)
        controls_layout.addWidget(self.progress_bar)
        self.campaign_progress_text.setObjectName("sectionHint")
        controls_layout.addWidget(self.campaign_progress_text)
        layout.addWidget(controls_card)

        self.start_campaign_button.setObjectName("blastButton")
        self.start_campaign_button.setMinimumHeight(_scaled_int(54, self._scale))
        self.start_campaign_button.clicked.connect(lambda: self._handle_campaign_primary_action())
        self.start_campaign_button.setToolTip("Start the email sending workflow")
        self._apply_button_icon(self.start_campaign_button, QStyle.SP_MediaPlay)
        layout.addWidget(self.start_campaign_button)

        campaign_action_row = QHBoxLayout()
        self.campaign_pause_button.setObjectName("warningButton")
        self.campaign_pause_button.clicked.connect(lambda: self._handle_campaign_pause_resume())
        self.campaign_pause_button.setToolTip("Pause or resume the active campaign")
        self._apply_button_icon(self.campaign_pause_button, QStyle.SP_MediaPause)
        self.campaign_cancel_button.setObjectName("dangerButton")
        self.campaign_cancel_button.clicked.connect(lambda: self._handle_campaign_cancel())
        self.campaign_cancel_button.setToolTip("Cancel the active campaign")
        self._apply_button_icon(self.campaign_cancel_button, QStyle.SP_DialogCancelButton)
        campaign_action_row.addWidget(self.campaign_pause_button)
        campaign_action_row.addWidget(self.campaign_cancel_button)
        campaign_action_row.addStretch()
        layout.addLayout(campaign_action_row)

        log_card, log_layout = self._card("SEND LOG")
        self.send_log_view.setReadOnly(True)
        self.send_log_view.setMaximumBlockCount(80)
        self.send_log_view.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.send_log_view.setObjectName("activityList")
        log_layout.addWidget(self.send_log_view)
        layout.addWidget(log_card, 1)

        return self._tab_scroll(page)

    def _build_admin_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(_scaled_int(10, self._scale))

        layout.addWidget(self._section_title("ADMIN CONSOLE", "Manage users, validity windows, device locks, and audit logs."))
        self.admin_access_label.setObjectName("sectionSubtitle")
        self.admin_access_label.setWordWrap(True)
        layout.addWidget(self.admin_access_label)

        users_card, users_layout = self._card("USERS", "Select a user, edit details, or create a new account.")
        users_header = QHBoxLayout()
        self.admin_refresh_users_button.setObjectName("secondaryButton")
        self.admin_refresh_users_button.clicked.connect(self._admin_refresh_users)
        self._apply_button_icon(self.admin_refresh_users_button, QStyle.SP_BrowserReload)
        users_header.addWidget(self.admin_refresh_users_button)
        users_header.addStretch()
        users_layout.addLayout(users_header)

        self.admin_users_table.setHorizontalHeaderLabels(
            ["ID", "Username", "Display Name", "Role", "Active", "Valid Until", "Device", "Last Login"]
        )
        self.admin_users_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.admin_users_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.admin_users_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.admin_users_table.horizontalHeader().setStretchLastSection(True)
        self.admin_users_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.admin_users_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.admin_users_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.admin_users_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        self.admin_users_table.itemSelectionChanged.connect(self._admin_load_selected_user)
        users_layout.addWidget(self.admin_users_table, 1)

        form_card, form_layout = self._card("USER DETAILS", "Edit the selected user or prepare a new one.")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.admin_selected_user_id.setReadOnly(True)
        self.admin_username_input.setPlaceholderText("username")
        self.admin_display_name_input.setPlaceholderText("display name")
        self.admin_role_input.setPlaceholderText("admin or user")
        self.admin_valid_until_input.setPlaceholderText("YYYY-MM-DD HH:MM:SS or blank")
        self.admin_new_password_input.setPlaceholderText("new password")
        self.admin_new_password_input.setEchoMode(QLineEdit.Password)
        form.addRow("User ID", self.admin_selected_user_id)
        form.addRow("Username", self.admin_username_input)
        form.addRow("Display Name", self.admin_display_name_input)
        form.addRow("Role", self.admin_role_input)
        form.addRow("Login Valid Until", self.admin_valid_until_input)
        form.addRow("Reset Password", self.admin_new_password_input)
        form.addRow("", self.admin_clear_device_checkbox)
        form_layout.addLayout(form)

        actions_row = QHBoxLayout()
        self.admin_create_user_button.setObjectName("primaryButton")
        self.admin_create_user_button.clicked.connect(self._admin_create_user)
        self._apply_button_icon(self.admin_create_user_button, QStyle.SP_FileDialogNewFolder)
        self.admin_save_user_button.setObjectName("secondaryButton")
        self.admin_save_user_button.clicked.connect(self._admin_save_user)
        self._apply_button_icon(self.admin_save_user_button, QStyle.SP_DialogSaveButton)
        self.admin_activate_user_button.setObjectName("secondaryButton")
        self.admin_activate_user_button.clicked.connect(lambda: self._admin_toggle_active(True))
        self._apply_button_icon(self.admin_activate_user_button, QStyle.SP_MediaPlay)
        self.admin_deactivate_user_button.setObjectName("secondaryButton")
        self.admin_deactivate_user_button.clicked.connect(lambda: self._admin_toggle_active(False))
        self._apply_button_icon(self.admin_deactivate_user_button, QStyle.SP_MediaPause)
        self.admin_reset_password_button.setObjectName("secondaryButton")
        self.admin_reset_password_button.clicked.connect(self._admin_reset_password)
        self._apply_button_icon(self.admin_reset_password_button, QStyle.SP_BrowserReload)
        self.admin_reset_device_button.setObjectName("secondaryButton")
        self.admin_reset_device_button.clicked.connect(self._admin_reset_device)
        self._apply_button_icon(self.admin_reset_device_button, QStyle.SP_BrowserReload)
        for button in (
            self.admin_create_user_button,
            self.admin_save_user_button,
            self.admin_activate_user_button,
            self.admin_deactivate_user_button,
            self.admin_reset_password_button,
            self.admin_reset_device_button,
        ):
            actions_row.addWidget(button)
        actions_row.addStretch()
        form_layout.addLayout(actions_row)
        users_layout.addWidget(form_card)

        activity_card, activity_layout = self._card("ACTIVITY", "Recent actions for all users.")
        activity_header = QHBoxLayout()
        self.admin_refresh_activity_button.setObjectName("secondaryButton")
        self.admin_refresh_activity_button.clicked.connect(self._admin_refresh_activity)
        self._apply_button_icon(self.admin_refresh_activity_button, QStyle.SP_BrowserReload)
        activity_header.addWidget(self.admin_refresh_activity_button)
        activity_header.addStretch()
        activity_layout.addLayout(activity_header)
        self.admin_activity_table.setHorizontalHeaderLabels(
            ["ID", "Username", "Category", "Action", "Details", "IP", "Created"]
        )
        self.admin_activity_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.admin_activity_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.admin_activity_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.admin_activity_table.horizontalHeader().setStretchLastSection(True)
        self.admin_activity_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.admin_activity_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        activity_layout.addWidget(self.admin_activity_table, 1)

        login_card, login_layout = self._card("LOGIN HISTORY", "Login attempts, device bindings, and access validity.")
        login_header = QHBoxLayout()
        self.admin_refresh_login_button.setObjectName("secondaryButton")
        self.admin_refresh_login_button.clicked.connect(self._admin_refresh_login_history)
        self._apply_button_icon(self.admin_refresh_login_button, QStyle.SP_BrowserReload)
        login_header.addWidget(self.admin_refresh_login_button)
        login_header.addStretch()
        login_layout.addLayout(login_header)
        self.admin_login_history_table.setHorizontalHeaderLabels(
            ["ID", "User ID", "Username", "Success", "IP", "Device Fingerprint", "Device Name", "Agent", "Created"]
        )
        self.admin_login_history_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.admin_login_history_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.admin_login_history_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.admin_login_history_table.horizontalHeader().setStretchLastSection(True)
        self.admin_login_history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.admin_login_history_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        self.admin_login_history_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.Stretch)
        self.admin_login_history_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        login_layout.addWidget(self.admin_login_history_table, 1)

        self.admin_tabs = QTabWidget()
        self.admin_tabs.addTab(users_card, "Users")
        self.admin_tabs.addTab(activity_card, "Activity")
        self.admin_tabs.addTab(login_card, "Login History")
        self._apply_navigation_icons()
        layout.addWidget(self.admin_tabs, 1)
        return self._tab_scroll(page)

    def _admin_table_item(self, value: object) -> QTableWidgetItem:
        item = QTableWidgetItem("" if value is None else str(value))
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        return item

    def _admin_format_datetime(self, value: object) -> str:
        if value in {None, ""}:
            return ""
        try:
            if isinstance(value, datetime):
                dt = value
            else:
                text = str(value).strip().replace("Z", "+00:00")
                dt = datetime.fromisoformat(text)
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return str(value)

    def _admin_parse_datetime(self, value: str) -> datetime | None:
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00"))
        except Exception:
            return None

    def _admin_current_user_id(self) -> int | None:
        current_item = self.admin_users_table.currentItem()
        if current_item is None:
            return None
        row = current_item.row()
        id_item = self.admin_users_table.item(row, 0)
        if id_item is None:
            return None
        try:
            return int(id_item.text().strip())
        except Exception:
            return None

    def _admin_clear_form(self) -> None:
        for widget in (
            self.admin_selected_user_id,
            self.admin_username_input,
            self.admin_display_name_input,
            self.admin_role_input,
            self.admin_valid_until_input,
            self.admin_new_password_input,
        ):
            widget.clear()
        self.admin_clear_device_checkbox.setChecked(False)

    def _admin_set_form_from_user(self, user: dict[str, object]) -> None:
        self.admin_selected_user_id.setText(str(user.get("id") or ""))
        self.admin_username_input.setText(str(user.get("username") or ""))
        self.admin_display_name_input.setText(str(user.get("display_name") or ""))
        self.admin_role_input.setText(str(user.get("role") or "user"))
        self.admin_valid_until_input.setText(self._admin_format_datetime(user.get("login_valid_until")))
        self.admin_new_password_input.clear()
        self.admin_clear_device_checkbox.setChecked(False)

    def _admin_refresh_users(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            return
        try:
            payload = list_admin_users(self.state.auth_token)
            users = payload.get("users") or []
            if not isinstance(users, list):
                users = []
            self.admin_users_table.setRowCount(0)
            for row_index, user in enumerate(users):
                if not isinstance(user, dict):
                    continue
                self.admin_users_table.insertRow(row_index)
                values = [
                    user.get("id"),
                    user.get("username"),
                    user.get("display_name"),
                    user.get("role"),
                    "Yes" if bool(user.get("is_active", True)) else "No",
                    self._admin_format_datetime(user.get("login_valid_until")),
                    user.get("device_name") or user.get("device_fingerprint"),
                    user.get("last_login_at") or user.get("last_login_ip"),
                ]
                for col, value in enumerate(values):
                    self.admin_users_table.setItem(row_index, col, self._admin_table_item(value))
            if self.admin_users_table.rowCount() > 0 and self.admin_users_table.currentRow() < 0:
                self.admin_users_table.selectRow(0)
        except Exception as exc:
            self._log_action(f"Failed to refresh admin users: {exc}")

    def _admin_refresh_activity(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            return
        try:
            payload = list_admin_activity(self.state.auth_token, limit=200)
            rows = payload.get("activity") or []
            if not isinstance(rows, list):
                rows = []
            self.admin_activity_table.setRowCount(0)
            for row_index, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                self.admin_activity_table.insertRow(row_index)
                values = [
                    row.get("id"),
                    row.get("username"),
                    row.get("category"),
                    row.get("action"),
                    row.get("details_json"),
                    row.get("ip_address"),
                    row.get("created_at"),
                ]
                for col, value in enumerate(values):
                    self.admin_activity_table.setItem(row_index, col, self._admin_table_item(value))
        except Exception as exc:
            self._log_action(f"Failed to refresh admin activity: {exc}")

    def _admin_refresh_login_history(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            return
        try:
            payload = list_admin_login_history(self.state.auth_token, limit=200)
            rows = payload.get("history") or []
            if not isinstance(rows, list):
                rows = []
            self.admin_login_history_table.setRowCount(0)
            for row_index, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                self.admin_login_history_table.insertRow(row_index)
                values = [
                    row.get("id"),
                    row.get("user_id"),
                    row.get("username"),
                    "Yes" if bool(row.get("success")) else "No",
                    row.get("ip_address"),
                    row.get("device_fingerprint"),
                    row.get("device_name"),
                    row.get("user_agent"),
                    row.get("created_at"),
                ]
                for col, value in enumerate(values):
                    self.admin_login_history_table.setItem(row_index, col, self._admin_table_item(value))
        except Exception as exc:
            self._log_action(f"Failed to refresh login history: {exc}")

    def _admin_load_selected_user(self) -> None:
        user_id = self._admin_current_user_id()
        if user_id is None or not self.state.logged_in or not self.state.auth_token:
            return
        try:
            payload = get_admin_user(self.state.auth_token, user_id)
            user = payload.get("user") or {}
            if isinstance(user, dict):
                self._admin_set_form_from_user(user)
        except Exception as exc:
            self._log_action(f"Failed to load selected admin user: {exc}")

    def _admin_create_user(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            return
        password = self.admin_new_password_input.text().strip()
        if not password:
            self.notify("Enter a password to create the user")
            return
        payload = {
            "username": self.admin_username_input.text().strip(),
            "password": password,
            "display_name": self.admin_display_name_input.text().strip(),
            "role": self.admin_role_input.text().strip() or "user",
            "is_active": True,
            "login_valid_until": self._admin_parse_datetime(self.admin_valid_until_input.text().strip()),
        }
        try:
            create_admin_user(self.state.auth_token, payload)
            self.notify("User created")
            self._admin_refresh_users()
            self._admin_clear_form()
        except Exception as exc:
            self._log_action(f"Failed to create admin user: {exc}")
            self.notify("Unable to create user")

    def _admin_save_user(self) -> None:
        user_id = self._admin_current_user_id()
        if user_id is None or not self.state.logged_in or not self.state.auth_token:
            self.notify("Select a user first")
            return
        payload: dict[str, object] = {
            "username": self.admin_username_input.text().strip(),
            "display_name": self.admin_display_name_input.text().strip(),
            "role": self.admin_role_input.text().strip() or "user",
            "login_valid_until": self._admin_parse_datetime(self.admin_valid_until_input.text().strip()),
            "clear_device_binding": self.admin_clear_device_checkbox.isChecked(),
        }
        password = self.admin_new_password_input.text().strip()
        if password:
            payload["reset_password"] = password
        try:
            update_admin_user(self.state.auth_token, user_id, payload)
            self.notify("User updated")
            self._admin_refresh_users()
        except Exception as exc:
            self._log_action(f"Failed to save admin user: {exc}")
            self.notify("Unable to save user")

    def _admin_toggle_active(self, is_active: bool) -> None:
        user_id = self._admin_current_user_id()
        if user_id is None or not self.state.logged_in or not self.state.auth_token:
            return
        try:
            update_admin_user(self.state.auth_token, user_id, {"is_active": is_active})
            self._admin_refresh_users()
            self.notify("User activated" if is_active else "User deactivated")
        except Exception as exc:
            self._log_action(f"Failed to change user state: {exc}")

    def _admin_reset_password(self) -> None:
        user_id = self._admin_current_user_id()
        password = self.admin_new_password_input.text().strip()
        if user_id is None or not self.state.logged_in or not self.state.auth_token:
            return
        if not password:
            self.notify("Enter a new password first")
            return
        try:
            reset_admin_user_password(self.state.auth_token, user_id, password)
            self.notify("Password reset")
            self._admin_refresh_users()
        except Exception as exc:
            self._log_action(f"Failed to reset password: {exc}")

    def _admin_reset_device(self) -> None:
        user_id = self._admin_current_user_id()
        if user_id is None or not self.state.logged_in or not self.state.auth_token:
            return
        try:
            reset_admin_user_device(self.state.auth_token, user_id)
            self.notify("Device binding cleared")
            self._admin_refresh_users()
        except Exception as exc:
            self._log_action(f"Failed to reset device binding: {exc}")

    def _sync_admin_access(self) -> None:
        is_admin = self.state.logged_in and self.state.role == "admin"
        index = self.tabs.indexOf(self.admin_tabs)
        if index >= 0:
            self.tabs.setTabEnabled(index, is_admin)
        self.admin_access_label.setText(
            "Admin features are enabled for this account."
            if is_admin
            else "Admin features are disabled for this account."
        )
        for widget in (
            self.admin_users_table,
            self.admin_activity_table,
            self.admin_login_history_table,
            self.admin_refresh_users_button,
            self.admin_refresh_activity_button,
            self.admin_refresh_login_button,
            self.admin_create_user_button,
            self.admin_save_user_button,
            self.admin_activate_user_button,
            self.admin_deactivate_user_button,
            self.admin_reset_password_button,
            self.admin_reset_device_button,
            self.admin_selected_user_id,
            self.admin_username_input,
            self.admin_display_name_input,
            self.admin_role_input,
            self.admin_valid_until_input,
            self.admin_new_password_input,
            self.admin_clear_device_checkbox,
        ):
            widget.setEnabled(is_admin)

    def _build_tags_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(_scaled_int(10, self._scale))

        header = self._section_title(
            "DYNAMIC TAGS",
            "Use these tags in Subject, Body, attachment HTML, and custom file names. They generate random values when sending.",
        )
        layout.addWidget(header)

        grid_card, grid_layout = self._card("", None)
        grid_layout.setContentsMargins(_scaled_int(6, self._scale), _scaled_int(6, self._scale), _scaled_int(6, self._scale), _scaled_int(6, self._scale))
        tag_scroll = QScrollArea()
        tag_scroll.setWidgetResizable(True)
        tag_scroll.setFrameShape(QFrame.NoFrame)
        tag_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        tag_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        tag_scroll.setMaximumHeight(_scaled_int(430, self._scale))

        tag_host = QWidget()
        tag_host_layout = QGridLayout(tag_host)
        tag_host_layout.setContentsMargins(0, 0, 0, 0)
        tag_host_layout.setSpacing(_scaled_int(8, self._scale))
        # Always exactly 3 equal-width columns regardless of screen width or
        # how long any one card's sample text is — long values are elided
        # with "…" inside the card (see _ElidingLabel) rather than widening
        # their column, so the grid never needs horizontal scrolling.
        for column in range(3):
            tag_host_layout.setColumnStretch(column, 1)
        self._tag_value_labels.clear()
        values = self._tag_sample_values()
        for index, definition in enumerate(self._tag_definitions):
            token = definition["token"]
            title = definition["title"]
            description = definition["description"]
            value = values.get(token, definition["default_value"])
            tag_host_layout.addWidget(self._tag_card(title, token, description, value), index // 3, index % 3)
        tag_scroll.setWidget(tag_host)
        grid_layout.addWidget(tag_scroll)
        layout.addWidget(grid_card)

        actions_row = QHBoxLayout()
        regenerate_button = QPushButton("Regenerate All")
        regenerate_button.setObjectName("secondaryButton")
        ai_button = QPushButton("Generate with AI")
        ai_button.setObjectName("warningButton")
        reset_button = QPushButton("Reset to Default")
        reset_button.setObjectName("secondaryButton")
        regenerate_button.setToolTip("Regenerate all sample tag values")
        ai_button.setToolTip("Generate new tag ideas with AI")
        reset_button.setToolTip("Restore the default tag set")
        regenerate_button.clicked.connect(lambda: self._regenerate_tags())
        ai_button.clicked.connect(lambda: self._log_action("Generated tags with AI"))
        reset_button.clicked.connect(lambda: self._reset_tags_to_default())
        self._apply_button_icon(regenerate_button, QStyle.SP_BrowserReload)
        self._apply_button_icon(ai_button, QStyle.SP_ComputerIcon)
        self._apply_button_icon(reset_button, QStyle.SP_DialogResetButton)
        actions_row.addWidget(regenerate_button)
        actions_row.addWidget(ai_button)
        actions_row.addWidget(reset_button)
        actions_row.addStretch()
        layout.addLayout(actions_row)

        manual_card, manual_layout = self._card("MANUAL CUSTOM TAGS", "Values entered here replace $custom1 and $custom2.")
        manual_layout.addWidget(QLabel("For example, you can add a phone number, email address, or any other text."))
        self.custom1_input.setPlaceholderText("$custom1 =")
        self.custom2_input.setPlaceholderText("$custom2 =")
        self.custom1_input.setToolTip("Define the first manual custom tag value")
        self.custom2_input.setToolTip("Define the second manual custom tag value")
        self.custom1_input.textEdited.connect(lambda _value: self._schedule_tags_save())
        self.custom2_input.textEdited.connect(lambda _value: self._schedule_tags_save())
        manual_layout.addWidget(self._line_with_copy(self.custom1_input))
        manual_layout.addWidget(self._line_with_copy(self.custom2_input))
        layout.addWidget(manual_card)
        self._load_tags_state()
        layout.addStretch()
        tab_scroll = self._tab_scroll(page)
        tab_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        return tab_scroll

    def _default_tag_definitions(self) -> list[dict[str, str]]:
        return [
            {"title": "VOIS", "token": "$random4", "description": "4 char alphanumeric uppercase", "default_value": "VOIS"},
            {"title": "V3EAJO", "token": "$random6", "description": "6 char alphanumeric uppercase", "default_value": "V3EAJO"},
            {"title": "0G2639Q", "token": "$random8", "description": "8 char alphanumeric uppercase", "default_value": "0G2639Q"},
            {"title": "I51VNI166P", "token": "$random10", "description": "10 char alphanumeric uppercase", "default_value": "I51VNI166P"},
            {"title": "I520Z0QQQ7CN", "token": "$random12", "description": "12 char alphanumeric uppercase", "default_value": "I520Z0QQQ7CN"},
            {"title": "VIK", "token": "$word3", "description": "3-letter uppercase word", "default_value": "VIK"},
            {"title": "POPE", "token": "$word4", "description": "4-letter word pattern", "default_value": "POPE"},
            {"title": "FABEQ", "token": "$word5", "description": "5-letter uppercase word", "default_value": "FABEQ"},
            {"title": "7575", "token": "$num4", "description": "4 digit number", "default_value": "7575"},
            {"title": "640296", "token": "$num6", "description": "6 digit number", "default_value": "640296"},
            {"title": "45250809", "token": "$num8", "description": "8 digit number", "default_value": "45250809"},
            {"title": "1-800-181-7889", "token": "$phone", "description": "Phone-style sample", "default_value": "1-800-181-7889"},
            {"title": "QLRZ", "token": "$word4a", "description": "Alternative 4-letter word", "default_value": "QLRZ"},
            {"title": "MOTION", "token": "$word6", "description": "6-letter uppercase word", "default_value": "MOTION"},
            {"title": "7A4F", "token": "$mix4", "description": "Mixed 4-character token", "default_value": "7A4F"},
            {"title": "DX8M2P", "token": "$mix6", "description": "Mixed 6-character token", "default_value": "DX8M2P"},
            {"title": "0314", "token": "$day4", "description": "4 digit day code", "default_value": "0314"},
            {"title": "202608", "token": "$ym6", "description": "Year-month code", "default_value": "202608"},
            {"title": "94-221-88", "token": "$id9", "description": "Structured numeric token", "default_value": "94-221-88"},
            {"title": "jennifer.lopez42@outlook.com", "token": "$email", "description": "Random personal email address", "default_value": "jennifer.lopez42@outlook.com"},
            {"title": "https://www.harmonbrooks.com", "token": "$url", "description": "Random website URL", "default_value": "https://www.harmonbrooks.com"},
            {"title": "Alice Johnson", "token": "$name", "description": "Full name sample", "default_value": "Alice Johnson"},
            {"title": "Seattle", "token": "$city", "description": "City sample", "default_value": "Seattle"},
            {"title": "hello-world", "token": "$slug", "description": "Slug sample", "default_value": "hello-world"},
            {"title": "9f3a2b7c", "token": "$hex8", "description": "8-char secure hex token (CSPRNG)", "default_value": "9f3a2b7c"},
            {"title": "9f3a2b7c4d8e1a6b", "token": "$hex16", "description": "16-char secure hex token (CSPRNG)", "default_value": "9f3a2b7c4d8e1a6b"},
            {"title": "aZ3kLq9pVh2xTf7R", "token": "$token16", "description": "16-byte URL-safe secure token (CSPRNG)", "default_value": "aZ3kLq9pVh2xTf7R"},
            {"title": "aZ3kLq9pVh2xTf7RmN8sQd5wYc1uJb0oKiHg", "token": "$token32", "description": "32-byte URL-safe secure token (CSPRNG)", "default_value": "aZ3kLq9pVh2xTf7RmN8sQd5wYc1uJb0oKiHg"},
            {"title": "3fa85f64-5717-4562-b3fc-2c963f66afa6", "token": "$uuid", "description": "Random UUID v4 (CSPRNG)", "default_value": "3fa85f64-5717-4562-b3fc-2c963f66afa6"},
            {"title": "orbit maple quiet amber cobalt delta ember frost grove haven ionic juniper", "token": "$word12", "description": "12 secure words from a fixed wordlist", "default_value": "orbit maple quiet amber cobalt delta ember frost grove haven ionic juniper"},
            {"title": "24 secure words from a fixed wordlist", "token": "$word24", "description": "24 secure words from a fixed wordlist", "default_value": "orbit maple quiet amber cobalt delta ember frost grove haven ionic juniper kestrel lumen meadow nectar onyx prairie quartz raven summit tundra umbra velvet"},
            {"title": "482913", "token": "$secureNum6", "description": "6-digit CSPRNG number, never leading zero", "default_value": "482913"},
            {"title": "9f3a2b7c", "token": "$Lhex8", "description": "Lowercase $hex8", "default_value": "9f3a2b7c"},
            {"title": "9F3A2B7C", "token": "$Uhex8", "description": "Uppercase $hex8", "default_value": "9F3A2B7C"},
            {"title": "9f3a2b7c4d8e1a6b", "token": "$Lhex16", "description": "Lowercase $hex16", "default_value": "9f3a2b7c4d8e1a6b"},
            {"title": "9F3A2B7C4D8E1A6B", "token": "$Uhex16", "description": "Uppercase $hex16", "default_value": "9F3A2B7C4D8E1A6B"},
            {"title": "az3klq9pvh2xtf7r", "token": "$Ltoken16", "description": "Lowercase $token16", "default_value": "az3klq9pvh2xtf7r"},
            {"title": "AZ3KLQ9PVH2XTF7R", "token": "$Utoken16", "description": "Uppercase $token16", "default_value": "AZ3KLQ9PVH2XTF7R"},
            {"title": "az3klq9pvh2xtf7rmn8sqd5wyc1ujb0okihg", "token": "$Ltoken32", "description": "Lowercase $token32", "default_value": "az3klq9pvh2xtf7rmn8sqd5wyc1ujb0okihg"},
            {"title": "AZ3KLQ9PVH2XTF7RMN8SQD5WYC1UJB0OKIHG", "token": "$Utoken32", "description": "Uppercase $token32", "default_value": "AZ3KLQ9PVH2XTF7RMN8SQD5WYC1UJB0OKIHG"},
            {"title": "3fa85f64-5717-4562-b3fc-2c963f66afa6", "token": "$Luuid", "description": "Lowercase $uuid", "default_value": "3fa85f64-5717-4562-b3fc-2c963f66afa6"},
            {"title": "3FA85F64-5717-4562-B3FC-2C963F66AFA6", "token": "$Uuuid", "description": "Uppercase $uuid", "default_value": "3FA85F64-5717-4562-B3FC-2C963F66AFA6"},
            {"title": "orbit maple quiet amber cobalt delta ember frost grove haven ionic juniper", "token": "$Lword12", "description": "Lowercase $word12", "default_value": "orbit maple quiet amber cobalt delta ember frost grove haven ionic juniper"},
            {"title": "ORBIT MAPLE QUIET AMBER COBALT DELTA EMBER FROST GROVE HAVEN IONIC JUNIPER", "token": "$Uword12", "description": "Uppercase $word12", "default_value": "ORBIT MAPLE QUIET AMBER COBALT DELTA EMBER FROST GROVE HAVEN IONIC JUNIPER"},
            {"title": "24 lowercase secure words", "token": "$Lword24", "description": "Lowercase $word24", "default_value": "orbit maple quiet amber cobalt delta ember frost grove haven ionic juniper kestrel lumen meadow nectar onyx prairie quartz raven summit tundra umbra velvet"},
            {"title": "24 UPPERCASE secure words", "token": "$Uword24", "description": "Uppercase $word24", "default_value": "ORBIT MAPLE QUIET AMBER COBALT DELTA EMBER FROST GROVE HAVEN IONIC JUNIPER KESTREL LUMEN MEADOW NECTAR ONYX PRAIRIE QUARTZ RAVEN SUMMIT TUNDRA UMBRA VELVET"},
            {"title": "FKEROASYSYDDZ29V", "token": "$alphanum", "description": "Random 16-character alphanumeric uppercase", "default_value": "FKEROASYSYDDZ29V"},
            {"title": "FT-611496", "token": "$code", "description": "2 random letters + hyphen + 6 random digits", "default_value": "FT-611496"},
            {"title": "UVMKGKE", "token": "$alpha", "description": "Random 7-character alphabetical uppercase", "default_value": "UVMKGKE"},
            {"title": "Receipt No", "token": "$order", "description": "Random order/invoice header word", "default_value": "Receipt No"},
            {"title": "Service", "token": "$product", "description": "Random product/service label", "default_value": "Service"},
            {"title": "Duration", "token": "$duration", "description": "Random duration/tenure/validity label", "default_value": "Duration"},
            {"title": "Up to 24 hours", "token": "$resptime", "description": "Random customer support SLA response time", "default_value": "Up to 24 hours"},
            {"title": "Total", "token": "$total", "description": "Random billing total label", "default_value": "Total"},
            {"title": "Angel Lee", "token": "$fullname", "description": "Random First Name + Last Name", "default_value": "Angel Lee"},
            {"title": "María García López", "token": "$spanishname", "description": "Random Spanish full name (given name + two surnames)", "default_value": "María García López"},
            {"title": "09/17/2026", "token": "$date", "description": "Current date MM/DD/YYYY", "default_value": "09/17/2026"},
            {"title": "03:10 PM", "token": "$time", "description": "Current time HH:MM AM/PM", "default_value": "03:10 PM"},
            {"title": "Microsoft", "token": "$company", "description": "Random real global company name", "default_value": "Microsoft"},
            {"title": "$299.99", "token": "$amount", "description": "Random dollar amount ($149.99 - $499.99), CSPRNG", "default_value": "$299.99"},
            {"title": "preview", "token": "$emailname", "description": "The name part of the recipient's email (before @)", "default_value": "preview"},
            {"title": "3471027", "token": "$invoice", "description": "Random 7-digit order/invoice ID number (CSPRNG)", "default_value": "3471027"},
            {"title": "serendipity", "token": "$dictionary", "description": "Random word from a 464,000+ entry English dictionary", "default_value": "serendipity"},
        ]

    def _configure_segmented_button(self, button: QPushButton, checked: bool = False) -> None:
        button.setCheckable(True)
        button.setChecked(checked)
        button.setCursor(Qt.PointingHandCursor)

    def _standard_icon(self, pixmap: QStyle.StandardPixmap):
        return self.style().standardIcon(pixmap)

    def _apply_button_icon(self, button: QPushButton, pixmap: QStyle.StandardPixmap) -> None:
        button.setIcon(self._standard_icon(pixmap))
        button.setIconSize(QSize(_scaled_int(14, self._scale), _scaled_int(14, self._scale)))

    def _apply_tab_icon(self, tab_widget: QTabWidget, index: int, pixmap: QStyle.StandardPixmap) -> None:
        tab_widget.setTabIcon(index, self._standard_icon(pixmap))

    def _apply_navigation_icons(self) -> None:
        if hasattr(self, "tabs"):
            self.tabs.setIconSize(QSize(_scaled_int(16, self._scale), _scaled_int(16, self._scale)))
            self._apply_tab_icon(self.tabs, 0, QStyle.SP_DirIcon)
            self._apply_tab_icon(self.tabs, 1, QStyle.SP_FileIcon)
            self._apply_tab_icon(self.tabs, 2, QStyle.SP_FileDialogContentsView)
            self._apply_tab_icon(self.tabs, 3, QStyle.SP_FileDialogDetailedView)
            self._apply_tab_icon(self.tabs, 4, QStyle.SP_DialogApplyButton)
            self._apply_tab_icon(self.tabs, 5, QStyle.SP_MediaPlay)
        if hasattr(self, "body_tabs"):
            self.body_tabs.setIconSize(QSize(_scaled_int(14, self._scale), _scaled_int(14, self._scale)))
        if hasattr(self, "attach_tabs"):
            self.attach_tabs.setIconSize(QSize(_scaled_int(14, self._scale), _scaled_int(14, self._scale)))
        if hasattr(self, "admin_tabs"):
            self.admin_tabs.setIconSize(QSize(_scaled_int(16, self._scale), _scaled_int(16, self._scale)))
            self._apply_tab_icon(self.admin_tabs, 0, QStyle.SP_DirHomeIcon)
            self._apply_tab_icon(self.admin_tabs, 1, QStyle.SP_FileDialogListView)
            self._apply_tab_icon(self.admin_tabs, 2, QStyle.SP_MessageBoxInformation)
        for button, icon in (
            (getattr(self, "start_campaign_button", None), QStyle.SP_MediaPlay),
            (getattr(self, "campaign_pause_button", None), QStyle.SP_MediaPause),
            (getattr(self, "campaign_cancel_button", None), QStyle.SP_DialogCancelButton),
            (getattr(self, "campaign_reset_all_button", None), QStyle.SP_BrowserReload),
            (getattr(self, "launch_preset_label", None), None),
        ):
            if isinstance(button, QPushButton) and icon is not None:
                self._apply_button_icon(button, icon)

    def _labeled_value_row(self, label_text: str, widget: QWidget) -> QWidget:
        row = QFrame()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(_scaled_int(10, self._scale))

        label = QLabel(label_text)
        label.setObjectName("fieldLabel")
        row_layout.addWidget(label)
        row_layout.addWidget(widget, 1)
        return row

    def _wrap_layout(self, layout: QHBoxLayout) -> QWidget:
        holder = QFrame()
        holder.setLayout(layout)
        return holder

    def _line_with_copy(self, line_edit: QLineEdit) -> QWidget:
        row = QFrame()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(_scaled_int(10, self._scale))

        line_edit.setObjectName("searchInput")
        copy_button = QPushButton("Copy")
        copy_button.setObjectName("secondaryButton")
        token = line_edit.placeholderText().split("=", 1)[0].strip() or line_edit.text().strip()
        copy_button.clicked.connect(lambda _checked=False, token=token: self._copy_to_clipboard(token, "custom tag"))
        line_edit.setToolTip("Edit the manual custom tag value")
        copy_button.setToolTip("Copy the manual custom tag token")
        row_layout.addWidget(line_edit, 1)
        row_layout.addWidget(copy_button)
        return row

    def _copy_to_clipboard(self, text: str, label: str = "text") -> None:
        token = str(text or "").strip()
        if not token:
            return
        clipboard = QGuiApplication.clipboard()
        try:
            clipboard.clear(mode=QClipboard.Clipboard)
        except Exception:
            pass
        clipboard.setText(token, mode=QClipboard.Clipboard)
        try:
            clipboard.setText(token)
        except Exception:
            pass
        QApplication.processEvents()
        self._log_action(f"Copied {label}: {token}")
        self.notify(f"Copied {token}")

    def _tag_sample_values(self) -> dict[str, str]:
        values = dict(self.state.tag_samples or {})
        for definition in self._tag_definitions:
            token = definition["token"]
            if token not in values:
                values[token] = self._generate_random_tag_value(token, definition["default_value"])
        return values

    def _dynamic_tag_values(self) -> dict[str, str]:
        return {
            definition["token"]: self._generate_random_tag_value(definition["token"], definition["default_value"])
            for definition in self._tag_definitions
        }

    def _resolved_tag_values(self, recipient: str = "", subject: str = "", tag_values: dict[str, str] | None = None) -> dict[str, str]:
        replacements = {
            "$custom1": self.custom1_input.text().strip(),
            "$custom2": self.custom2_input.text().strip(),
            "$subject": subject.strip(),
        }
        replacements.update(tag_values or self._dynamic_tag_values())
        replacements.update(self._recipient_tag_values(recipient))
        replacements.update(self._customer_variable_values(recipient))
        return replacements

    def _generate_random_tag_value(self, token: str, default_value: str) -> str:
        token = token.strip()
        # These new tags are matched before the older, looser "$word"/"$num"
        # prefix checks below so e.g. "$word12" doesn't fall into the
        # generic "$word" branch. All values come from `secrets` (the OS
        # CSPRNG), never `random`.
        if token == "$hex8":
            return secrets.token_hex(4)
        if token == "$hex16":
            return secrets.token_hex(8)
        if token == "$token16":
            return secrets.token_urlsafe(16)
        if token == "$token32":
            return secrets.token_urlsafe(32)
        if token == "$uuid":
            return str(uuid.uuid4())
        if token == "$word12":
            # sample() (no replacement) instead of repeated choice() so the
            # 12 words in one value are never a duplicate of each other.
            return " ".join(secrets.SystemRandom().sample(_os_word_pool(), 12))
        if token == "$word24":
            return " ".join(secrets.SystemRandom().sample(_os_word_pool(), 24))
        if token == "$secureNum6":
            return str(secrets.randbelow(900000) + 100000)
        # Forced-case variants of the tags above: "$L..."/"$U..." reuse the
        # same CSPRNG generation and just lower()/upper() the result — no
        # separate randomness source, so they're exactly as secure as the
        # base tag.
        if token[1:2] in ("L", "U") and f"${token[2:]}" in _CASE_VARIANT_BASE_TOKENS:
            base_value = self._generate_random_tag_value(f"${token[2:]}", default_value)
            return base_value.lower() if token[1] == "L" else base_value.upper()
        if token.startswith("$random"):
            length_text = token.removeprefix("$random")
            try:
                length = max(3, min(24, int(length_text)))
            except Exception:
                length = 8
            alphabet = string.ascii_uppercase + string.digits
            return "".join(secrets.choice(alphabet) for _ in range(length))
        if token.startswith("$word"):
            length_text = token.removeprefix("$word")
            try:
                length = max(3, min(16, int(length_text)))
            except Exception:
                length = 5
            alphabet = string.ascii_uppercase
            return "".join(secrets.choice(alphabet) for _ in range(length))
        if token.startswith("$num"):
            length_text = token.removeprefix("$num")
            try:
                length = max(2, min(12, int(length_text)))
            except Exception:
                length = 4
            return "".join(secrets.choice(string.digits) for _ in range(length))
        if token.startswith("$mix"):
            length_text = token.removeprefix("$mix")
            try:
                length = max(2, min(16, int(length_text)))
            except Exception:
                length = 6
            alphabet = string.ascii_uppercase + string.digits
            return "".join(secrets.choice(alphabet) for _ in range(length))
        if token.startswith("$day"):
            return "".join(secrets.choice(string.digits) for _ in range(4))
        if token.startswith("$ym"):
            today = QDateTime.currentDateTime().date()
            return f"{today.year()}{secrets.randbelow(12) + 1:02d}"
        if token.startswith("$id"):
            return f"{''.join(secrets.choice(string.digits) for _ in range(2))}-{''.join(secrets.choice(string.digits) for _ in range(3))}-{''.join(secrets.choice(string.digits) for _ in range(2))}"
        if token == "$phone":
            return f"1-{''.join(secrets.choice(string.digits) for _ in range(3))}-{''.join(secrets.choice(string.digits) for _ in range(3))}-{''.join(secrets.choice(string.digits) for _ in range(4))}"
        if token == "$email":
            # first.last + 2 digits @ a common provider: 1,000 x 1,000 x 90 x 7 ≈ 630 million.
            local = f"{secrets.choice(_first_name_pool())}.{secrets.choice(_last_name_pool())}".lower()
            return f"{local}{secrets.randbelow(90) + 10}@{secrets.choice(_TAG_EMAIL_DOMAINS)}"
        if token == "$url":
            # Two common surnames read like a business name: 1,000 x 1,000 x 5 = 5 million.
            first, second = (re.sub(r"[^a-z]", "", secrets.choice(_last_name_pool()).lower()) for _ in range(2))
            return f"https://www.{first}{second}{secrets.choice(_TAG_URL_SUFFIXES)}"
        if token == "$name":
            # 1,000 bundled first names x 1,000 bundled surnames (see _bundled_names).
            return f"{secrets.choice(_first_name_pool())} {secrets.choice(_last_name_pool())}"
        if token == "$city":
            return secrets.choice(_os_city_pool())
        if token == "$slug":
            words = ["hello", "launch", "email", "campaign", "update", "ready"]
            first, second = secrets.SystemRandom().sample(words, 2)
            return f"{first}-{second}"
        if token == "$alphanum":
            alphabet = string.ascii_uppercase + string.digits
            return "".join(secrets.choice(alphabet) for _ in range(16))
        if token == "$code":
            letters = "".join(secrets.choice(string.ascii_uppercase) for _ in range(2))
            digits = "".join(secrets.choice(string.digits) for _ in range(6))
            return f"{letters}-{digits}"
        if token == "$alpha":
            return "".join(secrets.choice(string.ascii_uppercase) for _ in range(7))
        if token == "$order":
            return secrets.choice(_TAG_ORDER_LABELS)
        if token == "$product":
            return secrets.choice(_TAG_PRODUCT_LABELS)
        if token == "$duration":
            return secrets.choice(_TAG_DURATION_LABELS)
        if token == "$resptime":
            return secrets.choice(_TAG_RESPTIME_LABELS)
        if token == "$total":
            return secrets.choice(_TAG_TOTAL_LABELS)
        if token == "$fullname":
            return f"{secrets.choice(_first_name_pool())} {secrets.choice(_last_name_pool())}"
        if token == "$spanishname":
            return _spanish_full_name(secrets.choice(_spanish_name_pool()))
        if token == "$date":
            today = QDateTime.currentDateTime().date()
            return f"{today.month():02d}/{today.day():02d}/{today.year()}"
        if token == "$time":
            now = QDateTime.currentDateTime().time()
            hour24 = now.hour()
            period = "AM" if hour24 < 12 else "PM"
            hour12 = hour24 % 12 or 12
            return f"{hour12:02d}:{now.minute():02d} {period}"
        if token == "$company":
            return secrets.choice(_TAG_COMPANY_NAMES)
        if token == "$amount":
            dollars = secrets.randbelow(499 - 149 + 1) + 149
            return f"${dollars}.99"
        if token == "$invoice":
            return str(secrets.randbelow(9000000) + 1000000)
        if token == "$dictionary":
            return secrets.choice(_dictionary_pool())
        return default_value

    def _build_campaign_unique_pickers(self) -> dict[str, "_UniquePicker"]:
        """One _UniquePicker per name/city/label tag, built fresh for each
        campaign send and shared by every recipient in it — see
        _UniquePicker for why. $name and $fullname share one first-name
        picker since they draw from the same pool.
        """
        first_name_picker = _UniquePicker(_first_name_pool())
        return {
            "$name": first_name_picker,
            "$fullname": first_name_picker,
            "$spanishname": _UniquePicker(_spanish_name_pool()),
            "$city": _UniquePicker(_os_city_pool()),
            "$company": _UniquePicker(_TAG_COMPANY_NAMES),
            "$order": _UniquePicker(_TAG_ORDER_LABELS),
            "$product": _UniquePicker(_TAG_PRODUCT_LABELS),
            "$duration": _UniquePicker(_TAG_DURATION_LABELS),
            "$resptime": _UniquePicker(_TAG_RESPTIME_LABELS),
            "$total": _UniquePicker(_TAG_TOTAL_LABELS),
        }

    def _generate_campaign_tag_value(
        self, token: str, default_value: str, pickers: dict[str, "_UniquePicker"]
    ) -> str:
        """Campaign-send version of _generate_random_tag_value: for the
        tokens in `pickers`, draws a value that won't repeat until every
        other value in its pool has been used once across this campaign.
        Everything else falls back to the plain (independent-per-call)
        generator, which is already effectively unique on its own (hex/
        token/uuid CSPRNG collisions are astronomically unlikely).
        """
        if token in ("$name", "$fullname"):
            return f"{pickers[token].next()} {secrets.choice(_last_name_pool())}"
        if token == "$spanishname":
            return _spanish_full_name(pickers[token].next())
        if token in pickers:
            return pickers[token].next()
        return self._generate_random_tag_value(token, default_value)

    def _current_tag_state(self) -> dict[str, object]:
        samples = self._tag_sample_values()
        return {
            "custom1": self.custom1_input.text().strip(),
            "custom2": self.custom2_input.text().strip(),
            "samples": samples,
        }

    def _apply_tag_state(self, payload: dict[str, object]) -> None:
        custom1 = str(payload.get("custom1") or "")
        custom2 = str(payload.get("custom2") or "")
        samples_raw = payload.get("samples") or {}
        samples: dict[str, str] = {}
        if isinstance(samples_raw, dict):
            for key, value in samples_raw.items():
                key_text = str(key).strip()
                value_text = str(value).strip()
                if "ezymailer" in value_text.lower():
                    # Saved preview from before $email/$url stopped using our domains.
                    value_text = self._generate_random_tag_value(key_text, "")
                if key_text:
                    samples[key_text] = value_text
        self.custom1_input.blockSignals(True)
        self.custom2_input.blockSignals(True)
        try:
            self.custom1_input.setText(custom1)
            self.custom2_input.setText(custom2)
        finally:
            self.custom1_input.blockSignals(False)
            self.custom2_input.blockSignals(False)
        self.state.custom_tag_1 = custom1
        self.state.custom_tag_2 = custom2
        merged_samples = self._tag_sample_values()
        merged_samples.update(samples)
        self.state.tag_samples = merged_samples
        for token, label in self._tag_value_labels.items():
            full_value = merged_samples.get(token, label.toolTip() or label.fullText())
            label.setFullText(full_value)
            label.setToolTip(full_value)

    def _schedule_tags_save(self) -> None:
        if self._workspace_loading:
            return
        self._tags_save_timer.start()

    def _persist_tags_state(self) -> None:
        if self._workspace_loading:
            return
        try:
            payload = self._current_tag_state()
            _upsert_tag_state(payload)
            self.state.custom_tag_1 = str(payload.get("custom1") or "")
            self.state.custom_tag_2 = str(payload.get("custom2") or "")
            self.state.tag_samples = dict(payload.get("samples") or {})
            if self.state.logged_in and self.state.auth_token:
                auth_token = self.state.auth_token

                def save_remote_tags() -> None:
                    try:
                        api_save_tags(auth_token, payload)
                    except Exception:
                        pass

                threading.Thread(
                    target=save_remote_tags,
                    name="ezymailer-tag-save",
                    daemon=True,
                ).start()
        except Exception as exc:
            self._log_action(f"Failed to save tags: {exc}")

    def _load_tags_state(self) -> None:
        payload: dict[str, object] = {}
        if self.state.logged_in and self.state.auth_token:
            try:
                api_payload = api_get_tags(self.state.auth_token)
                if isinstance(api_payload, dict):
                    remote = api_payload.get("tag_state")
                    if isinstance(remote, dict):
                        payload = remote
            except Exception:
                payload = {}
        if not payload:
            payload = _load_tag_state()
        if not payload:
            payload = self._current_tag_state()
        self._apply_tag_state(payload)

    def _regenerate_tags(self) -> None:
        payload = self._current_tag_state()
        samples = {}
        for definition in self._tag_definitions:
            token = definition["token"]
            default_value = definition["default_value"]
            samples[token] = self._generate_random_tag_value(token, default_value)
        payload["samples"] = samples
        self._apply_tag_state(payload)
        self._persist_tags_state()
        self._log_action("Regenerated tag values")
        self.notify("Tags regenerated")

    def _reset_tags_to_default(self) -> None:
        payload = {
            "custom1": "",
            "custom2": "",
            "samples": self._dynamic_tag_values(),
        }
        self._apply_tag_state(payload)
        self._persist_tags_state()
        self._log_action("Randomized tag values")
        self.notify("Tags randomized")

    def _recipient_tag_values(self, recipient: str) -> dict[str, str]:
        recipient = (recipient or "").strip()
        if not recipient:
            return {}

        local_part = recipient.split("@", 1)[0].strip()
        if not local_part:
            return {
                "$email": recipient,
                "$recipient": recipient,
                "$recipient_email": recipient,
            }

        parts = [part for part in re.split(r"[._+-]+", local_part) if part]
        first_name = parts[0].strip().title() if parts else local_part.title()
        last_name = parts[1].strip().title() if len(parts) > 1 else ""
        full_name = " ".join(part.strip().title() for part in parts) if parts else local_part.title()
        return {
            "$email": recipient,
            "$recipient": recipient,
            "$recipient_email": recipient,
            "$recipient_local_part": local_part,
            "$username": local_part,
            "$emailname": local_part,
            "$first_name": first_name,
            "$last_name": last_name,
            "$full_name": full_name,
        }

    def _customer_variable_values(self, recipient: str) -> dict[str, str]:
        recipient = (recipient or "").strip().lower()
        if not recipient:
            return {}

        payload: dict[str, object] = {}
        if self.state.logged_in and self.state.auth_token:
            try:
                api_payload = api_get_customer_variables(self.state.auth_token, recipient)
                if isinstance(api_payload, dict):
                    items = api_payload.get("items")
                    if isinstance(items, list):
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            if str(item.get("email") or "").strip().lower() != recipient:
                                continue
                            variables = item.get("variables")
                            if isinstance(variables, dict):
                                payload.update(variables)
                                break
                    else:
                        variables = api_payload.get("variables")
                        if isinstance(variables, dict):
                            payload.update(variables)
            except Exception:
                pass

        if not payload:
            payload.update(_load_customer_variables(recipient))

        normalized: dict[str, str] = {}
        for key, value in payload.items():
            key_text = str(key).strip()
            value_text = str(value).strip()
            if not key_text or not value_text:
                continue
            normalized[key_text] = value_text
            normalized[key_text.lower()] = value_text
            if not key_text.startswith("$"):
                normalized[f"${key_text}"] = value_text
        return normalized

    def _apply_tags_to_text(
        self,
        text: str,
        recipient: str = "",
        subject: str = "",
        tag_values: dict[str, str] | None = None,
    ) -> str:
        result = text or ""
        replacements = self._resolved_tag_values(recipient, subject, tag_values)

        brace_lookup = {
            key.lstrip("$").lower(): value
            for key, value in replacements.items()
            if value and key
        }

        def _replace_brace(match: re.Match[str]) -> str:
            token = match.group(1).strip().lower()
            return brace_lookup.get(token, match.group(0))

        result = re.sub(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}", _replace_brace, result)

        for token, value in sorted(replacements.items(), key=lambda item: len(item[0]), reverse=True):
            if token.startswith("$") and value:
                result = result.replace(token, value)
        return result

    def _customer_variable_records(self) -> dict[str, dict[str, str]]:
        records: dict[str, dict[str, str]] = {}
        if self.state.logged_in and self.state.auth_token:
            try:
                api_payload = api_get_customer_variables(self.state.auth_token)
                if isinstance(api_payload, dict):
                    items = api_payload.get("items")
                    if isinstance(items, list):
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            email = str(item.get("email") or "").strip().lower()
                            variables = item.get("variables")
                            if not email or not isinstance(variables, dict):
                                continue
                            merged = records.setdefault(email, {})
                            for key, value in variables.items():
                                key_text = str(key).strip()
                                value_text = str(value).strip()
                                if key_text and value_text:
                                    merged[key_text] = value_text
            except Exception:
                pass

        if records:
            return records

        return {
            email: {str(key): str(value) for key, value in variables.items() if str(key).strip() and str(value).strip()}
            for email, variables in _load_all_customer_variables().items()
        }

    def _refresh_customer_variables_table(self) -> None:
        if not hasattr(self, "customer_variables_table"):
            return
        records = self._customer_variable_records()
        rows: list[tuple[str, str, str]] = []
        for email in sorted(records.keys()):
            variables = records[email]
            for key in sorted(variables.keys()):
                rows.append((email, key, variables[key]))

        self.customer_variables_table.blockSignals(True)
        try:
            self.customer_variables_table.setRowCount(0)
            for row_index, (email, key, value) in enumerate(rows):
                self.customer_variables_table.insertRow(row_index)
                for col, text in enumerate((email, key, value)):
                    item = QTableWidgetItem(text)
                    item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                    self.customer_variables_table.setItem(row_index, col, item)
        finally:
            self.customer_variables_table.blockSignals(False)
        if self.customer_variables_table.rowCount() > 0:
            self.customer_variables_table.selectRow(0)
            self._populate_customer_variable_form_from_selection()
        else:
            self._clear_customer_variable_form()

    def _populate_customer_variable_form_from_selection(self) -> None:
        row = self.customer_variables_table.currentRow() if hasattr(self, "customer_variables_table") else -1
        if row < 0:
            return
        email_item = self.customer_variables_table.item(row, 0)
        key_item = self.customer_variables_table.item(row, 1)
        value_item = self.customer_variables_table.item(row, 2)
        if email_item is None or key_item is None or value_item is None:
            return
        self.customer_email_input.setText(email_item.text().strip())
        self.customer_variable_key_input.setText(key_item.text().strip())
        self.customer_variable_value_input.setText(value_item.text().strip())

    def _clear_customer_variable_form(self) -> None:
        self.customer_email_input.clear()
        self.customer_variable_key_input.clear()
        self.customer_variable_value_input.clear()
        if hasattr(self, "customer_variables_table"):
            self.customer_variables_table.clearSelection()

    def _persist_customer_variable_record(self) -> None:
        email = self.customer_email_input.text().strip().lower()
        key = self.customer_variable_key_input.text().strip()
        value = self.customer_variable_value_input.text().strip()
        if not email or not key or not value:
            self.notify("Enter email, variable name, and value")
            return

        current = self._customer_variable_records().get(email, {})
        current[key] = value
        _upsert_customer_variables(email, current)
        if self.state.logged_in and self.state.auth_token:
            try:
                api_save_customer_variables(self.state.auth_token, email, current)
            except Exception:
                pass
        self._refresh_customer_variables_table()
        self._log_action(f"Saved customer variable {key} for {email}")
        self.notify("Customer variable saved")

    def _delete_selected_customer_variable_record(self) -> None:
        row = self.customer_variables_table.currentRow()
        if row < 0:
            self.notify("Select a customer variable first")
            return
        email_item = self.customer_variables_table.item(row, 0)
        key_item = self.customer_variables_table.item(row, 1)
        if email_item is None or key_item is None:
            return
        email = email_item.text().strip().lower()
        key = key_item.text().strip()
        records = self._customer_variable_records()
        current = records.get(email, {})
        if key in current:
            current.pop(key, None)
        if current:
            _upsert_customer_variables(email, current)
            if self.state.logged_in and self.state.auth_token:
                try:
                    api_save_customer_variables(self.state.auth_token, email, current)
                except Exception:
                    pass
        else:
            _delete_customer_variables(email)
            if self.state.logged_in and self.state.auth_token:
                try:
                    api_delete_customer_variables(self.state.auth_token, email)
                except Exception:
                    pass
        self._refresh_customer_variables_table()
        self._clear_customer_variable_form()
        self._log_action(f"Deleted customer variable {key} for {email}")
        self.notify("Customer variable deleted")

    def _load_customer_variables_state(self) -> None:
        self._refresh_customer_variables_table()

    def _open_output_options_dialog(self, preview: bool = False) -> None:
        dialog = OutputOptionsDialog(self.window(), scale=self._scale)
        if dialog.exec() == QDialog.Accepted:
            self._log_action("Opened export options")
            if preview:
                self._log_action("Exported HTML and opened preview")
                self.notify("HTML export preview ready")
                self._preview_html_content(title="Converted HTML Preview")
            else:
                self.notify("Export options confirmed")

    def _choose_attachment_file_format(self) -> None:
        dialog = FileFormatDialog(
            self.window(),
            scale=self._scale,
            selected_format=getattr(self, "attach_format_value", "PDF document") or "PDF document",
            file_name_mode=getattr(self, "attach_file_name_mode", "auto"),
            file_name_value=getattr(self, "attach_file_name_value", ""),
        )
        if dialog.exec() == QDialog.Accepted:
            selected_formats = self._normalize_attachment_format_values(dialog.selected_formats())
            if dialog._random_checkbox is not None and dialog._random_checkbox.isChecked():
                self.attach_format_value = "Random format"
            else:
                self.attach_format_value = ", ".join(selected_formats) if selected_formats else "PDF document"
            self.attach_file_name_mode = "custom" if dialog.uses_custom_file_name() else "auto"
            self.attach_file_name_value = dialog.custom_name_input.text().strip() if dialog.uses_custom_file_name() and dialog.custom_name_input is not None else ""
            self.attach_format_label.setText(self._attachment_format_summary(self.attach_format_value))
            self._log_action(f"Selected attachment format: {self.attach_format_value}")
            self.notify(f"Format set to {self.attach_format_value}")

    def _sync_attachment_convert_controls(self, checked: bool) -> None:
        row_widget = getattr(self, "attach_format_row_widget", None)
        row_label = getattr(self, "attach_format_row_label", None)
        if row_widget is not None:
            row_widget.setVisible(checked)
        if row_label is not None:
            row_label.setVisible(checked)
        self.attach_choose_format_button.setEnabled(checked)
        self.attach_format_label.setEnabled(checked)

    def _attachment_format_summary(self, selected: str | list[str]) -> str:
        summary_map = {
            "PDF document": "PDF",
            "Excel spreadsheet (XLSX)": "XLSX",
            "Excel template (XLTX)": "XLTX",
            "PowerPoint presentation (PPTX)": "PPTX",
            "PowerPoint slideshow (PPSX)": "PPSX",
            "Word document (DOCX)": "DOCX",
        }
        if isinstance(selected, list):
            parts = [str(item).strip() for item in selected if str(item).strip()]
        else:
            selected = (selected or "").strip()
            if not selected:
                return "PDF"
            if selected == "Random format":
                return "Random"
            parts = [part.strip() for part in selected.split(",") if part.strip()]
        if not parts:
            return "PDF"
        if len(parts) == 1:
            return summary_map.get(parts[0], parts[0])
        short_parts = [summary_map.get(part, part) for part in parts]
        return f"Multiple: {', '.join(short_parts)}"

    def _normalize_attachment_format_values(self, selected: str | list[str] | tuple[str, ...]) -> list[str]:
        if isinstance(selected, (list, tuple)):
            parts = [str(item).strip() for item in selected if str(item).strip()]
        else:
            selected = (selected or "").strip()
            if not selected:
                return ["PDF document"]
            if selected == "Random format":
                return ["Random format"]
            parts = [part.strip() for part in selected.split(",") if part.strip()]
        mapping = {
            "PDF document": "PDF document",
            "Excel spreadsheet (XLSX)": "Excel spreadsheet (XLSX)",
            "Excel template (XLTX)": "Excel template (XLTX)",
            "PowerPoint presentation (PPTX)": "PowerPoint presentation (PPTX)",
            "PowerPoint slideshow (PPSX)": "PowerPoint slideshow (PPSX)",
            "Word document (DOCX)": "Word document (DOCX)",
        }
        normalized = [mapping.get(part, part) for part in parts if mapping.get(part, part)]
        return normalized or ["PDF document"]

    def _normalize_attachment_format_value(self, selected: str) -> str:
        normalized = self._normalize_attachment_format_values(selected)
        if not normalized:
            return "PDF document"
        if normalized == ["Random format"]:
            return "Random format"
        return normalized[0]

    def _attachment_format_extension(self, format_value: str) -> str:
        format_value = self._normalize_attachment_format_value(format_value)
        mapping = {
            "PDF document": ".pdf",
            "Excel spreadsheet (XLSX)": ".xlsx",
            "Excel template (XLTX)": ".xltx",
            "PowerPoint presentation (PPTX)": ".pptx",
            "PowerPoint slideshow (PPSX)": ".ppsx",
            "Word document (DOCX)": ".docx",
        }
        return mapping.get(format_value, ".out")

    def _attachment_default_name_base(self, recipient: str, subject: str) -> str:
        alphabet = string.ascii_uppercase + string.digits
        target_length = secrets.randbelow(9) + 8
        segments = min(max(secrets.randbelow(3) + 2, 2), max(target_length // 2, 2))
        lengths = [2] * segments
        remaining = target_length - (2 * segments)
        for _ in range(remaining):
            lengths[secrets.randbelow(segments)] += 1
        parts = ["".join(secrets.choice(alphabet) for _ in range(length)) for length in lengths]
        return "-".join(parts)

    def _attachment_output_name_base(
        self,
        recipient: str,
        subject: str,
        format_value: str,
        file_name_mode: str = "auto",
        file_name_value: str = "",
        resolve_tags: bool = True,
    ) -> str:
        default_base = self._attachment_default_name_base(recipient, subject)
        if str(file_name_mode or "").strip().lower() == "custom":
            raw_value = self._apply_tags_to_text(file_name_value or "", recipient, subject) if resolve_tags else (file_name_value or "")
            custom = self._sanitize_filename(raw_value)
            if custom:
                return custom
        return default_base

    def _wrap_text_as_html(self, text: str, subject: str = "") -> str:
        safe_subject = html.escape(subject.strip())
        safe_text = html.escape(text).replace("\n", "<br>")
        return f"""
        <html>
          <body style="margin:0; padding:24px; background:#1e1e1e; color:#d4d4d4; font-family:'Segoe UI Variable Text','Segoe UI',sans-serif;">
            <div style="max-width: 820px; margin: 0 auto;">
              {f'<div style="color:#569cd6; font-size:12px; letter-spacing:.4px; font-weight:700; text-transform:uppercase; margin-bottom:10px;">{safe_subject}</div>' if safe_subject else ''}
              <div style="white-space:normal; line-height:1.7; font-size:14px;">{safe_text}</div>
            </div>
          </body>
        </html>
        """

    def _build_preview_dialog(
        self,
        title: str,
        html_content: str,
        source_label: str,
        *,
        raw_html: str | None = None,
        on_save: Callable[[str], None] | None = None,
        on_download: Callable[[str], None] | None = None,
    ) -> HtmlPreviewDialog:
        dialog = HtmlPreviewDialog(
            self.window(),
            title,
            html_content,
            source_label,
            scale=self._scale,
            raw_html=raw_html,
            ai_enabled=lambda: self.state.ai_connected,
            design_with_ai=self._request_ai_html_design,
            on_save=on_save,
            image_renderer=self._render_html_preview_png,
            on_download=on_download,
        )
        self._floating_windows.append(dialog)
        dialog.finished.connect(lambda _result, d=dialog: self._remove_floating_window(d))
        dialog.destroyed.connect(lambda *_args, d=dialog: self._remove_floating_window(d))
        return dialog

    def _remove_floating_window(self, dialog: QDialog) -> None:
        if dialog in self._floating_windows:
            self._floating_windows.remove(dialog)

    _PREVIEW_SAMPLE_RECIPIENT = "john.doe@example.com"

    def _preview_tag_context(self) -> tuple[str, str, dict[str, str]]:
        """Recipient, resolved subject and one fixed set of random tag values
        for a preview, so every variable resolves the way it will when
        sending: the first recipient in the email list (or a sample address)
        stands in for $email/$emailname/{{first_name}}, and the same values
        are reused if the preview is downloaded as a PDF."""
        recipients = list(self.state.pending_recipients or [])
        if not recipients:
            recipients = self._extract_email_candidates(self.pending_emails_editor.toPlainText())
        recipient = recipients[0] if recipients else self._PREVIEW_SAMPLE_RECIPIENT
        tag_values = self._dynamic_tag_values()
        subject = self._apply_tags_to_text(self.subject_input.text().strip(), recipient, "", tag_values)
        return recipient, subject, tag_values

    def _render_html_preview_png(self, html_content: str) -> bytes:
        """Preview image for platforms without native WebKit — rendered by the
        same _render_html_to_jpg the real attachment uses. Runs off the UI
        thread (see NativeWebPreviewWidget)."""
        with tempfile.TemporaryDirectory(prefix="ezymailer-preview-") as temp_dir:
            jpg_path = Path(temp_dir) / "preview.jpg"
            self._render_html_to_jpg(html_content, jpg_path)
            return jpg_path.read_bytes()

    def _attachment_pdf_downloader(self, recipient: str, subject: str, tag_values: dict[str, str]) -> Callable[[str], None]:
        """Download PDF handler for an attachment preview: builds the PDF with
        the same HTML -> Chromium JPG -> PDF pipeline as a real send
        (_compose_attachment_paths), from the exact resolved HTML shown."""

        def download(preview_html: str) -> None:
            # Resolving again is a no-op on already-resolved HTML, and covers
            # a Design-with-AI redesign that brought raw tags back in.
            resolved_html = self._apply_tags_to_text(preview_html, recipient, subject, tag_values)
            base_name = self._attachment_output_name_base(
                recipient,
                subject,
                "PDF document",
                getattr(self, "attach_file_name_mode", "auto"),
                self._apply_tags_to_text(getattr(self, "attach_file_name_value", ""), recipient, subject, tag_values),
                resolve_tags=False,
            )
            downloads_dir = Path.home() / "Downloads"
            start_path = (downloads_dir if downloads_dir.is_dir() else Path.home()) / f"{base_name}.pdf"
            file_path, _selected = QFileDialog.getSaveFileName(self.window(), "Download PDF", str(start_path), "PDF document (*.pdf)")
            if not file_path:
                return
            output_path = Path(file_path)
            if output_path.suffix.lower() != ".pdf":
                output_path = output_path.with_suffix(".pdf")

            def build() -> str:
                with tempfile.TemporaryDirectory(prefix="ezymailer-pdf-") as temp_dir:
                    jpg_path = Path(temp_dir) / "attachment.jpg"
                    self._render_html_to_jpg(resolved_html, jpg_path)
                    pdf_path = Path(temp_dir) / "attachment.pdf"
                    self._export_jpg_to_format(jpg_path, "PDF document", pdf_path)
                    shutil.copyfile(pdf_path, output_path)
                return str(output_path)

            task = _BackgroundTask(build, self)
            self._pdf_download_tasks = getattr(self, "_pdf_download_tasks", [])
            self._pdf_download_tasks.append(task)
            self.notify("Generating PDF…")

            def done(result: object, t: _BackgroundTask = task) -> None:
                self._pdf_download_tasks.remove(t)
                self._log_action(f"Downloaded attachment PDF: {result}")
                self.notify(f"PDF saved: {Path(str(result)).name}")

            def failed(message: str, t: _BackgroundTask = task) -> None:
                self._pdf_download_tasks.remove(t)
                self._log_action(f"PDF download failed: {message}")
                QMessageBox.warning(self.window(), "Download PDF failed", message)

            task.succeeded.connect(done)
            task.failed.connect(failed)
            task.start()

        return download

    def _request_ai_html_design(self, html: str, instructions: str) -> str:
        if not self.state.ai_connected or not self.state.ai_api_key:
            raise RuntimeError("Connect an AI provider first.")
        worker = AIDesignWorker(self.state.ai_provider, self.state.ai_api_key, self.state.ai_model)
        return worker.request_redesign(html, instructions)

    def _save_attachment_widget_html(self, widget: "AttachmentDraftEditor", new_html: str) -> None:
        if widget.mode_text() == "Text Editor":
            widget.rich_editor.setHtml(new_html)
        else:
            widget.html_editor.setPlainText(new_html)

    def _preview_subject_body(self) -> None:
        recipient, subject, tag_values = self._preview_tag_context()
        subject = subject or "Subject Preview"
        current_body = self._current_body_widget()
        raw_html: str | None = None
        on_save: Callable[[str], None] | None = None
        if current_body is not None:
            body_payload = current_body.payload()
            if body_payload["mode"] == "HTML Message":
                html_content = self._apply_tags_to_text(body_payload["html_text"].strip(), recipient, subject, tag_values)
                source = f"Previewing the HTML message content for {recipient}."
                if not html_content:
                    html_content = "<html><body style='background:#1e1e1e; color:#d4d4d4; font-family:Segoe UI;'>No HTML content available.</body></html>"
                # Design with AI must edit the raw template (tags intact),
                # never the tag-substituted preview above, so Save can't
                # bake sample values over the recipient merge fields.
                raw_html = body_payload["html_text"]
                on_save = current_body.html_editor.setPlainText
            else:
                body_text = self._apply_tags_to_text(body_payload["plain_text"].strip(), recipient, subject, tag_values)
                source = f"Previewing the plain-text message as HTML for {recipient}."
                if not body_text:
                    body_text = "No message body available."
                html_content = self._wrap_text_as_html(body_text, subject)
        else:
            html_content = "<html><body style='background:#1e1e1e; color:#d4d4d4; font-family:Segoe UI;'>No message body available.</body></html>"
            source = "No active body is available."

        dialog = self._build_preview_dialog("Message Preview", html_content, source, raw_html=raw_html, on_save=on_save)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._log_action("Opened message preview")
        self.notify("Message preview opened")

    def _preview_body_editor_html(self, widget: BodyDraftEditor | None) -> None:
        if widget is None or widget.mode_text() != "HTML Message":
            self.notify("Switch to HTML body first")
            return

        recipient, subject, tag_values = self._preview_tag_context()
        html_content = self._apply_tags_to_text(widget.html_editor.toPlainText().strip(), recipient, subject, tag_values)
        if not html_content:
            self.notify("Add HTML content first")
            return

        title = widget.title_text() or "HTML Body Preview"
        dialog = self._build_preview_dialog(
            title,
            html_content,
            f"Previewing the selected HTML body for {recipient}.",
            raw_html=widget.html_editor.toPlainText(),
            on_save=widget.html_editor.setPlainText,
        )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._log_action(f"Opened body preview: {title}")
        self.notify("Body preview opened")

    def _preview_html_content(self, title: str = "HTML Preview") -> None:
        current_widget = self._current_attachment_widget()
        recipient, subject, tag_values = self._preview_tag_context()
        html_content = ""
        raw_html: str | None = None
        on_save: Callable[[str], None] | None = None
        on_download: Callable[[str], None] | None = None
        if current_widget is not None:
            raw_html = current_widget.content_html()
            html_content = self._apply_tags_to_text(raw_html.strip(), recipient, subject, tag_values)
            on_save = lambda new_html, w=current_widget: self._save_attachment_widget_html(w, new_html)
        elif hasattr(self, "html_editor") and isinstance(self.html_editor, QTextEdit):
            raw_html = self.html_editor.toPlainText()
            html_content = self._apply_tags_to_text(raw_html.strip(), recipient, subject, tag_values)
            on_save = self.html_editor.setPlainText
        if html_content:
            on_download = self._attachment_pdf_downloader(recipient, subject, tag_values)
        else:
            html_content = "<html><body style='background:#1e1e1e; color:#d4d4d4; font-family:Segoe UI;'>No HTML template available.</body></html>"
        dialog = self._build_preview_dialog(
            title,
            html_content,
            f"Previewing the HTML template for {recipient}.",
            raw_html=raw_html,
            on_save=on_save,
            on_download=on_download,
        )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._log_action(f"Opened {title.lower()}")
        self.notify("HTML preview opened")

    def _tag_card(self, title: str, token: str, description: str, value: str) -> QWidget:
        card = QFrame()
        card.setObjectName("panelCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        card.setMinimumWidth(0)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(_scaled_int(10, self._scale), _scaled_int(9, self._scale), _scaled_int(10, self._scale), _scaled_int(9, self._scale))
        layout.setSpacing(_scaled_int(4, self._scale))

        header = QHBoxLayout()
        header.setSpacing(_scaled_int(6, self._scale))
        title_label = _ElidingLabel(title)
        title_label.setObjectName("sectionTitle")
        title_label.setToolTip(title)
        token_label = QLabel(token)
        token_label.setObjectName("windowPill")
        header.addWidget(title_label, 1)
        header.addWidget(token_label, 0)
        layout.addLayout(header)

        row = QHBoxLayout()
        row.setSpacing(_scaled_int(6, self._scale))
        token_value = _ElidingLabel(value or token)
        token_value.setObjectName("sectionSubtitle")
        token_value.setToolTip(value or token)
        copy_button = QPushButton("Copy")
        copy_button.setObjectName("secondaryButton")
        copy_button.clicked.connect(lambda _checked=False, token=token: self._copy_to_clipboard(token, "tag"))
        copy_button.setToolTip(f"Copy {token} to clipboard")
        row.addWidget(token_value, 1)
        row.addWidget(copy_button, 0)
        layout.addLayout(row)

        desc = _ElidingLabel(description)
        desc.setObjectName("sectionHint")
        desc.setToolTip(description)
        layout.addWidget(desc)

        self._tag_value_labels[token] = token_value

        return card

    def _has_active_session(self) -> bool:
        return bool(self._browser_sessions) or bool(self._api_accounts) or self._campaign_active

    def _update_sending_mode_lock(self) -> None:
        """EzySMTP only ever sends via SMTP; nothing to lock/unlock."""
        return

    def _sync_sending_mode_buttons(self) -> None:
        """No sending-mode toggle in EzySMTP (SMTP is the only mode)."""
        return

    def _apply_sending_mode_visibility(self) -> None:
        self.smtp_section.setVisible(True)
        self.session_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        subtitle = getattr(self, "sessions_subtitle_label", None)
        if subtitle is not None:
            subtitle.setText("SMTP credentials and their sending progress.")

    def _set_sending_mode(self, mode: str) -> None:
        """EzySMTP only ever sends via SMTP; retained as a no-op for callers."""
        return

    def _set_body_mode(self, mode: str) -> None:
        self.state.body_mode = mode
        self.normal_message_button.setChecked(mode == "Normal Message")
        self.html_message_button.setChecked(mode == "HTML Message")
        current_body = self._current_body_widget()
        if current_body is not None:
            current_body.set_mode(mode)
        if self.state.username:
            username = self.state.username

            def persist_body_mode() -> None:
                try:
                    upsert_setting(username, "body_mode", mode)
                except Exception:
                    pass

            threading.Thread(
                target=persist_body_mode,
                name="ezymailer-body-mode-save",
                daemon=True,
            ).start()
        self._schedule_subject_body_save()
        label = "Plain Text" if mode == "Normal Message" else "HTML Body"
        self._log_action(f"Body mode set to {label}")
        self.notify(f"Body mode changed to {label}")

    def _current_browser_state_payload(self) -> dict[str, object]:
        return {
            "smtp_host": self.state.smtp_host,
            "smtp_port": int(self.state.smtp_port),
            "smtp_security": self.state.smtp_security,
            "smtp_credentials": [dict(item) for item in self.state.smtp_credentials],
            "smtp_sender_name_mode": self.state.smtp_sender_name_mode,
            "smtp_sender_name_custom": self.state.smtp_sender_name_custom,
            "smtp_test_email": self.state.smtp_test_email,
        }

    def _apply_browser_state_payload(self, payload: dict[str, object]) -> None:
        self._apply_smtp_state_payload(payload)
        self._apply_sending_mode_visibility()

    def _apply_smtp_state_payload(self, payload: dict[str, object]) -> None:
        self.state.smtp_host = str(payload.get("smtp_host") or smtp_sender.DEFAULT_HOST).strip() or smtp_sender.DEFAULT_HOST
        try:
            self.state.smtp_port = max(1, min(65535, int(payload.get("smtp_port") or smtp_sender.DEFAULT_PORT)))
        except Exception:
            self.state.smtp_port = smtp_sender.DEFAULT_PORT
        security = str(payload.get("smtp_security") or "Auto")
        self.state.smtp_security = security if security in smtp_sender.SECURITY_OPTIONS else "Auto"
        name_mode = str(payload.get("smtp_sender_name_mode") or "Auto")
        self.state.smtp_sender_name_mode = name_mode if name_mode in smtp_sender.SENDER_NAME_OPTIONS else "Auto"
        self.state.smtp_sender_name_custom = str(payload.get("smtp_sender_name_custom") or "")
        self.state.smtp_test_email = str(payload.get("smtp_test_email") or "")
        api_mode = str(payload.get("api_sender_name_mode") or smtp_sender.ACCOUNT_SENDER_NAME)
        self.state.api_sender_name_mode = api_mode if api_mode in smtp_sender.API_SENDER_NAME_OPTIONS else smtp_sender.ACCOUNT_SENDER_NAME
        self.state.api_sender_name_custom = str(payload.get("api_sender_name_custom") or "")
        raw_api_names = payload.get("api_sender_names") or {}
        self.state.api_sender_names = (
            {str(k).lower(): str(v) for k, v in raw_api_names.items() if v} if isinstance(raw_api_names, dict) else {}
        )
        for widget in (self.api_sender_name_combo, self.api_sender_name_input):
            widget.blockSignals(True)
        try:
            self.api_sender_name_combo.setCurrentText(self.state.api_sender_name_mode)
            self.api_sender_name_input.setText(self.state.api_sender_name_custom)
        finally:
            for widget in (self.api_sender_name_combo, self.api_sender_name_input):
                widget.blockSignals(False)
        self.api_sender_name_input.setVisible(self.state.api_sender_name_mode == "Custom")
        raw_credentials = payload.get("smtp_credentials") or []
        self.state.smtp_credentials = [
            {
                "email": str(item.get("email") or "").strip(),
                "password": str(item.get("password") or ""),
                # Fixed name for the "Auto" sender-name option, assigned on first send.
                "sender_name": str(item.get("sender_name") or ""),
            }
            for item in (raw_credentials if isinstance(raw_credentials, list) else [])
            if isinstance(item, dict) and str(item.get("email") or "").strip() and item.get("password")
        ]
        self._rebuild_smtp_accounts()
        widgets = (
            self.smtp_sender_name_combo,
            self.smtp_sender_name_input,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.smtp_sender_name_combo.setCurrentText(self.state.smtp_sender_name_mode)
            self.smtp_sender_name_input.setText(self.state.smtp_sender_name_custom)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._refresh_smtp_connection_summary()
        self._refresh_smtp_section()

    def _smtp_settings_changed(self, *_args) -> None:
        self.state.smtp_sender_name_mode = self.smtp_sender_name_combo.currentText()
        self.state.smtp_sender_name_custom = self.smtp_sender_name_input.text().strip()
        self._refresh_smtp_section()
        # Debounced: typing a custom name shouldn't write the local DB per keystroke.
        self._smtp_save_timer.start()

    def _limit_spins(self) -> tuple[QSpinBox, ...]:
        """Every "Per sender limit" control: the sidebar one + Settings."""
        return (self.smtp_limit_spin, self.sender_limit)

    def _configure_limit_spin(self, spin: QSpinBox, tooltip: str) -> None:
        spin.setRange(1, SENDER_LIMIT_MAX)
        spin.setValue(int(self.state.sender_limit))
        spin.setObjectName("windowSpin")
        spin.setToolTip(tooltip)
        spin.valueChanged.connect(self._sender_limit_changed)

    def _sender_limit_changed(self, value: int) -> None:
        """Keep every Per sender limit control on one value (Settings is the saved one)."""
        value = max(1, int(value))
        self.state.sender_limit = value
        for spin in self._limit_spins():
            if spin.value() != value:
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)
        self._refresh_smtp_section()
        self._schedule_sending_settings_save()

    def _sender_limit_changed_quiet(self, value: int) -> None:
        """Mirror a loaded Settings value into the sidebar controls without saving."""
        self.smtp_limit_spin.blockSignals(True)
        self.smtp_limit_spin.setValue(max(1, int(value)))
        self.smtp_limit_spin.blockSignals(False)
        self._refresh_smtp_section()

    def _row_limit(self, row) -> int:
        """Per-sender limit for one Active Sessions row (credential, account or window)."""
        return max(1, int(self.state.sender_limit))

    def _mode_limit(self) -> int:
        return max(1, int(self.state.sender_limit))

    def _refresh_smtp_section(self) -> None:
        count = len(self.state.smtp_credentials)
        if count:
            noun = "credential" if count == 1 else "credentials"
            capacity = count * int(self.state.sender_limit)
            self.smtp_capacity_label.setText(f"{count} {noun} • up to {capacity} emails")
        self.smtp_capacity_label.setVisible(bool(count))
        self.smtp_clear_button.setEnabled(bool(count) and not self._campaign_active)
        self.smtp_sender_name_input.setVisible(self.state.smtp_sender_name_mode == "Custom")

    def _rebuild_smtp_accounts(self) -> None:
        """Keep one SmtpAccountHandle per saved credential, preserving live ones."""
        existing = {account.account_email.lower(): account for account in self._smtp_accounts}
        accounts: list[SmtpAccountHandle] = []
        for item in self.state.smtp_credentials:
            email = str(item["email"])
            account = existing.get(email.lower())
            if account is None:
                account = SmtpAccountHandle(session_id=f"smtp:{uuid.uuid4().hex[:10]}", title=email, account_email=email)
            account.password = str(item["password"])
            accounts.append(account)
        self._smtp_accounts = accounts

    def _upload_smtp_credentials(self) -> None:
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Upload SMTP credentials",
            "",
            "Credential files (*.csv *.xlsx *.xls *.txt);;CSV files (*.csv);;Excel files (*.xlsx *.xls);;All files (*)",
        )
        if not file_paths:
            return
        index = {str(item["email"]).lower(): item for item in self.state.smtp_credentials}
        added = updated = 0
        for file_name in file_paths:
            path = Path(file_name)
            try:
                parsed = smtp_sender.read_credentials_file(path)
            except Exception as exc:
                self._log_action(f"Could not read SMTP credential file {path.name}: {exc}")
                continue
            if not parsed:
                self._log_action(f"No email + password rows found in {path.name}")
            for email, password in parsed:
                current = index.get(email.lower())
                if current is None:
                    current = {"email": email, "password": password, "sender_name": ""}
                    self.state.smtp_credentials.append(current)
                    index[email.lower()] = current
                    added += 1
                elif current["password"] != password:
                    current["password"] = password
                    updated += 1
        if not (added or updated):
            self.notify("No new SMTP credentials found — use the Sample file's Email, Password columns")
            return
        self._rebuild_smtp_accounts()
        self._refresh_smtp_section()
        self._refresh_sessions()
        self._persist_browser_state()
        message = f"Added {added} SMTP credential(s)" + (f", updated {updated}" if updated else "")
        self._log_action(message)
        self.notify(message)

    def _download_smtp_sample(self) -> None:
        default_path = Path.home() / "Downloads" / "smtp-credentials-sample.csv"
        file_name, _ = QFileDialog.getSaveFileName(
            self,
            "Save sample SMTP credentials file",
            str(default_path),
            "CSV files (*.csv)",
        )
        if not file_name:
            return
        path = Path(file_name)
        if path.suffix.lower() != ".csv":
            path = path.with_suffix(".csv")
        try:
            path.write_text(smtp_sender.SAMPLE_CREDENTIALS_CSV, encoding="utf-8")
        except Exception as exc:
            self.notify(f"Could not save the sample file: {exc}")
            return
        self._log_action(f"Saved sample SMTP credentials file to {path}")
        self.notify(f"Sample saved: {path.name}")

    def _remove_smtp_credential(self, email: str) -> None:
        if self._campaign_active:
            self.notify("Wait for the campaign to finish before removing credentials")
            return
        self.state.smtp_credentials = [
            item for item in self.state.smtp_credentials if str(item["email"]).lower() != email.lower()
        ]
        self._rebuild_smtp_accounts()
        self._refresh_smtp_section()
        self._refresh_sessions()
        self._persist_browser_state()
        self._log_action(f"Removed SMTP credential {email}")

    def _clear_smtp_credentials(self) -> None:
        if self._campaign_active or not self.state.smtp_credentials:
            return
        reply = QMessageBox.question(
            self,
            "Clear SMTP credentials",
            f"Remove all {len(self.state.smtp_credentials)} SMTP credential(s)?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self.state.smtp_credentials = []
        self._rebuild_smtp_accounts()
        self._refresh_smtp_section()
        self._refresh_sessions()
        self._persist_browser_state()
        self._log_action("Cleared all SMTP credentials")

    def _lane_rows(self) -> list:
        """Active Sessions rows that can send in the current sending mode."""
        return list(self._smtp_accounts)

    @staticmethod
    def _row_can_send(row) -> bool:
        return True

    @staticmethod
    def _row_name(row) -> str:
        return getattr(row, "account_email", "") or row.title

    def _lane_status(self, row) -> str:
        if row.halt_reason:
            return row.halt_status or "Error"
        if row.lane_state == "running":
            return "Stopped" if row.paused else "Sending"
        if row.lane_state == "queued":
            return "Queued"
        if row.lane_state == "done":
            # Every attempt failed: don't show it as a successful finish.
            return "Failed" if row.errors and not row.send_completed else "Done"
        return "Ready"

    def _lane_row_action(self, row) -> None:
        """Start/Stop on one Active Sessions row.

        Running → Stop pauses just this row. Otherwise Start sends from it
        right away: it joins the running campaign, or starts a new one with
        this row alone.
        """
        name = self._row_name(row)
        if row.lane_state == "running":
            row.paused = not row.paused
            self._log_action(f"{'Stopped' if row.paused else 'Resumed'} {name}")
        elif self._campaign_active:
            queue = self._lane_queue
            if queue is None:
                self.notify("Wait for the current campaign to finish")
                return
            if row.halt_reason:
                self.notify(f"{name}: {self._lane_status(row)} — check its error details")
                return
            if row.lane_state == "done":
                self.notify(f"{name} already finished its share of this campaign")
                return
            if queue.remaining() == 0:
                self.notify("No emails left to send in this campaign")
                return
            if row.lane_state == "queued":
                self._start_queued_row_now(row)
            else:
                self._launch_row(row)
            self._log_action(f"Started {name}")
        else:
            self._start_single_row(row)
        self._refresh_sessions()

    _smtp_row_action = _lane_row_action

    def _start_queued_row_now(self, row) -> None:
        jobs = [job for job in self._campaign_worker_queue if job.get("queue_lane", (None,))[0] is row]
        self._campaign_worker_queue = [job for job in self._campaign_worker_queue if job not in jobs]
        for job in jobs:
            self._start_queue_lane_job(job)

    def _open_row_test(self, row) -> None:
        dialog = SmtpTestDialog(
            self,
            scale=self._scale,
            account_email=self._row_name(row),
            test_email=self.state.smtp_test_email,
            send_fn=lambda email, r=row: self._start_row_test_send(r, email),
        )
        dialog.exec()

    _open_smtp_test = _open_row_test

    def _test_email_task(self, row, recipient: str) -> tuple[dict[str, str], list[str], str, bool]:
        """The current subject/body/attachment for one test recipient (tags resolved)."""
        payload = self._current_campaign_payload() or {}
        subject_values = payload.get("subjects")
        subject_template: str | list[str] = (
            [str(item).strip() for item in subject_values if str(item).strip()] if isinstance(subject_values, list) else ""
        ) or str(payload.get("subject") or "").strip()
        body_mode = str(payload.get("body_mode") or "")
        body_template = self._campaign_body_text(
            str(payload.get("body_text") or ""), str(payload.get("body_html") or ""), body_mode
        )
        body_html_template = self._campaign_body_html(str(payload.get("body_html") or ""), body_mode)
        if not subject_template:
            subject_template = "EzySMTP test email"
        if not body_template:
            body_template = f"This is a test email from EzySMTP, sent by {self._row_name(row)}."
        attachment_html = str(payload.get("attachment_html") or "").strip()
        attachment_formats = self._normalize_attachment_format_values(
            payload.get("attachment_formats") or payload.get("attachment_format") or self.attach_format_value or "PDF document"
        )
        file_name_mode = str(payload.get("attachment_file_name_mode") or self.attach_file_name_mode or "auto")
        file_name_value = str(payload.get("attachment_file_name_value") or self.attach_file_name_value or "")
        task = self._campaign_task_factory(
            subject_template, body_template, attachment_html, attachment_formats, file_name_value, body_html_template
        )(recipient)
        return task, attachment_formats, file_name_mode, bool(self.attach_convert_checkbox.isChecked())

    def _start_row_test_send(self, row, recipient: str) -> "_BackgroundTask":
        """Snapshot the current setup on the GUI thread, then send one test email off it."""
        if recipient != self.state.smtp_test_email:
            self.state.smtp_test_email = recipient
            self._persist_browser_state()
        task, attachment_formats, file_name_mode, convert_enabled = self._test_email_task(row, recipient)
        sender_name = self._row_sender_name(row, self._build_campaign_unique_pickers(), self._taken_sender_names())
        self._persist_sender_names_if_changed()

        def build_attachments(temp_dir: Path) -> list[Path]:
            if not task["attachment_html"].strip():
                return []
            return self._compose_attachment_paths(
                recipient,
                task["subject"],
                task["attachment_html"],
                attachment_formats,
                file_name_mode,
                task["file_name_value"],
                convert_enabled,
                already_resolved=True,
                temp_dir=temp_dir,
            )

        host, port, security = self.state.smtp_host, int(self.state.smtp_port), self.state.smtp_security
        email, password = row.account_email, row.password

        def send() -> str:
            temp_dir = Path(tempfile.mkdtemp(prefix="ezymailer-test-"))
            try:
                attachment_paths = build_attachments(temp_dir)
                client = smtp_sender.connect(host, port, security, email, password)
                try:
                    smtp_sender.send_message(
                        client, email, recipient, task["subject"], task["body_text"],
                        sender_name=sender_name, html_body=task.get("body_html") or None,
                        attachment_paths=attachment_paths,
                    )
                finally:
                    smtp_sender.close(client)
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)
            return sender_name

        background = _BackgroundTask(send, self)
        self._smtp_test_tasks.append(background)
        name = self._row_name(row)

        def forget(*_args, t: _BackgroundTask = background) -> None:
            if t in self._smtp_test_tasks:
                self._smtp_test_tasks.remove(t)

        background.succeeded.connect(lambda _n, r=recipient: (forget(), self._log_action(f"Test email sent from {name} to {r}")))
        background.failed.connect(lambda message: (forget(), self._log_action(f"Test email from {name} failed: {message}")))
        return background

    _start_smtp_test_send = _start_row_test_send

    def _show_row_errors(self, row) -> None:
        dialog = SmtpErrorsDialog(self, scale=self._scale, account=row)
        dialog.exec()
        if dialog.cleared:
            row.errors.clear()
            self._refresh_sessions()

    _show_smtp_errors = _show_row_errors

    def _load_browser_state(self) -> None:
        payload = _load_ui_state(LOCAL_BROWSER_STATE_KEY)
        if not isinstance(payload, dict):
            payload = {}
        self._apply_browser_state_payload(payload)

    def _persist_browser_state(self) -> None:
        if self._workspace_loading:
            return
        _upsert_ui_state(LOCAL_BROWSER_STATE_KEY, self._current_browser_state_payload())

    def _browser_binary(self) -> Path | None:
        env_binary = os.getenv("EZYM_MAILER_BROWSER_BINARY", "").strip()
        if env_binary:
            candidate = Path(env_binary).expanduser()
            if candidate.exists():
                return candidate
        # The Playwright-managed Chromium build matches the bundled driver
        # and is therefore the stable default for multi-tab automation.
        bundled_browser_dir = _bundled_browser_dir()
        return (
            (_cached_browser_binary(bundled_browser_dir) if bundled_browser_dir else None)
            or _cached_browser_binary(_browser_cache_dir())
            or _installed_browser_binary()
        )

    def _handle_reset(self) -> None:
        self.state.body_mode = "Normal Message"
        self.state.ai_provider = "ChatGPT"
        self.state.ai_api_key = ""
        self.state.ai_model = ""
        self.state.ai_connected = False
        self.state.ai_available_models = []
        self._available_ai_models = []
        self.ai_provider_combo.blockSignals(True)
        self.ai_provider_combo.setCurrentText("ChatGPT")
        self.ai_provider_combo.blockSignals(False)
        self.ai_api_key_input.clear()
        self._persist_browser_state()
        self._refresh_controls()
        self._log_action("Reset workspace to defaults")
        self.notify("Workspace reset to defaults")

    def _current_campaign_payload(self) -> dict[str, object]:
        recipients = self._extract_email_candidates(self.pending_emails_editor.toPlainText())
        subject = self.subject_input.text().strip()
        subjects = [
            self._subject_item_subject(self.subject_drafts_list.item(index)).strip()
            for index in range(self.subject_drafts_list.count())
        ]
        subjects = [item for item in subjects if item]
        if subject and subject not in subjects:
            subjects.insert(0, subject)
        current_body = self._current_body_widget()
        body_text = ""
        body_html = ""
        body_mode = ""
        if current_body is not None:
            payload = current_body.payload()
            body_text = str(payload.get("plain_text") or "").strip()
            body_html = str(payload.get("html_text") or "").strip()
            body_mode = str(payload.get("mode") or "")
        attachment_widget = self._current_attachment_widget()
        attachment_html = attachment_widget.content_html().strip() if attachment_widget is not None else ""
        return {
            "recipients": recipients,
            "subject": subject,
            "subjects": subjects,
            "body_text": body_text,
            "body_html": body_html,
            "body_mode": body_mode,
            "attachment_html": attachment_html,
            "attachment_format": self.attach_format_value,
            "attachment_formats": self._normalize_attachment_format_values(self.attach_format_value),
            "attachment_file_name_mode": self.attach_file_name_mode,
            "attachment_file_name_value": self.attach_file_name_value,
        }

    def _campaign_missing_fields(self, payload: dict[str, object] | None = None) -> list[str]:
        payload = payload or self._current_campaign_payload()
        missing: list[str] = []
        recipients = payload.get("recipients") or []
        if not isinstance(recipients, list) or not recipients:
            missing.append("customer emails")
        if not str(payload.get("subject") or "").strip():
            missing.append("subject")
        if not (str(payload.get("body_text") or "").strip() or str(payload.get("body_html") or "").strip()):
            missing.append("body content")
        return missing

    _MISSING_FIELD_TABS = {
        "customer emails": "Customer emails — add them in the Data tab",
        "subject": "Subject — add one in the Subject + Body tab",
        "body content": "Body — write one in the Subject + Body tab",
    }

    def _warn_missing_campaign_fields(self, missing: list[str]) -> None:
        details = "\n".join(f"• {self._MISSING_FIELD_TABS.get(item, item)}" for item in missing)
        QMessageBox.warning(
            self,
            "Missing campaign information",
            f"Please add the following before sending:\n\n{details}",
        )
        joined = ", ".join(missing)
        self.notify(f"Add {joined} before starting the campaign")
        self._log_action(f"Campaign blocked: missing {joined}")

    def _refresh_campaign_action_state(self) -> None:
        self._update_campaign_action_state()

    def _reset_campaign_form_state(self, confirm: bool = True) -> None:
        if self._campaign_active or self._campaign_threads:
            self.notify("Cancel the campaign and wait for all sending tabs to stop before resetting")
            return
        if confirm:
            reply = QMessageBox.question(
                self,
                "Reset All",
                "Clear customer emails, subjects + body, and attachment content?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        self._workspace_loading = True
        try:
            self._pending_campaign_payload = None
            self.progress_bar.setValue(0)
            self.campaign_progress_text.setText("0 / 0 sent")
            self._campaign_send_log_entries.clear()
            self._campaign_total = 0
            self._campaign_completed = 0
            self._delete_campaign_workspace_state()
            self._clear_pending_emails()
            self.subject_drafts_list.blockSignals(True)
            try:
                self.subject_drafts_list.clear()
            finally:
                self.subject_drafts_list.blockSignals(False)
            self.subject_input.blockSignals(True)
            try:
                self.subject_input.clear()
            finally:
                self.subject_input.blockSignals(False)
            self.state.subject_text = ""
            self._clear_subject_selection()
            self._load_body_tabs_from_state()
            self._clear_subject_body()
            self._load_attachment_tabs_from_local()
            self._refresh_sessions()
            self._refresh_controls()
        finally:
            self._workspace_loading = False
        self._log_action("Reset campaign workspace to defaults")
        self.notify("Campaign form reset to defaults")
        self._refresh_campaign_action_state()

    def _delete_campaign_workspace_state(self) -> None:
        try:
            _delete_ui_state(LOCAL_PENDING_EMAILS_STATE_KEY)
            _delete_ui_state(LOCAL_SUBJECT_STATE_KEY)
            _delete_ui_state(LOCAL_BODY_STATE_KEY)
            _delete_attachment_state()
            _delete_local_drafts("attachment")
        except Exception as exc:
            self._log_action(f"Failed to clear campaign workspace state: {exc}")

    def _append_campaign_send_log(self, message: str) -> None:
        if not self._is_campaign_sent_log(message):
            return
        self._campaign_send_log_entries.append(message)
        # Keep memory and redraw cost bounded during very large campaigns.
        if len(self._campaign_send_log_entries) > 2000:
            del self._campaign_send_log_entries[:-2000]
        self._sync_plain_log_view(
            self.send_log_view,
            self._campaign_send_log_entries,
            "_rendered_send_log_entries",
            "[--:--:--] No send events yet.",
            80,
        )
        self._schedule_campaign_runtime_ui_refresh()

    @staticmethod
    def _is_campaign_sent_log(message: str) -> bool:
        # This used to show ONLY "... sent ..." lines, silently dropping
        # every failure/cancellation/setup-error message from the visible
        # log — a real send failure looked identical to "nothing is
        # happening" (0% progress, empty log), with the actual reason
        # never shown anywhere. Now only the noisy per-attempt retry lines
        # ("attempt 1/3 failed for x: ...") are hidden; every definitive
        # per-recipient outcome and setup error is shown.
        return not re.search(r"attempt\s+\d+/\d+\s+failed", str(message or ""))

    def _update_campaign_action_state(self) -> None:
        runtime_busy = self._campaign_active or bool(self._campaign_threads)
        missing_fields = self._campaign_missing_fields()
        # Missing fields don't disable the button: clicking it opens a dialog
        # that says exactly what to fill in (a disabled button gives no feedback).
        can_start = self.state.logged_in and not runtime_busy
        primary_label = "Start Campaign"
        if self._campaign_active:
            primary_label = "Resume Campaign" if self._campaign_paused else "Pause Campaign"
        self.start_campaign_button.setText(primary_label)
        self.start_campaign_button.setEnabled(can_start if not self._campaign_active else True)
        # A disabled button gives zero feedback on click — the tooltip is
        # the only way to learn why, so it must say what's actually missing
        # instead of a static "Start the email sending workflow" caption.
        if not self._campaign_active and missing_fields:
            self.start_campaign_button.setToolTip(
                "Add " + ", ".join(missing_fields) + " before starting the campaign"
            )
        elif not self._campaign_active and not self.state.logged_in:
            self.start_campaign_button.setToolTip("Sign in first to start a campaign")
        else:
            self.start_campaign_button.setToolTip("Start the email sending workflow")
        self.campaign_pause_button.setVisible(self._campaign_active)
        self.campaign_pause_button.setEnabled(self._campaign_active)
        self.campaign_pause_button.setText("Resume Campaign" if self._campaign_paused else "Pause Campaign")
        self.campaign_cancel_button.setVisible(self._campaign_active)
        self.campaign_cancel_button.setEnabled(self._campaign_active)
        self.campaign_reset_all_button.setEnabled(not runtime_busy)
        for control in (
            self.sender_limit,
            self.smtp_settings_button,
            self.smtp_upload_button,
            self.smtp_limit_spin,
            self.smtp_sender_name_combo,
            self.smtp_sender_name_input,
        ):
            control.setEnabled(not runtime_busy)
        self._refresh_smtp_section()
        self._update_sending_mode_lock()
        for control in (
            getattr(self, "data_load_button", None),
            getattr(self, "data_clear_button", None),
            getattr(self, "data_validate_button", None),
        ):
            if control is not None:
                control.setEnabled(not runtime_busy)
        self.pending_emails_editor.setReadOnly(runtime_busy)
        if self._campaign_total:
            remaining = max(self._campaign_total - self._campaign_completed, 0)
            self.campaign_progress_text.setText(f"{self._campaign_completed} / {self._campaign_total} sent • {remaining} remaining")
        else:
            self.campaign_progress_text.setText("0 / 0 sent")

    def _campaign_task_factory(
        self,
        subject_template: str | list[str],
        body_template: str,
        attachment_html: str,
        attachment_formats: list[str],
        file_name_value: str,
        body_html_template: str = "",
    ) -> Callable[[str], dict[str, str]]:
        """Capture immutable campaign data and personalize one queued recipient locally."""
        custom1 = self.custom1_input.text().strip()
        custom2 = self.custom2_input.text().strip()
        tag_definitions = [dict(item) for item in self._tag_definitions]
        default_attachment_format = attachment_formats[0] if attachment_formats else self.attach_format_value
        # Fresh per campaign send, shared by every recipient below, so
        # $name/$fullname/$city/$company/$order/... don't repeat a value
        # until every other value in that tag's pool has been used once.
        unique_pickers = self._build_campaign_unique_pickers()
        customer_records: dict[str, dict[str, object]] | None = None
        customer_records_lock = threading.Lock()

        def customer_values(recipient: str) -> dict[str, str]:
            nonlocal customer_records
            if customer_records is None:
                # The first browser worker loads the optional local variable
                # snapshot. No database or network access happens on Start.
                with customer_records_lock:
                    if customer_records is None:
                        try:
                            customer_records = _load_all_customer_variables()
                        except Exception:
                            customer_records = {}
            raw_values = customer_records.get(recipient.strip().lower(), {})
            normalized: dict[str, str] = {}
            for key, value in raw_values.items():
                key_text = str(key).strip()
                value_text = str(value).strip()
                if not key_text or not value_text:
                    continue
                normalized[key_text] = value_text
                normalized[key_text.lower()] = value_text
                if not key_text.startswith("$"):
                    normalized[f"${key_text}"] = value_text
            return normalized

        def apply_values(value: str, replacements: dict[str, str]) -> str:
            result = value or ""
            brace_lookup = {
                key.lstrip("$").lower(): replacement
                for key, replacement in replacements.items()
                if key and replacement
            }
            result = re.sub(
                r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}",
                lambda match: brace_lookup.get(match.group(1).strip().lower(), match.group(0)),
                result,
            )
            for token, replacement in sorted(replacements.items(), key=lambda item: len(item[0]), reverse=True):
                if token.startswith("$") and replacement:
                    result = result.replace(token, replacement)
            return result

        def build_task(recipient: str) -> dict[str, str]:
            dynamic_values = {
                item["token"]: self._generate_campaign_tag_value(item["token"], item["default_value"], unique_pickers)
                for item in tag_definitions
            }
            replacements = {"$custom1": custom1, "$custom2": custom2, "$subject": ""}
            replacements.update(dynamic_values)
            replacements.update(self._recipient_tag_values(recipient))
            replacements.update(customer_values(recipient))
            selected_subject = (
                random.choice(subject_template)
                if isinstance(subject_template, list) and subject_template
                else str(subject_template)
            )
            subject = apply_values(selected_subject, replacements)
            replacements["$subject"] = subject
            return {
                "recipient": recipient,
                "subject": subject,
                "body_text": apply_values(body_template, replacements),
                "body_html": apply_values(body_html_template, replacements),
                "attachment_html": apply_values(attachment_html, replacements),
                "attachment_format": default_attachment_format,
                "file_name_value": apply_values(file_name_value, replacements),
            }

        return build_task

    def _queue_campaign_job(self, job: dict[str, object]) -> None:
        session = job["session"]
        session.send_completed = 0
        session.send_total = int(job["task_total"])
        lane_id = str(session.session_id)
        self._campaign_worker_progress.setdefault(lane_id, 0)
        self._campaign_worker_totals[lane_id] = int(job["task_total"])
        self._refresh_window_campaign_counts(refresh_ui=False)
        self._schedule_campaign_runtime_ui_refresh()
        thread = QThread(self)
        send_callback = job.get("send_callback", self._send_via_smtp)
        worker_cls = job.get("worker_cls", CampaignSendWorker)
        worker = worker_cls(
            session,
            None,
            self._campaign_pause_event,
            self._campaign_cancel_event,
            send_callback,
            recipient_queue_path=job["recipient_queue_path"],
            task_factory=job["task_factory"],
            task_total=int(job["task_total"]),
            window_label=str(job["window_label"]),
            delay_mode=getattr(self.state, "delay_type", "Fixed"),
            delay_from=float(getattr(self.state, "delay_from", DEFAULT_SEND_DELAY_SECONDS)),
            delay_to=float(getattr(self.state, "delay_to", DEFAULT_SEND_DELAY_SECONDS)),
            retry_count=int(getattr(self.state, "retry_count", 3)),
            retry_enabled=bool(getattr(self.state, "retry_enabled", True)),
            automatic_no_delay=bool(getattr(self.state, "automatic_no_delay", False)),
            convert_enabled=bool(self.attach_convert_checkbox.isChecked()),
            attachment_formats=self._normalize_attachment_format_values(
                self._pending_campaign_payload.get("attachment_formats")
                or self._pending_campaign_payload.get("attachment_format")
                or self.attach_format_value
            ),
            file_name_mode=str(self._pending_campaign_payload.get("attachment_file_name_mode") or self.attach_file_name_mode or "auto"),
            window_send_mode=getattr(self.state, "window_send_mode", "Parallel"),
            cleanup_callback=self._finish_smtp_lane,
            draft_recovery=None,
            **job.get("worker_kwargs", {}),
        )
        worker.moveToThread(thread)
        # Start the bootstrap worker directly on the QThread. This avoids the
        # queued-start race that can leave the modal loader indeterminate.
        thread.started.connect(worker.run, Qt.DirectConnection)
        worker.log.connect(self._append_campaign_send_log)
        worker.progress.connect(self._on_campaign_worker_progress)
        worker.email_sent.connect(self._on_campaign_email_sent)
        worker.finished.connect(self._on_campaign_worker_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_campaign_thread_finished)
        thread.finished.connect(thread.deleteLater)
        thread.setProperty("campaign_lane_id", lane_id)
        self._campaign_threads.append(thread)
        self._campaign_workers[lane_id] = worker
        self._campaign_running_workers.add(lane_id)
        thread.start()

    def _on_campaign_thread_finished(self) -> None:
        thread = self.sender()
        if isinstance(thread, QThread):
            lane_id = str(thread.property("campaign_lane_id") or "")
            if lane_id:
                self._campaign_workers.pop(lane_id, None)
            try:
                self._campaign_threads.remove(thread)
            except ValueError:
                pass
        if not self._campaign_threads:
            self._campaign_workers.clear()
        self._update_campaign_action_state()

    def _refresh_window_campaign_counts(self, *, refresh_ui: bool = True) -> None:
        for session in (*self._browser_sessions, *self._api_accounts, *self._smtp_accounts):
            lane_ids = [
                lane_id
                for lane_id, parent_id in self._campaign_lane_parents.items()
                if parent_id == session.session_id
            ]
            session.send_completed = sum(self._campaign_worker_progress.get(lane_id, 0) for lane_id in lane_ids)
            session.send_total = sum(self._campaign_worker_totals.get(lane_id, 0) for lane_id in lane_ids)
        if refresh_ui:
            self._refresh_sessions()

    def _schedule_campaign_runtime_ui_refresh(self) -> None:
        if not self._campaign_ui_refresh_timer.isActive():
            self._campaign_ui_refresh_timer.start()

    def _flush_campaign_runtime_ui(self) -> None:
        self._refresh_window_campaign_counts(refresh_ui=True)
        self._campaign_completed = sum(self._campaign_worker_progress.values())
        remaining = max(self._campaign_total - self._campaign_completed, 0)
        self.progress_bar.setValue(int((self._campaign_completed / max(self._campaign_total, 1)) * 100))
        if self._campaign_total:
            self.campaign_progress_text.setText(
                f"{self._campaign_completed} / {self._campaign_total} sent • {remaining} remaining"
            )
        self._refresh_activity()

    def _start_next_campaign_worker(self) -> None:
        if self._campaign_cancel_event.is_set() or self._campaign_paused:
            return
        if not self._campaign_worker_queue:
            return
        job = self._campaign_worker_queue.pop(0)
        if "queue_lane" in job:
            self._start_queue_lane_job(job)
            return
        self._queue_campaign_job(job)

    def _on_campaign_worker_progress(self, session_id: str, window_label: str, completed: int, total: int) -> None:
        self._campaign_worker_progress[session_id] = completed
        self._campaign_worker_totals[session_id] = total
        self._schedule_campaign_runtime_ui_refresh()

    def _finish_campaign_runtime(self, message: str | None = None, *, cancelled: bool = False) -> None:
        if self._campaign_ui_refresh_timer.isActive():
            self._campaign_ui_refresh_timer.stop()
        self._flush_campaign_runtime_ui()
        self._campaign_active = False
        self._campaign_paused = False
        self._campaign_cancel_event.clear()
        self._campaign_pause_event.clear()
        self._campaign_running_workers.clear()
        self._campaign_worker_queue.clear()
        self._campaign_worker_progress.clear()
        self._campaign_worker_totals.clear()
        self._campaign_lane_parents.clear()
        lane_queue = self._lane_queue
        self._lane_queue = None
        if lane_queue is not None:
            for row in (*self._smtp_accounts, *self._api_accounts, *self._browser_sessions):
                row.paused = False
                if row.lane_state != "done":
                    row.lane_state = "idle"
            left = lane_queue.remaining()
            if message and left and not cancelled:
                message = f"{message} • {left} left in the customer list"
            self._refresh_sessions()
        if cancelled:
            self.notify("Campaign cancelled")
            self._log_action("Campaign cancelled")
        elif message:
            self.notify(message)
        self._pending_campaign_payload = None
        queue_dir = self._campaign_queue_dir
        self._campaign_queue_dir = None
        if queue_dir is not None:
            threading.Thread(
                target=lambda path=queue_dir: shutil.rmtree(path, ignore_errors=True),
                name="ezymailer-queue-cleanup",
                daemon=True,
            ).start()
        self._cleanup_campaign_temp_files_async()
        self.window().hide_launch_loader()
        self._update_campaign_action_state()
        session_timer = getattr(self.window(), "_session_check_timer", None)
        if session_timer is not None and self.state.logged_in:
            session_timer.start()

    def _cleanup_campaign_temp_files_async(self) -> None:
        """Remove generated attachment and abandoned queue folders off the UI thread."""
        temp_root = Path(tempfile.gettempdir())

        def cleanup() -> None:
            try:
                for pattern in ("ezymailer-gmail-*", "ezymailer-campaign-*"):
                    for path in temp_root.glob(pattern):
                        if path.is_dir() and path != self._campaign_queue_dir:
                            shutil.rmtree(path, ignore_errors=True)
            except Exception:
                pass

        threading.Thread(target=cleanup, name="ezymailer-temp-cleanup", daemon=True).start()

    def _cleanup_campaign_temp_files_now(self) -> None:
        """Remove abandoned attachment folders before a new campaign starts."""
        try:
            for path in Path(tempfile.gettempdir()).glob("ezymailer-gmail-*"):
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass

    def _temp_storage_available(self) -> int:
        try:
            return int(shutil.disk_usage(tempfile.gettempdir()).free)
        except OSError:
            return 0

    def _on_campaign_worker_finished(
        self,
        session_id: str,
        window_label: str,
        cancelled: bool,
        completed: int,
        total: int,
        error_message: str,
    ) -> None:
        # Keep the Python worker wrapper alive until its QThread has fully
        # stopped. Dropping it here can deadlock with Qt's signal teardown.
        self._campaign_running_workers.discard(session_id)
        row = self._lane_row_of.get(session_id)
        if row is not None:
            row_busy = any(self._lane_row_of.get(lane_id) is row for lane_id in self._campaign_running_workers) or any(
                job.get("queue_lane", (None,))[0] is row for job in self._campaign_worker_queue
            )
            if not row_busy:
                row.paused = False
                stopped_early = (self._campaign_cancel_event.is_set() or cancelled) and not row.halt_reason
                row.lane_state = "idle" if stopped_early else "done"
        self._campaign_worker_progress[session_id] = completed
        self._campaign_worker_totals[session_id] = total
        self._refresh_window_campaign_counts(refresh_ui=False)
        self._campaign_completed = sum(self._campaign_worker_progress.values())
        self.progress_bar.setValue(int((self._campaign_completed / max(self._campaign_total, 1)) * 100))
        if error_message:
            self._log_action(f"{window_label} finished with an error: {error_message}")
        if self._campaign_cancel_event.is_set() or cancelled:
            if not self._campaign_running_workers:
                self._finish_campaign_runtime(cancelled=True)
            return
        # Jobs are only ever queued by a Sequential start; keep draining them even
        # if the send-mode setting was changed while the campaign was running.
        if self._campaign_worker_queue and not self._campaign_paused:
            self._start_next_campaign_worker()
        elif not self._campaign_running_workers and not self._campaign_worker_queue:
            self._append_campaign_send_log(f"[{QDateTime.currentDateTime().toString('hh:mm:ss')}] Campaign complete")
            self._finish_campaign_runtime(message=f"Sent {self._campaign_completed} email(s)")

    def _handle_campaign_primary_action(self) -> None:
        if self._campaign_active:
            self._handle_campaign_pause_resume()
            return
        self._start_blast()

    def _handle_campaign_pause_resume(self) -> None:
        if not self._campaign_active:
            return
        if self._campaign_paused:
            self._campaign_paused = False
            self._campaign_pause_event.set()
            self._update_campaign_action_state()
            self._log_action("Campaign resumed")
            if not self._campaign_running_workers and self._campaign_worker_queue:
                self._start_next_campaign_worker()
            return
        self._campaign_paused = True
        self._campaign_pause_event.clear()
        self._update_campaign_action_state()
        self._log_action("Campaign paused")

    def _handle_campaign_cancel(self) -> None:
        if not self._campaign_active:
            return
        self._campaign_cancel_event.set()
        self._campaign_pause_event.set()
        self._campaign_worker_queue.clear()
        self._update_campaign_action_state()
        self._log_action("Campaign cancel requested")

    def _request_campaign_workers_stop(self) -> None:
        """Cooperatively stop every campaign lane before its Qt owner closes."""
        self._campaign_cancel_event.set()
        # A paused worker waits on this event. Release it so it can observe
        # cancellation and leave its QThread normally.
        self._campaign_pause_event.set()
        self._campaign_worker_queue.clear()
        if self._campaign_active:
            self._campaign_paused = False
            self._log_action("Campaign stop requested")
        self._update_campaign_action_state()

    def _campaign_workers_are_running(self) -> bool:
        for thread in self._campaign_threads:
            try:
                if thread.isRunning():
                    return True
            except RuntimeError:
                # Qt may already have deleted a thread wrapper whose finished
                # signal is queued for list cleanup on the next event cycle.
                continue
        return False

    def _start_blast(self) -> None:
        if not self.state.logged_in:
            self.notify("Sign in first to start a campaign")
            return

        payload = self._current_campaign_payload()
        missing = self._campaign_missing_fields(payload)
        if missing:
            self._warn_missing_campaign_fields(missing)
            self._refresh_campaign_action_state()
            return

        self._start_queue_campaign(payload)

    def _smtp_credential_item(self, email: str) -> dict[str, object] | None:
        for item in self.state.smtp_credentials:
            if str(item["email"]).lower() == email.lower():
                return item
        return None

    def _taken_sender_names(self) -> set[str]:
        return {str(item.get("sender_name")) for item in self.state.smtp_credentials if item.get("sender_name")}

    def _row_sender_name(self, row, pickers: dict[str, "_UniquePicker"], taken: set[str]) -> str:
        """Sender name for one SMTP credential for this campaign (or test).

        "Auto" gives each SMTP credential one random name the first time it
        sends and keeps it for every later campaign; the other tag options
        pick a fresh name each time.
        """
        mode, custom, default = self.state.smtp_sender_name_mode, self.state.smtp_sender_name_custom, ""
        item = self._smtp_credential_item(row.account_email)

        def get_fixed() -> str:
            return str(item.get("sender_name") or "") if item is not None else ""

        def set_fixed(value: str) -> None:
            if item is not None:
                item["sender_name"] = value

        if mode == "Custom":
            return custom.strip()
        if mode == smtp_sender.ACCOUNT_SENDER_NAME:
            return default
        if mode == "Auto":
            fixed = get_fixed()
            if not fixed:
                for _ in range(25):
                    fixed = self._generate_campaign_tag_value("$fullname", "", pickers)
                    if fixed not in taken:
                        break
                taken.add(fixed)
                set_fixed(fixed)
                self._sender_names_dirty = True
            return fixed
        token = "$spanishname" if mode == "$spanishname" else "$fullname"
        return self._generate_campaign_tag_value(token, "", pickers)

    def _persist_sender_names_if_changed(self) -> None:
        if self._sender_names_dirty:
            self._sender_names_dirty = False
            self._persist_browser_state()

    def _start_queue_campaign(self, payload: dict[str, object]) -> None:
        """Start Campaign: every row of the current mode starts sending from one shared queue."""
        if self._campaign_active:
            self.notify("Campaign is already running")
            return
        rows = [row for row in self._lane_rows() if self._row_can_send(row)]
        if not rows:
            message = {
                "SMTP": "Upload SMTP credentials before starting the campaign",
                "API JSON": "No Gmail API accounts are ready",
            }.get(self.state.sending_mode, "Open browser windows first")
            self.notify(message)
            self._log_action(f"Campaign blocked: {message[0].lower()}{message[1:]}")
            return
        limit = self._mode_limit()
        recipients = [str(item).strip() for item in (payload.get("recipients") or []) if str(item).strip()]
        capacity = len(rows) * limit
        if len(recipients) > capacity:
            noun = {"SMTP": "credential(s)", "API JSON": "account(s)"}.get(self.state.sending_mode, "window(s)")
            reply = QMessageBox.question(
                self,
                "Not enough sending capacity",
                f"{len(rows)} {noun} × {limit} emails each (Per sender limit) can send {capacity} of "
                f"{len(recipients)} recipients.\n\nThe other {len(recipients) - capacity} stay in the "
                "customer list for a later campaign. Continue?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if reply != QMessageBox.Yes:
                return
        if not self._begin_queue_campaign(payload):
            return
        if self.state.sending_mode == "SMTP":
            self._log_action(
                f"SMTP campaign via {self.state.smtp_host}:{self.state.smtp_port} "
                f"({self.state.smtp_security}) using {len(rows)} credential(s)"
            )
        else:
            self._log_action(f"Campaign started on {len(rows)} {self.state.sending_mode} session(s)")
        if self.state.window_send_mode == "Sequential":
            for row in rows:
                row.lane_state = "queued"
                self._campaign_worker_queue.extend(
                    {"queue_lane": (row, lane, callback, limit)} for lane, callback, limit in self._row_lane_specs(row)
                )
            self._start_next_campaign_worker()
        else:
            for row in rows:
                self._launch_row(row)
        self._refresh_sessions()

    _start_smtp_campaign = _start_queue_campaign

    def _start_single_row(self, row) -> None:
        """Start on an idle row with no campaign running: send from this row alone."""
        if not self.state.logged_in:
            self.notify("Sign in first to start a campaign")
            return
        if not self._row_can_send(row):
            self.notify(f"{self._row_name(row)} is not ready to send yet")
            return
        payload = self._current_campaign_payload()
        missing = self._campaign_missing_fields(payload)
        if missing:
            self._warn_missing_campaign_fields(missing)
            return
        if not self._begin_queue_campaign(payload):
            return
        self._log_action(f"Campaign started from {self._row_name(row)}")
        self._launch_row(row)

    def _begin_queue_campaign(self, payload: dict[str, object]) -> bool:
        """Set up the shared recipient queue and campaign state; rows are launched separately."""
        if self._smtp_save_timer.isActive():
            self._smtp_save_timer.stop()
            self._persist_browser_state()
        self.state.automatic_no_delay = self.automatic_send_checkbox.isChecked()
        self._cleanup_campaign_temp_files_async()
        if self._temp_storage_available() < 256 * 1024 * 1024:
            self.notify("Please free some storage space before starting")
            self._log_action("Campaign blocked: not enough free storage space")
            return False
        recipients = [str(item).strip() for item in (payload.get("recipients") or []) if str(item).strip()]
        if not recipients:
            self.notify("Add customer emails before starting the campaign")
            self._log_action("Campaign blocked: no recipients available")
            return False
        subject_values = payload.get("subjects")
        subject_template: str | list[str]
        if isinstance(subject_values, list):
            subject_template = [str(item).strip() for item in subject_values if str(item).strip()]
        else:
            subject_template = str(payload.get("subject") or "").strip()
        if not subject_template:
            subject_template = str(payload.get("subject") or "").strip()
        body_mode = str(payload.get("body_mode") or "")
        body_template = self._campaign_body_text(
            str(payload.get("body_text") or ""), str(payload.get("body_html") or ""), body_mode
        )
        body_html_template = self._campaign_body_html(str(payload.get("body_html") or ""), body_mode)
        if not body_template:
            self.notify("Add body content before starting the campaign")
            self._log_action("Campaign blocked: no body content available")
            return False
        attachment_html = str(payload.get("attachment_html") or "").strip()
        attachment_formats = self._normalize_attachment_format_values(
            payload.get("attachment_formats") or payload.get("attachment_format") or self.attach_format_value or "PDF document"
        )
        file_name_value = str(payload.get("attachment_file_name_value") or self.attach_file_name_value or "")

        ordered_recipients = list(recipients)
        if self.state.email_send_order == "Random shuffle":
            random.shuffle(ordered_recipients)
        self._lane_queue = SmtpRecipientQueue(ordered_recipients)
        self._lane_task_factory = self._campaign_task_factory(
            subject_template, body_template, attachment_html, attachment_formats, file_name_value, body_html_template
        )
        self._smtp_campaign_config = {
            "host": self.state.smtp_host,
            "port": int(self.state.smtp_port),
            "security": self.state.smtp_security,
        }
        # Shared by every row of this campaign so rows get different names.
        self._lane_name_pickers = self._build_campaign_unique_pickers()
        self._lane_taken_names = self._taken_sender_names()
        self._lane_row_of.clear()
        for row in (*self._smtp_accounts, *self._api_accounts, *self._browser_sessions):
            if isinstance(row, SmtpAccountHandle):
                smtp_sender.close(row.connection)
                row.connection = None
            row.halt_reason = row.halt_status = ""
            row.errors.clear()
            row.lane_taken = row.send_completed = row.send_total = 0
            row.lane_state = "idle"
            row.paused = False

        total = len(ordered_recipients)
        self._pending_campaign_payload = payload
        self._campaign_send_log_entries.clear()
        self._campaign_pause_event.set()
        self._campaign_cancel_event.clear()
        self._campaign_active = True
        session_timer = getattr(self.window(), "_session_check_timer", None)
        if session_timer is not None:
            session_timer.stop()
        self._campaign_paused = False
        self._campaign_total = total
        self._campaign_completed = 0
        self._campaign_worker_queue = []
        self._campaign_running_workers.clear()
        self._campaign_worker_progress.clear()
        self._campaign_worker_totals.clear()
        self._campaign_lane_parents.clear()
        self.progress_bar.setValue(0)
        self.campaign_progress_text.setText(f"0 / {total} sent • {total} remaining")
        self._update_campaign_action_state()
        self.notify("Sending campaign")
        self.window().hide_launch_loader()
        return True

    def _lane_error_recorder(self, row, send_fn: Callable[..., None]) -> Callable[..., None]:
        """Wrap a send callback so every failed attempt is kept for the row's error details."""

        def send(session, recipient: str, *args, **kwargs) -> None:
            try:
                send_fn(session, recipient, *args, **kwargs)
            except Exception as exc:
                if not self._campaign_cancel_event.is_set():
                    row.errors.append((datetime.now().strftime("%H:%M:%S"), recipient, str(exc)))
                    del row.errors[:-200]
                raise

        return send

    def _row_lane_specs(self, row) -> list[tuple[object, Callable[..., None], int]]:
        """(lane session, send callback, row limit) for each lane of one row."""
        return [(row, self._send_via_smtp, self._row_limit(row))]

    def _assign_row_sender_name(self, row) -> None:
        row.sender_name = self._row_sender_name(row, self._lane_name_pickers, self._lane_taken_names)
        self._persist_sender_names_if_changed()

    def _launch_row(self, row) -> None:
        if self._lane_queue is None:
            return
        self._assign_row_sender_name(row)
        row.lane_state = "running"
        row.paused = False
        for lane, callback, limit in self._row_lane_specs(row):
            self._launch_lane(row, lane, callback, limit)

    def _start_queue_lane_job(self, job: dict[str, object]) -> None:
        row, lane, callback, limit = job["queue_lane"]
        if row.lane_state == "queued":
            self._assign_row_sender_name(row)
            row.lane_state = "running"
            row.paused = False
        self._launch_lane(row, lane, callback, limit)

    def _launch_lane(self, row, lane, callback: Callable[..., None], limit: int) -> None:
        queue = self._lane_queue
        if queue is None:
            return
        self._lane_row_of[lane.session_id] = row
        self._campaign_lane_parents[lane.session_id] = row.session_id
        self._queue_campaign_job(
            {
                "session": lane,
                "window_label": self._row_name(row),
                "recipient_queue_path": None,
                "task_factory": self._lane_task_factory,
                "task_total": min(limit, max(1, self._campaign_total)),
                "send_callback": callback,
                "worker_cls": QueueLaneWorker,
                "worker_kwargs": {"shared_queue": queue, "lane_limit": limit, "row": row},
            }
        )

    def _html_to_plain_text(self, value: str) -> str:
        cleaned = re.sub(r"(?is)<(script|style|head|title).*?>.*?</\1>", "", value or "")
        cleaned = re.sub(r"(?i)<br\s*/?>", "\n", cleaned)
        cleaned = re.sub(r"(?i)</p\s*>", "\n\n", cleaned)
        cleaned = re.sub(r"(?i)</(div|h[1-6]|tr|li|table)\s*>", "\n", cleaned)
        cleaned = re.sub(r"(?i)</t[dh]\s*>", " ", cleaned)
        cleaned = re.sub(r"<[^>]+>", "", cleaned)
        cleaned = html.unescape(cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()

    @staticmethod
    def _use_html_body(body_html: str, body_mode: str) -> bool:
        return bool(body_html.strip()) and body_mode == "HTML Message"

    def _campaign_body_text(self, body_text: str, body_html: str, body_mode: str = "") -> str:
        if self._use_html_body(body_html, body_mode):
            return self._html_to_plain_text(body_html)
        if body_text.strip():
            return body_text.strip()
        if body_html.strip():
            return self._html_to_plain_text(body_html)
        return ""

    @staticmethod
    def _html_to_node_tree(fragment: str) -> list:
        """HTML fragment -> nested {t, a, c} dicts / text strings.

        Gmail enforces Trusted Types, so its compose box rejects HTML strings
        (innerHTML / execCommand insertHTML). The page rebuilds this tree with
        createElement/setAttribute instead, which Trusted Types doesn't gate.
        """
        import lxml.html

        skip = {"script", "style", "head", "title", "meta", "link", "noscript", "iframe", "object", "embed"}
        root = lxml.html.fragment_fromstring(fragment, create_parent="div")

        def children(element) -> list:
            out: list = []
            if element.text:
                out.append(element.text)
            for child in element:
                if isinstance(child.tag, str) and child.tag.lower() not in skip:
                    attrs = {
                        key: value
                        for key, value in child.attrib.items()
                        if not key.lower().startswith("on")
                        and not (key.lower() in ("href", "src") and value.strip().lower().startswith("javascript:"))
                    }
                    out.append({"t": child.tag, "a": attrs, "c": children(child)})
                if child.tail:
                    out.append(child.tail)
            return out

        return children(root)

    def _campaign_body_html(self, body_html: str, body_mode: str = "") -> str:
        """Body HTML prepared for Gmail: CSS inlined, wrapped to a body fragment.

        Gmail's compose box and message viewer drop <style> blocks and class
        rules, so every rule is inlined into style="" attributes first. Only
        the <body> content is kept (the <head>/<title> must not leak into the
        message), with the body's own styles carried on a wrapper div.
        """
        if not self._use_html_body(body_html, body_mode):
            return ""
        import css_inline
        import lxml.html

        inlined = css_inline.inline(body_html, keep_style_tags=False, load_remote_stylesheets=False)
        body = lxml.html.document_fromstring(inlined).body
        inner = (body.text or "") + "".join(lxml.html.tostring(child, encoding="unicode") for child in body)
        body_style = body.get("style", "").strip()
        if body_style:
            return f'<div style="{html.escape(body_style, quote=True)}">{inner}</div>'
        return inner

    def _render_html_to_jpg(self, html_content: str, output_path: Path) -> None:
        ensure_external_dependencies()
        from PIL import Image

        html_content = html_content.strip() or "<html><body></body></html>"
        with _thread_playwright() as playwright:
            binary = self._browser_binary()
            if binary is None:
                raise RuntimeError("No bundled Chromium runtime was found for this app.")
            browser = playwright.chromium.launch(
                headless=True,
                executable_path=str(binary),
                args=["--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage"],
            )
            try:
                context = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
                context.route(
                    "**/*",
                    lambda route: route.abort()
                    if (
                        route.request.resource_type in {"image", "media", "font", "stylesheet", "xhr", "fetch", "script"}
                        and not route.request.url.startswith("data:")
                    )
                    else route.continue_(),
                )
                page = context.new_page()
                page.set_content(html_content, wait_until="domcontentloaded", timeout=15000)
                page.emulate_media(media="screen")
                page.wait_for_timeout(500)
                width = int(page.evaluate(
                    """
                    () => Math.max(
                        document.body.scrollWidth,
                        document.documentElement.scrollWidth,
                        window.innerWidth
                    )
                    """
                ) or 1440)
                height = int(page.evaluate(
                    """
                    () => Math.max(
                        document.body.scrollHeight,
                        document.documentElement.scrollHeight,
                        window.innerHeight
                    )
                    """
                ) or 900)
                width = max(800, min(width + 40, 2400))
                height = max(600, min(height + 40, 5000))
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(250)
                png_path = output_path.with_suffix(".png")
                page.screenshot(path=str(png_path), full_page=True)
            finally:
                browser.close()

        image = Image.open(png_path)
        try:
            if image.mode in {"RGBA", "LA"}:
                background = Image.new("RGB", image.size, (255, 255, 255))
                background.paste(image, mask=image.split()[-1])
                flattened = background
            else:
                flattened = image.convert("RGB")
            _trim_side_gaps(flattened).save(output_path, format="JPEG", quality=92, optimize=True)
        finally:
            image.close()
            try:
                png_path.unlink(missing_ok=True)
            except Exception:
                pass
        return

    def _attachment_image_size(self, jpg_path: Path) -> tuple[int, int]:
        ensure_external_dependencies()
        from PIL import Image

        image = Image.open(jpg_path)
        try:
            width, height = image.size
            if width <= 0 or height <= 0:
                raise RuntimeError("Unable to read attachment image size.")
            return width, height
        finally:
            image.close()

    def _export_jpg_to_format(self, jpg_path: Path, format_value: str, output_path: Path) -> Path:
        ensure_external_dependencies()
        from docx import Document
        from docx.shared import Inches
        from openpyxl import Workbook
        from openpyxl.drawing.image import Image as OpenPyxlImage
        from reportlab.lib.units import inch as reportlab_inch
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas
        from pptx import Presentation
        from pptx.util import Inches as PptxInches

        format_value = (format_value or "").strip()
        if format_value == "PDF document":
            from PIL import Image

            page_width_in, page_height_in = _ATTACHMENT_PAGE_IN
            page_width = page_width_in * reportlab_inch
            page_height = page_height_in * reportlab_inch
            pdf = canvas.Canvas(str(output_path), pagesize=(page_width, page_height))
            source = Image.open(jpg_path)
            try:
                for part in _attachment_page_slices(source.convert("RGB"), page_height_in / page_width_in):
                    # Below-content area takes the strip's own bottom-left colour
                    # so short content blends into the page instead of a white block.
                    red, green, blue = part.getpixel((0, part.height - 1))
                    pdf.setFillColorRGB(red / 255, green / 255, blue / 255)
                    pdf.rect(0, 0, page_width, page_height, stroke=0, fill=1)
                    draw_height = page_width * part.height / part.width
                    pdf.drawImage(
                        ImageReader(_jpeg_stream(part)),
                        0,
                        page_height - draw_height,
                        width=page_width,
                        height=draw_height,
                    )
                    pdf.showPage()
            finally:
                source.close()
            pdf.save()
            return output_path

        if format_value == "Word document (DOCX)":
            from PIL import Image

            page_width_in, page_height_in = _ATTACHMENT_PAGE_IN
            doc = Document()
            section = doc.sections[0]
            section.page_width = Inches(page_width_in)
            section.page_height = Inches(page_height_in)
            margin_in = 0.15
            section.top_margin = Inches(margin_in)
            section.bottom_margin = Inches(margin_in)
            section.left_margin = Inches(margin_in)
            section.right_margin = Inches(margin_in)
            content_width_in = page_width_in - 2 * margin_in
            # A little under the full content height so the picture's paragraph
            # never spills onto a blank extra page.
            content_height_in = page_height_in - 2 * margin_in - 0.2
            source = Image.open(jpg_path)
            try:
                parts = _attachment_page_slices(source.convert("RGB"), content_height_in / content_width_in)
            finally:
                source.close()
            for index, part in enumerate(parts):
                doc.add_picture(_jpeg_stream(part), width=Inches(content_width_in))
                paragraph = doc.paragraphs[-1]
                paragraph.paragraph_format.space_after = 0
                paragraph.paragraph_format.space_before = 0
                paragraph.paragraph_format.page_break_before = index > 0
            doc.save(str(output_path))
            return output_path

        if format_value == "Excel spreadsheet (XLSX)" or format_value == "Excel template (XLTX)":
            image_width, image_height = self._attachment_image_size(jpg_path)
            workbook = Workbook()
            workbook.template = format_value == "Excel template (XLTX)"
            sheet = workbook.active
            sheet.title = "Attachment"
            sheet.freeze_panes = "A1"
            sheet.sheet_view.zoomScale = 90
            sheet.page_setup.orientation = "portrait"
            sheet.page_setup.fitToWidth = 1
            sheet.page_setup.fitToHeight = 0
            sheet.page_margins.left = 0.1
            sheet.page_margins.right = 0.1
            sheet.page_margins.top = 0.1
            sheet.page_margins.bottom = 0.1
            sheet.column_dimensions["A"].width = max(12, min(60, image_width / 7.0))
            sheet.row_dimensions[1].height = max(18, min(360, image_height * 0.75))
            image_copy = OpenPyxlImage(str(jpg_path))
            max_width = 1100
            max_height = 1600
            scale = min(1.0, float(max_width) / float(image_width), float(max_height) / float(image_height))
            image_copy.width = max(1, int(image_width * scale))
            image_copy.height = max(1, int(image_height * scale))
            sheet.add_image(image_copy, "A1")
            workbook.save(str(output_path))
            return output_path

        if format_value in {"PowerPoint presentation (PPTX)", "PowerPoint slideshow (PPSX)"}:
            from PIL import Image
            from pptx.dml.color import RGBColor

            slide_width_in, slide_height_in = _ATTACHMENT_PAGE_IN
            presentation = Presentation()
            slide_width = PptxInches(slide_width_in)
            presentation.slide_width = slide_width
            presentation.slide_height = PptxInches(slide_height_in)
            source = Image.open(jpg_path)
            try:
                parts = _attachment_page_slices(source.convert("RGB"), slide_height_in / slide_width_in)
            finally:
                source.close()
            for part in parts:
                slide = presentation.slides.add_slide(presentation.slide_layouts[6])
                red, green, blue = part.getpixel((0, part.height - 1))
                slide.background.fill.solid()
                slide.background.fill.fore_color.rgb = RGBColor(red, green, blue)
                slide.shapes.add_picture(_jpeg_stream(part), 0, 0, width=slide_width)
            presentation.save(str(output_path))
            return output_path

        if format_value == "Random format":
            return self._export_jpg_to_format(jpg_path, "PDF document", output_path.with_suffix(".pdf"))

        raise RuntimeError(f"Unsupported attachment format: {format_value or 'unknown'}")

    def _compose_attachment_paths(
        self,
        recipient: str,
        subject: str,
        attachment_html: str,
        format_value: str | list[str],
        file_name_mode: str,
        file_name_value: str,
        convert_enabled: bool,
        already_resolved: bool = False,
        temp_dir: Path | None = None,
    ) -> list[Path]:
        ensure_external_dependencies()
        temp_dir = temp_dir or Path(tempfile.mkdtemp(prefix="ezymailer-gmail-"))
        resolved_attachment_html = attachment_html if already_resolved else self._apply_tags_to_text(attachment_html, recipient, subject)
        base_name = self._attachment_output_name_base(
            recipient,
            subject,
            str(format_value),
            file_name_mode,
            file_name_value,
            resolve_tags=not already_resolved,
        )
        jpg_path = temp_dir / f"{base_name}.jpg"
        self._render_html_to_jpg(resolved_attachment_html, jpg_path)

        if not convert_enabled:
            html_path = temp_dir / f"{base_name}.html"
            html_path.write_text(resolved_attachment_html or "<html><body></body></html>", encoding="utf-8")
            try:
                jpg_path.unlink(missing_ok=True)
            except Exception:
                pass
            return [html_path]

        raw_formats = [str(item).strip() for item in format_value] if isinstance(format_value, list) else [str(format_value or "").strip()]
        if any(item == "Random format" for item in raw_formats):
            format_values = [secrets.choice([
                "PDF document",
                "Excel spreadsheet (XLSX)",
                "Excel template (XLTX)",
                "PowerPoint presentation (PPTX)",
                "PowerPoint slideshow (PPSX)",
                "Word document (DOCX)",
            ])]
        else:
            format_values = self._normalize_attachment_format_values(format_value)

        final_paths: list[Path] = []
        for selected_format in format_values:
            extension = self._attachment_format_extension(selected_format)
            final_path = temp_dir / f"{base_name}{extension}"
            self._export_jpg_to_format(jpg_path, selected_format, final_path)
            final_paths.append(final_path)
        return final_paths

    def _sanitize_filename(self, value: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "").strip("-_.")
        return cleaned[:48]

    def _send_via_smtp(self, session: SmtpAccountHandle, recipient: str, *args, **kwargs) -> None:
        """Worker-thread send for one recipient; records every failure for the row's error details."""
        try:
            self._send_via_smtp_attempt(session, recipient, *args, **kwargs)
        except Exception as exc:
            if not self._campaign_cancel_event.is_set():
                session.errors.append((datetime.now().strftime("%H:%M:%S"), recipient, str(exc)))
                del session.errors[:-200]
            raise

    def _send_via_smtp_attempt(
        self,
        session: SmtpAccountHandle,
        recipient: str,
        subject: str,
        body_text: str,
        attachment_html: str,
        attachment_format: str | list[str],
        file_name_mode: str,
        file_name_value: str,
        convert_enabled: bool,
        already_resolved: bool = False,
        log_steps: bool = True,
        *,
        body_html: str = "",
    ) -> None:
        """Runs on the lane's worker thread; must not touch widgets."""
        if session.halt_reason:
            raise CampaignBrowserClosedError(session.halt_reason)

        attachment_paths: list[Path] = []
        attachment_temp_dir: Path | None = None
        if attachment_html.strip():
            attachment_temp_dir = Path(tempfile.mkdtemp(prefix="ezymailer-smtp-"))
            attachment_paths = self._compose_attachment_paths(
                recipient,
                subject,
                attachment_html,
                attachment_format,
                file_name_mode,
                file_name_value,
                convert_enabled,
                already_resolved=already_resolved,
                temp_dir=attachment_temp_dir,
            )
        config = self._smtp_campaign_config
        try:
            # Second pass only when the reused connection had silently dropped.
            for attempt in (1, 2):
                client = session.connection
                if client is None:
                    try:
                        client = smtp_sender.connect(
                            str(config["host"]),
                            int(config["port"]),
                            str(config["security"]),
                            session.account_email,
                            session.password,
                        )
                    except smtp_sender.SmtpAuthError as exc:
                        self._halt_smtp_lane(session, "Failed", str(exc))
                    session.connection = client
                try:
                    smtp_sender.send_message(
                        client,
                        session.account_email,
                        recipient,
                        subject,
                        body_text,
                        sender_name=session.sender_name,
                        html_body=body_html or None,
                        attachment_paths=attachment_paths,
                    )
                    return
                except Exception as exc:
                    smtp_sender.close(client)
                    session.connection = None
                    if self._is_smtp_sending_limit(exc):
                        self._halt_smtp_lane(session, "Limit", f"{session.account_email} hit its sending limit: {exc}")
                    if attempt == 1 and smtp_sender.is_connection_error(exc):
                        continue
                    raise
        finally:
            if attachment_temp_dir is not None:
                shutil.rmtree(attachment_temp_dir, ignore_errors=True)

    @staticmethod
    def _is_smtp_sending_limit(exc: Exception) -> bool:
        text = str(exc).lower()
        return "5.4.5" in text or "sending limit" in text or "quota exceeded" in text

    @staticmethod
    def _halt_smtp_lane(session: SmtpAccountHandle, status: str, reason: str) -> None:
        """Stop only this credential's lane; the worker treats this error as lane-fatal."""
        session.halt_reason = reason
        session.halt_status = status
        raise CampaignBrowserClosedError(reason)

    def _finish_smtp_lane(self, session: SmtpAccountHandle) -> None:
        smtp_sender.close(session.connection)
        session.connection = None

    def _current_body_widget(self) -> BodyDraftEditor | None:
        widget = self.body_tabs.currentWidget()
        if isinstance(widget, BodyDraftEditor):
            return widget
        return None

    def _sync_active_body_widget_refs(self) -> None:
        widget = self._current_body_widget()
        if widget is None:
            return
        self.body_editor = widget.plain_editor
        self.html_message_editor = widget.html_editor
        self.message_stack = widget.stack
        self.state.body_mode = widget.mode_text()
        self.normal_message_button = widget.plain_button
        self.html_message_button = widget.html_button
        self.body_mode_group = widget._plain_group

    def _update_body_tab_controls(self) -> None:
        limit_reached = self.body_tabs.count() >= MAX_BODY_TABS
        self.body_add_button.setEnabled(not limit_reached)
        self.body_add_button.setToolTip("Maximum of 50 bodies reached" if limit_reached else "Add a new body")

    def _update_attachment_tab_controls(self) -> None:
        limit_reached = self.attach_tabs.count() >= MAX_ATTACHMENT_TABS
        self.attach_add_button.setEnabled(not limit_reached)
        self.attach_add_button.setToolTip("Maximum of 50 content tabs reached" if limit_reached else "Add a new attachment content tab")

    def _set_subject_item_data(
        self,
        item: QListWidgetItem,
        record_id: int | None,
        title: str,
        subject: str,
        *,
        local_only: bool = False,
        local_draft_id: int | None = None,
    ) -> None:
        item.setData(Qt.UserRole, record_id)
        item.setData(Qt.UserRole + 1, title)
        item.setData(Qt.UserRole + 2, subject)
        item.setData(ROLE_LOCAL_ONLY, local_only)
        item.setData(ROLE_LOCAL_DRAFT_ID, local_draft_id)
        item.setText(title or subject or "Untitled Subject")

    def _selected_subject_item(self) -> QListWidgetItem | None:
        return self.subject_drafts_list.currentItem()

    def _clear_subject_selection(self) -> None:
        self.subject_drafts_list.blockSignals(True)
        try:
            self.subject_drafts_list.clearSelection()
        finally:
            self.subject_drafts_list.blockSignals(False)

    def _update_subject_toggle_visibility(self) -> None:
        self.subject_toggle_button.setVisible(self.subject_drafts_list.count() > 0)

    def _subject_item_subject(self, item: QListWidgetItem | None) -> str:
        if item is None:
            return ""
        return str(item.data(Qt.UserRole + 2) or "")

    def _subject_item_title(self, item: QListWidgetItem | None) -> str:
        if item is None:
            return ""
        return str(item.data(Qt.UserRole + 1) or item.text() or "")

    def _open_subject_manager(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            self.notify("Sign in first to manage subjects")
            return

        if self._subject_manager_dialog is not None:
            if self._subject_manager_dialog.isVisible():
                try:
                    self._subject_manager_dialog.raise_()
                    self._subject_manager_dialog.activateWindow()
                except Exception:
                    pass
                return
            try:
                self._subject_manager_dialog.deleteLater()
            except Exception:
                pass
            self._subject_manager_dialog = None

        try:
            dialog = SubjectDraftsDialog(self, self.state.auth_token, scale=self._scale, on_changed=self._load_subjects)
            self._subject_manager_dialog = dialog
            dialog.setAttribute(Qt.WA_DeleteOnClose, True)
            dialog.finished.connect(lambda _result, d=dialog: self._on_subject_manager_finished(d))
            dialog.setWindowModality(Qt.ApplicationModal)
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            QTimer.singleShot(0, dialog.raise_)
            QTimer.singleShot(0, dialog.activateWindow)
        except Exception as exc:
            self._subject_manager_dialog = None
            self._log_action(f"Failed to open subject manager: {exc}")
            self.notify("Unable to open subject manager")

    def _on_subject_manager_finished(self, dialog: SubjectDraftsDialog) -> None:
        if self._subject_manager_dialog is dialog:
            self._subject_manager_dialog = None
        subject = dialog.selected_subject()
        if subject:
            self.subject_input.blockSignals(True)
            try:
                self.subject_input.setText(subject)
            except Exception:
                pass
            finally:
                self.subject_input.blockSignals(False)
            self.state.subject_text = subject
            self._schedule_subject_body_save()
        self._load_subjects()

    def _on_subject_selection_changed(self, current: QListWidgetItem | None, previous: QListWidgetItem | None) -> None:
        if self._workspace_loading:
            return
        if current is None:
            return
        subject = self._subject_item_subject(current)
        if subject:
            self.subject_input.blockSignals(True)
            try:
                self.subject_input.setText(subject)
            finally:
                self.subject_input.blockSignals(False)
            self.state.subject_text = subject

    def _new_subject_draft(self) -> None:
        current_text = self.subject_input.text().strip()
        if self.subject_drafts_list.count() >= MAX_SUBJECTS:
            self.notify("Maximum 100 subjects allowed")
            self._update_subject_count_label()
            return
        if current_text:
            self._save_subject_draft(force_new=True)
        self._clear_subject_selection()
        self.subject_input.blockSignals(True)
        try:
            self.subject_input.clear()
        finally:
            self.subject_input.blockSignals(False)
        self.state.subject_text = ""
        self._update_subject_toggle_visibility()
        self._persist_subject_body_state()

    def _subject_draft_rows(self) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        for index in range(self.subject_drafts_list.count()):
            item = self.subject_drafts_list.item(index)
            rows.append(
                {
                    "title": self._subject_item_title(item),
                    "subject": self._subject_item_subject(item),
                }
            )
        return rows

    def _save_subject_draft(self, *, force_new: bool = False) -> None:
        if self._workspace_loading or not self.state.logged_in or not self.state.username:
            return

        subject = self.subject_input.text().strip()
        if not subject:
            self.notify("Enter a subject first")
            return
        if len(subject) > 300:
            self.notify("Subject must be 300 characters or less")
            return
        current_item = self._selected_subject_item()
        if current_item is None and self.subject_drafts_list.count() >= MAX_SUBJECTS:
            self.notify("Maximum 100 subjects allowed")
            self._update_subject_count_label()
            return

        self._show_subject_body_loader("Saving subject.")
        try:
            title = subject[:64]
            if current_item is not None and not force_new:
                self._set_subject_item_data(
                    current_item,
                    None,
                    title,
                    subject,
                    local_only=True,
                    local_draft_id=None,
                )
            else:
                new_item = QListWidgetItem()
                self._set_subject_item_data(
                    new_item,
                    None,
                    title,
                    subject,
                    local_only=True,
                    local_draft_id=None,
                )
                self.subject_drafts_list.addItem(new_item)
                self.subject_drafts_list.setCurrentItem(new_item)
            self.state.subject_text = subject
            self._update_subject_count_label()
            self._update_subject_toggle_visibility()
            self._persist_subject_body_state()
            self._log_action(f"Saved subject: {title}")
            self.notify("Subject saved")
        except Exception as exc:
            self._log_action(f"Failed to save subject: {exc}")
            self.notify("Unable to save subject")
        finally:
            self._hide_subject_body_loader()

    def _delete_subject_draft(self) -> None:
        item = self._selected_subject_item()
        if item is None:
            return
        title = self._subject_item_title(item)
        row = self.subject_drafts_list.row(item)
        self.subject_drafts_list.takeItem(row)
        self.subject_input.clear()
        self.state.subject_text = ""
        self._update_subject_count_label()
        self._update_subject_toggle_visibility()
        self._persist_subject_body_state()
        self._log_action(f"Removed subject: {title or 'Untitled'}")
        self.notify("Subject removed")

    def _create_body_draft_tab(self, record: dict[str, object] | None = None) -> BodyDraftEditor:
        widget = BodyDraftEditor(scale=self._scale)
        if record:
            mode = str(record.get("mode") or "Normal Message")
            title = str(record.get("title") or self._body_record_title(record, self.body_tabs.count()))
            body_text = str(record.get("plain_text") or record.get("body_text") or "")
            body_html = str(record.get("html_text") or record.get("body_html") or "")
            widget.set_content(title, mode, body_text, body_html or body_text, local_only=True)
        else:
            title = self._next_body_title()
            widget.set_content(title, "Normal Message", _DEFAULT_BODY_TEXT, "<div></div>")

        widget.titleChanged.connect(lambda title_text, w=widget: self._rename_body_tab(w, title_text))
        widget.contentChanged.connect(self._schedule_subject_body_save)
        widget.modeChanged.connect(lambda mode, w=widget: self._on_body_mode_changed(w, mode))
        widget.previewRequested.connect(lambda w=widget: self._preview_body_editor_html(w))
        return widget

    def _body_tab_label(self, widget: BodyDraftEditor, index: int) -> str:
        title = widget.title_text()
        if title:
            base = title
        else:
            base = f"Body {index + 1}"
        mode_label = "HTML" if widget.mode_text() == "HTML Message" else "Text"
        return f"{base} [{mode_label}]"

    def _body_record_title(self, record: dict[str, object], index: int) -> str:
        details = self._decode_setting_value(record.get("details_json"))
        title = str(record.get("title") or "").strip()
        source_file = ""
        if isinstance(details, dict):
            source_file = str(details.get("source_file") or "").strip()
        title_normalized = title.lower()
        if source_file or not title or self._looks_like_auto_body_title(title_normalized):
            return f"Body {index + 1}"
        return title

    def _looks_like_auto_body_title(self, title_normalized: str) -> bool:
        if not title_normalized:
            return True
        if title_normalized.startswith("body "):
            return False
        if "inv" in title_normalized:
            return True
        if "copy" in title_normalized and any(ch.isdigit() for ch in title_normalized):
            return True
        if title_normalized.startswith("text body") or title_normalized.startswith("html body"):
            return True
        return False

    def _refresh_body_tab_labels(self) -> None:
        for index in range(self.body_tabs.count()):
            widget = self.body_tabs.widget(index)
            if isinstance(widget, BodyDraftEditor):
                self.body_tabs.setTabText(index, self._body_tab_label(widget, index))

    def _rename_body_tab(self, widget: BodyDraftEditor, title: str) -> None:
        index = self.body_tabs.indexOf(widget)
        if index < 0:
            return
        self.body_tabs.setTabText(index, self._body_tab_label(widget, index))

    def _on_body_mode_changed(self, widget: BodyDraftEditor, mode: str) -> None:
        if widget is self._current_body_widget():
            self.state.body_mode = mode
            self.normal_message_button = widget.plain_button
            self.html_message_button = widget.html_button
        self._refresh_body_tab_labels()
        self._schedule_subject_body_save()

    def _add_body_draft_tab(self, record: dict[str, object] | None = None, select: bool = True) -> BodyDraftEditor | None:
        if self.body_tabs.count() >= MAX_BODY_TABS:
            self._update_body_tab_controls()
            self.notify("Maximum of 50 bodies reached")
            return None
        widget = self._create_body_draft_tab(record)
        tab_number = self.body_tabs.count() + 1
        tab_label = f"Body {tab_number} [{'HTML' if widget.mode_text() == 'HTML Message' else 'Text'}]"
        index = self.body_tabs.addTab(widget, tab_label)
        self.body_tabs.setTabIcon(index, self._standard_icon(QStyle.SP_FileIcon))
        self._refresh_body_tab_labels()
        self._update_body_tab_controls()
        if select:
            self.body_tabs.setCurrentIndex(index)
        return widget

    def _new_body_draft_tab(self) -> None:
        self._add_body_draft_tab(select=True)

    def _remove_body_draft_tab(self, index: int) -> None:
        widget = self.body_tabs.widget(index)
        if not isinstance(widget, BodyDraftEditor):
            return
        self.body_tabs.removeTab(index)
        if self.body_tabs.count() == 0:
            self._add_body_draft_tab(select=True)
        else:
            self._refresh_body_tab_labels()
        self._update_body_tab_controls()
        self._sync_active_body_widget_refs()
        self._persist_subject_body_state()
        self._log_action("Removed body tab")

    def _on_body_tab_changed(self, _index: int) -> None:
        self._sync_active_body_widget_refs()
        self._schedule_subject_body_save()

    def _current_attachment_widget(self) -> AttachmentDraftEditor | None:
        widget = self.attach_tabs.currentWidget()
        return widget if isinstance(widget, AttachmentDraftEditor) else None

    def _sync_active_attachment_widget_refs(self) -> None:
        if self.attach_tabs.count() == 0:
            self._add_attachment_draft_tab(select=True)
        widget = self._current_attachment_widget()
        self._active_attachment_widget = widget
        if widget is not None:
            self.html_editor = widget.html_editor
            self.state.html_template_text = widget.content_html()
        self._update_attachment_tab_controls()

    def _attachment_tab_label(self, widget: AttachmentDraftEditor, index: int) -> str:
        title = widget.title_text() or f"Content {index + 1}"
        mode_label = "Text" if widget.mode_text() == "Text Editor" else "HTML"
        return f"{title} [{mode_label}]"

    def _refresh_attachment_tab_labels(self) -> None:
        for index in range(self.attach_tabs.count()):
            widget = self.attach_tabs.widget(index)
            if isinstance(widget, AttachmentDraftEditor):
                self.attach_tabs.setTabText(index, self._attachment_tab_label(widget, index))

    def _rename_attachment_tab(self, widget: AttachmentDraftEditor, title: str) -> None:
        index = self.attach_tabs.indexOf(widget)
        if index < 0:
            return
        self.attach_tabs.setTabText(index, self._attachment_tab_label(widget, index))

    def _next_attachment_title(self) -> str:
        return f"Content {self.attach_tabs.count() + 1}"

    def _looks_like_auto_attachment_title(self, title_normalized: str) -> bool:
        if not title_normalized:
            return True
        if title_normalized.startswith("content "):
            return True
        if title_normalized.startswith("html content"):
            return True
        if "copy" in title_normalized and any(ch.isdigit() for ch in title_normalized):
            return True
        return False

    def _attachment_record_title(self, record: dict[str, object], index: int) -> str:
        details = self._decode_setting_value(record.get("details_json"))
        title = str(record.get("title") or "").strip()
        source_file = ""
        if isinstance(details, dict):
            source_file = str(details.get("source_file") or "").strip()
        title_normalized = title.lower()
        if source_file or not title or self._looks_like_auto_attachment_title(title_normalized):
            return f"Content {index + 1}"
        return title

    def _create_attachment_draft_tab(self, record: dict[str, object] | None = None) -> AttachmentDraftEditor:
        widget = AttachmentDraftEditor(scale=self._scale)
        if record:
            title = self._attachment_record_title(record, self.attach_tabs.count())
            html_text = str(record.get("html_text") or record.get("body_html") or record.get("body_text") or "")
            mode = str(record.get("mode") or "HTML Code")
            rich_html = str(record.get("rich_html") or "")
            widget.set_content(title, html_text, mode=mode, rich_html=rich_html, local_only=True)
        else:
            title = self._next_attachment_title()
            widget.set_content(title, "")

        widget.titleChanged.connect(lambda title_text, w=widget: self._rename_attachment_tab(w, title_text))
        widget.titleChanged.connect(lambda _title, self=self: self._persist_attachment_state())
        widget.modeChanged.connect(lambda _mode, w=widget: self._rename_attachment_tab(w, w.title_text()))
        widget.modeChanged.connect(lambda _mode, self=self: self._persist_attachment_state())
        widget.contentChanged.connect(self._persist_attachment_state)
        widget.previewRequested.connect(lambda w=widget: self._preview_attachment_editor_html(w))
        return widget

    def _add_attachment_draft_tab(self, record: dict[str, object] | None = None, select: bool = True) -> AttachmentDraftEditor | None:
        if self.attach_tabs.count() >= MAX_ATTACHMENT_TABS:
            self._update_attachment_tab_controls()
            self.notify("Maximum of 50 content tabs reached")
            return None
        widget = self._create_attachment_draft_tab(record)
        tab_number = self.attach_tabs.count() + 1
        index = self.attach_tabs.addTab(widget, f"Content {tab_number} [HTML]")
        self.attach_tabs.setTabIcon(index, self._standard_icon(QStyle.SP_FileDialogContentsView))
        self._refresh_attachment_tab_labels()
        self._update_attachment_tab_controls()
        if select:
            self.attach_tabs.setCurrentIndex(index)
        return widget

    def _new_attachment_draft_tab(self) -> None:
        self._add_attachment_draft_tab(select=True)

    def _remove_attachment_draft_tab(self, index: int) -> None:
        widget = self.attach_tabs.widget(index)
        if not isinstance(widget, AttachmentDraftEditor):
            return
        self.attach_tabs.removeTab(index)
        if self.attach_tabs.count() == 0:
            self._add_attachment_draft_tab(select=True)
        else:
            self._refresh_attachment_tab_labels()
        self._update_attachment_tab_controls()
        self._sync_active_attachment_widget_refs()
        self._persist_attachment_state()
        self._log_action("Removed attachment tab")

    def _on_attachment_tab_changed(self, _index: int) -> None:
        self._sync_active_attachment_widget_refs()
        self._persist_attachment_state()

    def _reset_attachment_tabs(self) -> None:
        self._show_subject_body_loader("Resetting attachment tabs.")
        try:
            _delete_attachment_state()
            _delete_local_drafts("attachment")
            self.attach_format_value = "PDF document"
            self.attach_file_name_mode = "auto"
            self.attach_file_name_value = ""
            self.attach_tabs.blockSignals(True)
            try:
                for index in reversed(range(self.attach_tabs.count())):
                    self.attach_tabs.removeTab(index)
            finally:
                self.attach_tabs.blockSignals(False)
            self._add_attachment_draft_tab(select=True)
            self._refresh_attachment_tab_labels()
            self._update_attachment_tab_controls()
            self._sync_active_attachment_widget_refs()
            self._log_action("Reset attachment tabs")
            self.notify("Content tabs reset")
        except Exception as exc:
            self._log_action(f"Failed to reset attachment tabs: {exc}")
            self.notify("Unable to reset content tabs")
        finally:
            self._hide_subject_body_loader()

    def _import_html_attachment_file(self, path: Path) -> AttachmentDraftEditor | None:
        """Put one uploaded HTML file into the first empty content tab (Content 1
        on a fresh workspace); only open a new tab when every tab has content."""
        html_text = self._read_text_template_file(path)
        if not html_text.strip():
            return None
        for index in range(self.attach_tabs.count()):
            widget = self.attach_tabs.widget(index)
            if isinstance(widget, AttachmentDraftEditor) and not widget.has_content():
                widget.set_content(widget.title_text() or f"Content {index + 1}", html_text, mode="HTML Code")
                self._rename_attachment_tab(widget, widget.title_text())
                self._refresh_attachment_tab_labels()
                self._persist_attachment_state()
                return widget
        title = self._next_attachment_title()
        return self._create_and_store_attachment_tab(title=title, html_text=html_text, source_name=path.name)

    def _create_and_store_attachment_tab(self, *, title: str, html_text: str, source_name: str = "") -> AttachmentDraftEditor | None:
        if self.attach_tabs.count() >= MAX_ATTACHMENT_TABS:
            return None
        record = {
            "title": title[:64] or "Content",
            "html_text": html_text,
        }
        widget = self._add_attachment_draft_tab(record, select=False)
        if widget is None:
            return None
        self._refresh_attachment_tab_labels()
        self._update_attachment_tab_controls()
        self._persist_attachment_state()
        return widget

    def _upload_attachment_files(self) -> None:
        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Upload attachment content",
            "",
            "HTML files (*.html *.htm);;All files (*)",
        )
        if not file_paths:
            return

        imported = 0
        first_imported: AttachmentDraftEditor | None = None
        self._show_subject_body_loader("Uploading attachment files.")
        self._workspace_loading = True
        try:
            for file_name in file_paths:
                if self.attach_tabs.count() >= MAX_ATTACHMENT_TABS:
                    self.notify("Maximum of 50 content tabs reached")
                    break
                path = Path(file_name)
                if path.suffix.lower() in {".html", ".htm"}:
                    widget = self._import_html_attachment_file(path)
                    if widget is not None:
                        imported += 1
                        first_imported = first_imported or widget
                else:
                    self._log_action(f"Skipped unsupported content file: {path.name}")
        except Exception as exc:
            self._log_action(f"Failed to upload attachment files: {exc}")
            self.notify(f"Unable to upload content: {exc}")
        finally:
            self._workspace_loading = False
            self._hide_subject_body_loader()

        if self.attach_tabs.count() == 0:
            self._add_attachment_draft_tab(select=True)
        else:
            if first_imported is not None:
                self.attach_tabs.setCurrentWidget(first_imported)
            self._refresh_attachment_tab_labels()
            self._update_attachment_tab_controls()
            self._sync_active_attachment_widget_refs()

        if imported > 0:
            self._log_action(f"Uploaded {imported} attachment content(s)")
            self.notify(f"Uploaded {imported} content(s)")
        self._persist_attachment_state()

    def _load_attachment_tabs_from_local(self) -> None:
        state_payload = _load_attachment_state()
        _delete_local_drafts("attachment")
        tab_rows = state_payload.get("tabs") if isinstance(state_payload, dict) else []
        if not isinstance(tab_rows, list):
            tab_rows = []
        selected_index = int(state_payload.get("selected_index") or 0) if isinstance(state_payload, dict) else 0
        self.attach_tabs.blockSignals(True)
        try:
            for index in reversed(range(self.attach_tabs.count())):
                self.attach_tabs.removeTab(index)
            for row in tab_rows:
                if isinstance(row, dict):
                    self._add_attachment_draft_tab(row, select=False)
            if self.attach_tabs.count() == 0:
                self._add_attachment_draft_tab(select=True)
            else:
                self.attach_tabs.setCurrentIndex(min(max(selected_index, 0), self.attach_tabs.count() - 1))
            convert_enabled = bool(state_payload.get("convert_enabled", True)) if isinstance(state_payload, dict) else True
            format_value = self._normalize_attachment_format_value(str(state_payload.get("format_value") or self.attach_format_value or "PDF document")) if isinstance(state_payload, dict) else self._normalize_attachment_format_value(self.attach_format_value)
            file_name_mode = str(state_payload.get("file_name_mode") or self.attach_file_name_mode or "auto") if isinstance(state_payload, dict) else self.attach_file_name_mode
            file_name_value = str(state_payload.get("file_name_value") or self.attach_file_name_value or "") if isinstance(state_payload, dict) else self.attach_file_name_value
            self.attach_convert_checkbox.blockSignals(True)
            try:
                self.attach_convert_checkbox.setChecked(convert_enabled)
            finally:
                self.attach_convert_checkbox.blockSignals(False)
            self.attach_format_value = format_value or "PDF document"
            self.attach_file_name_mode = file_name_mode if file_name_mode in {"auto", "custom"} else "auto"
            self.attach_file_name_value = file_name_value
            self.attach_format_label.setText(self._attachment_format_summary(self.attach_format_value))
        finally:
            self.attach_tabs.blockSignals(False)
        self._refresh_attachment_tab_labels()
        self._update_attachment_tab_controls()
        self._sync_active_attachment_widget_refs()
        self._refresh_campaign_action_state()

    def _schedule_attachment_save(self) -> None:
        if self._workspace_loading:
            return
        self._refresh_campaign_action_state()
        self._attachment_save_timer.start()

    def _persist_attachment_state(self) -> None:
        if self._workspace_loading:
            return
        try:
            if self.attach_tabs.count() == 0:
                self._add_attachment_draft_tab(select=True)
            tabs_payload: list[dict[str, object]] = []
            for index in range(self.attach_tabs.count()):
                widget = self.attach_tabs.widget(index)
                if not isinstance(widget, AttachmentDraftEditor):
                    continue
                payload = widget.payload()
                title = payload["title"] or f"Content {index + 1}"
                html_text = payload["html_text"]
                tabs_payload.append(
                    {
                        "title": title[:64] or "Content",
                        "mode": payload["mode"],
                        "html_text": html_text,
                        "rich_html": payload["rich_html"],
                        "kind": "attachment",
                    }
                )
                widget.local_only = True
                self.attach_tabs.setTabText(index, self._attachment_tab_label(widget, index))
            active_widget = self._current_attachment_widget()
            if active_widget is not None:
                self.state.html_template_text = active_widget.content_html()
            _delete_local_drafts("attachment")
            _upsert_attachment_state(
                {
                    "tabs": tabs_payload,
                    "selected_index": self.attach_tabs.currentIndex(),
                    "convert_enabled": self.attach_convert_checkbox.isChecked(),
                    "format_value": self.attach_format_value,
                    "file_name_mode": self.attach_file_name_mode,
                    "file_name_value": self.attach_file_name_value,
                }
            )
        except Exception as exc:
            self._log_action(f"Failed to save attachment content: {exc}")
        finally:
            self._refresh_campaign_action_state()

    def _preview_attachment_editor_html(self, widget: AttachmentDraftEditor | None) -> None:
        if widget is None:
            self.notify("No attachment content available")
            return
        raw_html = widget.content_html().strip()
        if not raw_html:
            self.notify("Add attachment content first")
            return
        # Resolve every tag the way a real send does, so the preview (and
        # its Download PDF) match the attachment a recipient receives.
        recipient, subject, tag_values = self._preview_tag_context()
        html_content = self._apply_tags_to_text(raw_html, recipient, subject, tag_values)
        title = widget.title_text() or "Attachment Content Preview"
        dialog = self._build_preview_dialog(
            title,
            html_content,
            f"Previewing the selected attachment content for {recipient}.",
            raw_html=raw_html,
            on_save=lambda new_html, w=widget: self._save_attachment_widget_html(w, new_html),
            on_download=self._attachment_pdf_downloader(recipient, subject, tag_values),
        )
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._log_action(f"Opened attachment preview: {title}")
        self.notify("Content preview opened")

    def _clear_subject_body(self) -> None:
        self._subject_body_save_timer.stop()
        self.subject_input.clear()
        self.state.subject_text = ""
        current = self._current_body_widget()
        if current is None:
            current = self._add_body_draft_tab(select=True)
        current.set_content("Body 1", "Normal Message", "", "")
        self.state.body_mode = "Normal Message"
        self.state.plain_body_text = ""
        self.state.html_message_text = ""
        self.state.html_template_text = ""
        self._log_action("Cleared subject and body")
        self._schedule_subject_body_save()

    def _save_current_body_draft(self) -> None:
        if self._workspace_loading or not self.state.logged_in or not self.state.username:
            return
        self._show_subject_body_loader("Saving body.")
        try:
            self._persist_subject_body_state()
            current = self._current_body_widget()
            title = current.title_text() if current is not None else "Body"
            self._log_action(f"Saved body: {title or 'Body'}")
            self.notify("Body saved")
        except Exception as exc:
            self._log_action(f"Failed to save body: {exc}")
            self.notify("Unable to save body")
        finally:
            self._hide_subject_body_loader()

    def _show_subject_body_loader(self, subtitle: str) -> None:
        self.window().show_launch_loader("Please wait", subtitle)
        QApplication.processEvents()

    def _hide_subject_body_loader(self) -> None:
        self.window().hide_launch_loader()

    def _schedule_subject_body_save(self) -> None:
        if self._workspace_loading or not self.state.logged_in or not self.state.username:
            return
        self._refresh_campaign_action_state()
        self._subject_body_save_timer.start()

    def _read_text_template_file(self, path: Path) -> str:
        return path.read_text(encoding="utf-8-sig").strip()

    def _load_subject_from_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Load subject template",
            "",
            "CSV files (*.csv);;All files (*)",
        )
        if not file_path:
            return

        path = Path(file_path)
        self._show_subject_body_loader(f"Loading subject template from {path.name}.")
        try:
            if path.suffix.lower() != ".csv":
                raise ValueError("Please choose a CSV file.")
            raw_text = self._read_text_template_file(path)
            subjects = []
            for row in csv.reader(raw_text.splitlines()):
                for value in row:
                    subject = str(value or "").strip()
                    if subject:
                        subjects.append(subject)
            if len(subjects) > 100:
                raise ValueError("CSV can contain at most 100 subjects.")
            if self.subject_drafts_list.count() + len(subjects) > MAX_SUBJECTS:
                raise ValueError("Total subjects cannot exceed 100.")
            for subject in subjects:
                if len(subject) > 300:
                    raise ValueError("Each subject must be 300 characters or less.")
            if not subjects:
                subjects = [path.stem.replace("_", " ").strip() or "Subject"]

            self._workspace_loading = True
            self.subject_drafts_list.blockSignals(True)
            try:
                for subject in subjects:
                    item = QListWidgetItem()
                    self._set_subject_item_data(
                        item,
                        None,
                        subject[:64] or "Subject",
                        subject,
                        local_only=True,
                        local_draft_id=None,
                    )
                    self.subject_drafts_list.addItem(item)
                self.subject_drafts_list.setCurrentRow(self.subject_drafts_list.count() - 1)
            finally:
                self.subject_drafts_list.blockSignals(False)
            current = self.subject_drafts_list.currentItem()
            if current is not None:
                self.subject_input.setText(self._subject_item_subject(current))
                self.state.subject_text = self.subject_input.text().strip()
            self._update_subject_count_label()
            self._update_subject_toggle_visibility()
            self._persist_subject_body_state()
            self._log_action(f"Loaded {len(subjects)} subject(s) from {path.name}")
            self.notify(f"Loaded {len(subjects)} subject(s)")
        except Exception as exc:
            self.notify(f"Unable to load subject file: {exc}")
            self._log_action(f"Failed to load subject template from {path.name}: {exc}")
        finally:
            self._workspace_loading = False
            self._hide_subject_body_loader()

    def _load_body_from_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Load body template",
            "",
            "Text/HTML files (*.txt *.html *.htm);;All files (*)",
        )
        if not file_path:
            return

        path = Path(file_path)
        self._show_subject_body_loader(f"Loading body template from {path.name}.")
        try:
            body = self._read_text_template_file(path)
            is_html = path.suffix.lower() in {".html", ".htm"} or "<html" in body.lower()
            title = self._next_body_title()
            self._workspace_loading = True
            body_widget = self._create_and_store_body_tab(
                title=title,
                mode="HTML Message" if is_html else "Normal Message",
                plain_text="" if is_html else body,
                html_text=body if is_html else "",
                source_name=path.name,
            )
            if body_widget is None:
                return
            title = body_widget.title_text() or title
            if is_html:
                body_widget.set_content(title, "HTML Message", "", body)
            else:
                body_widget.set_content(title, "Normal Message", body, "")
            self._sync_active_body_widget_refs()
            self._log_action(f"Loaded body from {path.name}")
            self.notify(f"Loaded body from {path.name}")
        except Exception as exc:
            self.notify(f"Unable to load body file: {exc}")
            self._log_action(f"Failed to load body template from {path.name}: {exc}")
        finally:
            self._workspace_loading = False
            self._hide_subject_body_loader()

    def _upload_body_files(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            self.notify("Sign in first to upload bodies")
            return

        file_paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Upload bodies",
            "",
            "CSV or HTML files (*.csv *.html *.htm);;CSV files (*.csv);;HTML files (*.html *.htm);;All files (*)",
        )
        if not file_paths:
            return

        imported = 0
        self._first_uploaded_body: BodyDraftEditor | None = None
        self._show_subject_body_loader("Uploading body files.")
        self._workspace_loading = True
        try:
            for file_name in file_paths:
                if self.body_tabs.count() >= MAX_BODY_TABS:
                    self.notify("Maximum of 50 bodies reached")
                    break

                path = Path(file_name)
                suffix = path.suffix.lower()
                if suffix == ".csv":
                    imported += self._import_csv_body_file(path)
                elif suffix in {".html", ".htm"}:
                    imported += self._import_html_body_file(path)
                else:
                    self._log_action(f"Skipped unsupported body file: {path.name}")
        except Exception as exc:
            self._log_action(f"Failed to upload body files: {exc}")
            self.notify(f"Unable to upload bodies: {exc}")
        finally:
            self._workspace_loading = False
            self._hide_subject_body_loader()

        if self.body_tabs.count() == 0:
            self._add_body_draft_tab(select=True)
        else:
            if self._first_uploaded_body is not None:
                self.body_tabs.setCurrentWidget(self._first_uploaded_body)
            self._refresh_body_tab_labels()
            self._update_body_tab_controls()
            self._sync_active_body_widget_refs()
        self._first_uploaded_body = None

        if imported > 0:
            self._log_action(f"Uploaded {imported} body(s)")
            self.notify(f"Uploaded {imported} body(s)")
        self._schedule_subject_body_save()

    def _next_body_title(self) -> str:
        return f"Body {self.body_tabs.count() + 1}"

    def _import_csv_body_file(self, path: Path) -> int:
        imported = 0
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            rows = [row for row in reader if any(str(cell).strip() for cell in row)]

        for index, row in enumerate(rows, start=1):
            if self.body_tabs.count() >= MAX_BODY_TABS:
                break
            cells = [str(cell).strip() for cell in row if str(cell).strip()]
            if not cells:
                continue
            body_text = cells[0]
            title = self._next_body_title()
            self._create_and_store_body_tab(
                title=title,
                mode="Normal Message",
                plain_text=body_text,
                html_text="",
                source_name=path.name,
            )
            imported += 1
        return imported

    def _import_html_body_file(self, path: Path) -> int:
        body = self._read_text_template_file(path)
        if not body.strip():
            return 0
        title = self._next_body_title()
        self._create_and_store_body_tab(
            title=title,
            mode="HTML Message",
            plain_text="",
            html_text=body,
            source_name=path.name,
        )
        return 1

    @staticmethod
    def _body_widget_is_empty(widget: BodyDraftEditor) -> bool:
        payload = widget.payload()
        plain = str(payload.get("plain_text") or "").strip()
        html_text = str(payload.get("html_text") or "").strip()
        return plain in {"", _DEFAULT_BODY_TEXT} and html_text in {"", "<div></div>"}

    def _create_and_store_body_tab(
        self,
        *,
        title: str,
        mode: str,
        plain_text: str,
        html_text: str,
        source_name: str = "",
    ) -> BodyDraftEditor | None:
        """Put uploaded/loaded content into the first empty body tab (Body 1 on a
        fresh workspace); only open a new tab when every tab has content."""
        widget = next(
            (
                item
                for item in (self.body_tabs.widget(i) for i in range(self.body_tabs.count()))
                if isinstance(item, BodyDraftEditor) and self._body_widget_is_empty(item)
            ),
            None,
        )
        if widget is not None:
            widget.set_content(
                widget.title_text() or title, mode, plain_text, html_text if mode == "HTML Message" else ""
            )
            self._rename_body_tab(widget, widget.title_text())
        else:
            if self.body_tabs.count() >= MAX_BODY_TABS:
                return None
            record = {
                "title": title[:64] or "Body",
                "mode": mode,
                "plain_text": plain_text,
                "html_text": html_text if mode == "HTML Message" else "",
            }
            widget = self._add_body_draft_tab(record, select=False)
            if widget is None:
                return None
        if getattr(self, "_first_uploaded_body", None) is None:
            self._first_uploaded_body = widget
        self._refresh_body_tab_labels()
        self._update_body_tab_controls()
        self._persist_subject_body_state()
        return widget

    def _persist_subject_body_state(self) -> None:
        if self._workspace_loading or not self.state.logged_in or not self.state.username:
            return

        subject = self.subject_input.text().strip()
        current_subject = self._selected_subject_item()
        current_body = self._current_body_widget()
        current_attachment = self._current_attachment_widget()
        if current_body is None:
            current_body = self._add_body_draft_tab(select=True)
        body_payload = current_body.payload() if current_body is not None else {"mode": "Normal Message", "plain_text": "", "html_text": "", "title": "Body"}
        body_mode = str(body_payload["mode"])
        plain_body = str(body_payload["plain_text"])
        html_body = str(body_payload["html_text"])
        body_title = str(body_payload["title"] or "Body")
        attachment_html = current_attachment.content_html() if current_attachment is not None else ""

        self.state.subject_text = subject
        self.state.plain_body_text = plain_body
        self.state.html_message_text = html_body
        self.state.body_mode = body_mode
        self.state.html_template_text = attachment_html

        try:
            subject_rows = []
            for index in range(self.subject_drafts_list.count()):
                item = self.subject_drafts_list.item(index)
                if item is None:
                    continue
                row_subject = self._subject_item_subject(item).strip() or item.text().strip()
                if row_subject:
                    subject_rows.append({"title": row_subject[:64] or "Subject", "subject": row_subject})
            if subject:
                if current_subject is not None:
                    current_index = self.subject_drafts_list.row(current_subject)
                    if current_index >= 0 and current_index < len(subject_rows):
                        subject_rows[current_index] = {"title": subject[:64] or "Subject", "subject": subject}
                    else:
                        subject_rows.append({"title": subject[:64] or "Subject", "subject": subject})
                else:
                    subject_rows.append({"title": subject[:64] or "Subject", "subject": subject})
            _upsert_ui_state(
                LOCAL_SUBJECT_STATE_KEY,
                {
                    "subjects": subject_rows,
                    "selected_index": max(self.subject_drafts_list.currentRow(), 0) if self.subject_drafts_list.count() > 0 else -1,
                },
            )

            body_rows = []
            for index in range(self.body_tabs.count()):
                widget = self.body_tabs.widget(index)
                if not isinstance(widget, BodyDraftEditor):
                    continue
                payload = widget.payload()
                mode = payload["mode"]
                title = payload["title"] or f"Body {index + 1}"
                plain = payload["plain_text"]
                html_text = payload["html_text"]
                body_rows.append(
                    {
                        "title": title[:64] or "Body",
                        "mode": mode,
                        "plain_text": plain,
                        "html_text": html_text if mode == "HTML Message" else "",
                    }
                )
            _upsert_ui_state(
                LOCAL_BODY_STATE_KEY,
                {
                    "tabs": body_rows,
                    "selected_index": self.body_tabs.currentIndex(),
                },
            )

            self._rename_body_tab(current_body, body_title)
        except Exception as exc:
            self._log_action(f"Failed to save subject/body state: {exc}")
        finally:
            self._refresh_campaign_action_state()

    def _save_subject_body_draft(self) -> None:
        if not self.state.logged_in or not self.state.username:
            self.notify("Sign in first to save changes")
            return

        self._show_subject_body_loader("Saving subject and body.")
        try:
            self._persist_subject_body_state()
            title = self.subject_input.text().strip() or "Untitled Subject"
            self._log_action(f"Saved subject and body: {title}")
            self.notify("Subject and body saved")
        except Exception as exc:
            self._log_action(f"Failed to save subject and body: {exc}")
            self.notify("Unable to save subject and body")
        finally:
            self._hide_subject_body_loader()

    def _decode_setting_value(self, raw_value) -> object:
        if raw_value is None:
            return None
        if isinstance(raw_value, str):
            try:
                return json.loads(raw_value)
            except Exception:
                return raw_value
        return raw_value

    def _update_subject_count_label(self) -> None:
        self.subject_count_label.setText(_subject_count_text(self.subject_drafts_list.count()))

    def _load_subjects(self) -> None:
        self._workspace_loading = True
        try:
            payload = _load_ui_state(LOCAL_SUBJECT_STATE_KEY)
            subject_rows = payload.get("subjects") or []
            if not isinstance(subject_rows, list):
                subject_rows = []

            self.subject_drafts_list.blockSignals(True)
            try:
                self.subject_drafts_list.clear()
                for row in reversed(subject_rows):
                    if not isinstance(row, dict):
                        continue
                    item = QListWidgetItem()
                    title = str(row.get("title") or row.get("subject") or "Subject")
                    subject = str(row.get("subject") or row.get("title") or "")
                    self._set_subject_item_data(
                        item,
                        None,
                        title,
                        subject,
                        local_only=True,
                        local_draft_id=None,
                    )
                    self.subject_drafts_list.addItem(item)
                if self.subject_drafts_list.count() > 0:
                    self.subject_drafts_list.setCurrentRow(self.subject_drafts_list.count() - 1)
            finally:
                self.subject_drafts_list.blockSignals(False)

            current_subject = self.subject_drafts_list.currentItem()
            if current_subject is not None:
                subject = self._subject_item_subject(current_subject)
                self.subject_input.blockSignals(True)
                try:
                    self.subject_input.setText(subject)
                finally:
                    self.subject_input.blockSignals(False)
                self.state.subject_text = subject

            self._update_subject_count_label()
            self._update_subject_toggle_visibility()
        finally:
            self._workspace_loading = False
        self._refresh_campaign_action_state()

    def _schedule_pending_emails_save(self) -> None:
        if self._workspace_loading:
            return
        self.state.pending_emails_validated = False
        self._refresh_campaign_action_state()
        self._refresh_pending_email_summary()
        self._pending_emails_save_timer.start()

    def _refresh_pending_email_summary(self) -> None:
        if self._workspace_loading:
            return

        source_text = self.pending_emails_editor.toPlainText()
        candidates = self._extract_email_candidates(source_text)
        unique_candidates = self._deduplicate_email_candidates(candidates)
        total_count = len(candidates)
        self.data_summary_labels["total"].setText(str(total_count))
        self.data_summary_labels["duplicates"].setText(str(total_count - len(unique_candidates)))

        if self.state.pending_emails_validated:
            accepted_count = len(self.state.pending_recipients)
            self.data_summary_labels["valid"].setText(str(accepted_count))
            self.data_summary_labels["filter_count"].setText(str(accepted_count))
        else:
            self.data_summary_labels["valid"].setText("0")
            self.data_summary_labels["filter_count"].setText("0")

    def _persist_pending_emails_state(self) -> None:
        if self._workspace_loading:
            return
        try:
            source_text = self.pending_emails_editor.toPlainText()
            emails = self._extract_email_candidates(source_text)
            gmail_only = self.standard_email_radio.isChecked()
            if source_text.strip() or emails:
                _upsert_ui_state(
                    LOCAL_PENDING_EMAILS_STATE_KEY,
                    {
                        "raw_text": source_text,
                        "emails": emails,
                        "gmail_only": gmail_only,
                        "validated": bool(self.state.pending_emails_validated),
                    },
                )
            else:
                _delete_ui_state(LOCAL_PENDING_EMAILS_STATE_KEY)
        except Exception as exc:
            self._log_action(f"Failed to save pending emails: {exc}")
        finally:
            self._refresh_campaign_action_state()

    def _load_pending_emails_from_local(self) -> None:
        payload = _load_ui_state(LOCAL_PENDING_EMAILS_STATE_KEY)
        raw_text = str(payload.get("raw_text") or "")
        emails_value = payload.get("emails") or []
        emails: list[str] = []
        if isinstance(emails_value, list):
            for value in emails_value:
                email = str(value).strip().lower()
                if email:
                    emails.append(email)
        if not raw_text and emails:
            raw_text = "\n".join(emails)

        self.pending_emails_editor.blockSignals(True)
        try:
            self.pending_emails_editor.setPlainText(raw_text)
        finally:
            self.pending_emails_editor.blockSignals(False)

        self.state.pending_recipients = emails[:]
        self.state.pending_emails_validated = bool(payload.get("validated"))
        self._refresh_pending_email_summary()
        self._refresh_campaign_action_state()

    def _sync_subject_body_widgets(self) -> None:
        self._workspace_loading = True
        try:
            if self.body_tabs.count() == 0:
                self._load_body_tabs_from_state()
            self._sync_active_body_widget_refs()
            self._update_body_tab_controls()
            self._sync_active_attachment_widget_refs()
        finally:
            self._workspace_loading = False

    def _load_body_tabs_from_state(self) -> None:
        payload = _load_ui_state(LOCAL_BODY_STATE_KEY)
        tab_rows = payload.get("tabs") or []
        if not isinstance(tab_rows, list):
            tab_rows = []
        selected_index = int(payload.get("selected_index") or -1)

        self.body_tabs.blockSignals(True)
        try:
            for index in reversed(range(self.body_tabs.count())):
                self.body_tabs.removeTab(index)
            for row in tab_rows:
                if not isinstance(row, dict):
                    continue
                self._add_body_draft_tab(
                    {
                        "title": str(row.get("title") or row.get("label") or "Body"),
                        "mode": str(row.get("mode") or "Normal Message"),
                        "plain_text": str(row.get("plain_text") or ""),
                        "html_text": str(row.get("html_text") or ""),
                    },
                    select=False,
                )
            if self.body_tabs.count() == 0:
                self._add_body_draft_tab(select=True)
            elif 0 <= selected_index < self.body_tabs.count():
                self.body_tabs.setCurrentIndex(selected_index)
            else:
                self.body_tabs.setCurrentIndex(self.body_tabs.count() - 1)
        finally:
            self.body_tabs.blockSignals(False)
        self._refresh_body_tab_labels()
        self._update_body_tab_controls()
        self._sync_active_body_widget_refs()
        self._refresh_campaign_action_state()

    def load_user_workspace(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            return

        self._workspace_loading = True
        try:
            settings_payload = api_get_settings(self.state.auth_token)
        except Exception:
            settings_payload = {}

        try:
            settings_rows = settings_payload.get("settings") or []
            settings_map: dict[str, object] = {}
            for row in settings_rows:
                key = str(row.get("setting_key") or "")
                if not key:
                    continue
                settings_map[key] = self._decode_setting_value(row.get("setting_value_json"))

            self.state.body_mode = str(settings_map.get("body_mode") or self.state.body_mode or "Normal Message")
            self.state.subject_text = str(settings_map.get("subject_text") or self.state.subject_text or "")
            self.state.plain_body_text = str(settings_map.get("plain_body_text") or self.state.plain_body_text or "")
            self.state.html_message_text = str(settings_map.get("html_message_text") or self.state.html_message_text or "")
            self.state.html_template_text = str(settings_map.get("html_template_text") or self.state.html_template_text or "")
            self._load_sending_settings_state(settings_map)
            self._load_browser_state()
            self._load_subjects()
            self._load_body_tabs_from_state()
            self._load_attachment_tabs_from_local()
            self._load_pending_emails_from_local()
            self._load_data_tab_settings()
            self._load_tags_state()
        finally:
            self._workspace_loading = False
            self._sync_subject_body_widgets()

    @staticmethod
    def _clear_plain_text_editor(editor: QPlainTextEdit) -> None:
        signals_were_blocked = editor.blockSignals(True)
        try:
            # Avoid QWidgetTextControl.clear(), which can rebuild internal Qt
            # signal connections while campaign QObjects are being destroyed.
            # Removing the selected document text keeps the existing control
            # and its connections intact.
            cursor = editor.textCursor()
            cursor.select(QTextCursor.Document)
            cursor.removeSelectedText()
            editor.setTextCursor(cursor)
        finally:
            editor.blockSignals(signals_were_blocked)

    def _open_data_tab_settings(self) -> None:
        dialog = DataTabSettingsDialog(
            self,
            scale=self._scale,
            auto_delete_sent=bool(getattr(self.state, "auto_delete_sent_emails", True)),
        )
        if dialog.exec() == QDialog.Accepted:
            enabled = bool(dialog.auto_delete_checkbox.isChecked())
            self.state.auto_delete_sent_emails = enabled
            _upsert_ui_state(LOCAL_DATA_TAB_SETTINGS_KEY, {"auto_delete_sent_emails": enabled})
            self._log_action(f"Auto email delete {'enabled' if enabled else 'disabled'}")

    def _load_data_tab_settings(self) -> None:
        payload = _load_ui_state(LOCAL_DATA_TAB_SETTINGS_KEY)
        if "auto_delete_sent_emails" in payload:
            self.state.auto_delete_sent_emails = bool(payload.get("auto_delete_sent_emails"))
        else:
            self.state.auto_delete_sent_emails = True

    def _on_campaign_email_sent(self, recipient: str, subject: str) -> None:
        if not bool(getattr(self.state, "auto_delete_sent_emails", True)):
            return
        self._remove_sent_recipient_from_list(recipient)

    def _remove_sent_recipient_from_list(self, recipient: str) -> None:
        email = str(recipient or "").strip().lower()
        if not email:
            return

        lines = self.pending_emails_editor.toPlainText().split("\n")
        remaining_lines: list[str] = []
        removed = False
        for line in lines:
            if not removed and line.strip().lower() == email:
                removed = True
                continue
            remaining_lines.append(line)
        if not removed:
            return

        self.pending_emails_editor.blockSignals(True)
        try:
            self.pending_emails_editor.setPlainText("\n".join(remaining_lines))
        finally:
            self.pending_emails_editor.blockSignals(False)

        self.state.pending_recipients = [
            item for item in self.state.pending_recipients if str(item).strip().lower() != email
        ]
        self._refresh_pending_email_summary()
        self._persist_pending_emails_state()
        self._refresh_campaign_action_state()

    def _clear_pending_emails(self) -> None:
        if self._campaign_active or self._campaign_threads:
            self.notify("Cancel the campaign and wait for all sending tabs to stop before clearing recipients")
            return
        self._clear_plain_text_editor(self.pending_emails_editor)
        self.state.pending_recipients = []
        self.state.pending_emails_validated = False
        _delete_ui_state(LOCAL_PENDING_EMAILS_STATE_KEY)
        self._refresh_pending_email_summary()
        self._log_action("Cleared pending email list")

    def _show_email_loader(self, subtitle: str) -> None:
        self.window().show_launch_loader("Please wait", subtitle)
        QApplication.processEvents()

    def _hide_email_loader(self) -> None:
        self.window().hide_launch_loader()

    def _extract_email_candidates(self, text: str) -> list[str]:
        pattern = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        candidates: list[str] = []
        for match in pattern.finditer(text or ""):
            email = match.group(0).strip().strip("<>[]{}()\"'.,;:")
            if email:
                candidates.append(email.lower())
        return candidates

    def _deduplicate_email_candidates(self, emails: list[str]) -> list[str]:
        """Return case-insensitive unique recipients while preserving input order."""
        unique: list[str] = []
        seen: set[str] = set()
        for value in emails:
            email = str(value or "").strip().lower()
            if not email or email in seen:
                continue
            seen.add(email)
            unique.append(email)
        return unique

    @staticmethod
    def _validate_email_candidates(
        candidates: list[str],
        gmail_only: bool,
    ) -> tuple[list[str], list[str], int]:
        """Filter invalid domains while retaining duplicate recipient rows."""
        accepted: list[str] = []
        rejected: list[str] = []
        seen: set[str] = set()
        duplicates = 0
        for email in candidates:
            domain = email.rsplit("@", 1)[-1].lower() if "@" in email else ""
            allowed = (domain == "gmail.com") if gmail_only else bool(domain)
            if not allowed:
                rejected.append(email)
                continue
            if email in seen:
                duplicates += 1
            else:
                seen.add(email)
            # A duplicate is still a separate campaign row and must receive
            # its own email. The count remains visible for information only.
            accepted.append(email)
        return accepted, rejected, duplicates

    def _load_pending_emails_from_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Load recipient file",
            "",
            "Data files (*.csv *.xlsx *.xls *.txt);;CSV files (*.csv);;Excel files (*.xlsx *.xls);;Text files (*.txt);;All files (*)",
        )
        if not file_path:
            return

        path = Path(file_path)
        self._show_email_loader(f"Loading recipient data from {path.name}.")
        try:
            emails = self._read_email_file(path)
        except Exception as exc:
            self.notify(f"Unable to load file: {exc}")
            self._log_action(f"Failed to load pending emails from {path.name}: {exc}")
            return
        finally:
            self._hide_email_loader()

        self.pending_emails_editor.blockSignals(True)
        try:
            self.pending_emails_editor.setPlainText("\n".join(emails))
        finally:
            self.pending_emails_editor.blockSignals(False)
        self.state.pending_recipients = emails[:]
        self.state.pending_emails_validated = False
        self._persist_pending_emails_state()
        self._log_action(f"Loaded pending emails from {path.name}")
        self.notify(f"Loaded {len(emails)} email(s)")
        self._prompt_validate_pending_emails()

    def _read_email_file(self, path: Path) -> list[str]:
        suffix = path.suffix.lower()
        rows: list[str] = []
        if suffix in {".xlsx", ".xls"}:
            try:
                import pandas as pd
            except Exception as exc:
                raise RuntimeError("Excel support requires pandas and openpyxl.") from exc
            frame = pd.read_excel(path, header=None, dtype=str)
            for value in frame.fillna("").astype(str).to_numpy().ravel().tolist():
                rows.extend(self._extract_email_candidates(value))
        else:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                if suffix == ".csv":
                    reader = csv.reader(handle)
                    for row in reader:
                        for cell in row:
                            rows.extend(self._extract_email_candidates(cell))
                else:
                    rows.extend(self._extract_email_candidates(handle.read()))

        # Preserve the source list exactly. Duplicate removal is an explicit
        # validation action and must not happen when the user chooses No.
        return rows

    def _prompt_validate_pending_emails(self) -> None:
        reply = QMessageBox.question(
            self,
            "Validate Emails",
            "Do you want to validate the customer email list now?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self._validate_pending_emails(confirm=False)
        else:
            self._log_action("Skipped email validation by user choice")

    def _validate_pending_emails(self, confirm: bool = True) -> None:
        if confirm:
            reply = QMessageBox.question(
                self,
                "Validate Emails",
                "Do you want to validate the customer email list now?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                self._log_action("Skipped email validation by user choice")
                return

        self._show_email_loader("Validating customer email addresses.")
        try:
            source_text = self.pending_emails_editor.toPlainText()
            candidates = self._extract_email_candidates(source_text)
            gmail_only = self.standard_email_radio.isChecked()

            accepted, rejected, duplicates = self._validate_email_candidates(candidates, gmail_only)

            self.state.pending_recipients = accepted[:]
            self.state.pending_emails_validated = True
            self.pending_emails_editor.blockSignals(True)
            try:
                self.pending_emails_editor.setPlainText("\n".join(accepted))
            finally:
                self.pending_emails_editor.blockSignals(False)
            self.data_summary_labels["total"].setText(str(len(candidates)))
            self.data_summary_labels["valid"].setText(str(len(accepted)))
            self.data_summary_labels["filter_count"].setText(str(len(accepted)))
            self.data_summary_labels["duplicates"].setText(str(duplicates))
            self._persist_pending_emails_state()

            mode_label = "gmail.com only" if gmail_only else "mixed domains"
            self._log_action(
                f"Validated {len(candidates)} email candidate(s) in {mode_label}: "
                f"{len(accepted)} valid, {len(rejected)} filtered out, "
                f"{duplicates} duplicate row(s) retained"
            )
            self.notify(f"{len(accepted)} valid email(s) ready")
        finally:
            self._hide_email_loader()

    def eventFilter(self, obj, event):
        if obj is self.pending_emails_editor and event.type() == QEvent.KeyPress:
            if event.matches(QKeySequence.Paste):
                result = super().eventFilter(obj, event)
                QTimer.singleShot(0, self._prompt_validate_pending_emails)
                return result
        return super().eventFilter(obj, event)

    def _add_session_row(self, row_widget: QWidget) -> None:
        # Rows match the list's visible width so nothing scrolls sideways.
        row_width = max(0, self.session_list.viewport().width() - 2 * self.session_list.spacing())
        hint = row_widget.sizeHint()
        list_item = QListWidgetItem()
        list_item.setSizeHint(QSize(min(hint.width(), row_width) if row_width else hint.width(), hint.height()))
        self.session_list.addItem(list_item)
        self.session_list.setItemWidget(list_item, row_widget)

    def _refresh_sessions(self) -> None:
        self.session_list.clear()
        for index, account in enumerate(self._smtp_accounts, start=1):
            self._add_session_row(self._smtp_account_row(account, index))
        self._update_sending_mode_lock()

    def _refresh_activity(self) -> None:
        self._sync_plain_log_view(
            self.send_log_view,
            self._campaign_send_log_entries,
            "_rendered_send_log_entries",
            "[--:--:--] No send events yet.",
            80,
        )

    def _sync_plain_log_view(
        self,
        view: QPlainTextEdit,
        entries: list[str],
        rendered_attribute: str,
        placeholder: str,
        maximum_lines: int,
    ) -> None:
        """Append only the log delta; never rewrite a live QTextDocument."""
        desired = tuple(str(item) for item in entries[-maximum_lines:])
        rendered = tuple(getattr(self, rendered_attribute, ()))
        if desired == rendered:
            return

        overlap = 0
        maximum_overlap = min(len(rendered), len(desired))
        for size in range(maximum_overlap, 0, -1):
            if rendered[-size:] == desired[:size]:
                overlap = size
                break

        if not desired:
            view.clear()
            view.appendPlainText(placeholder)
        elif overlap == 0:
            # Resets and workspace switches are infrequent. Rebuild only the
            # bounded visible window, using the plain-text append path.
            view.clear()
            view.appendPlainText("\n".join(desired))
        else:
            new_entries = desired[overlap:]
            if new_entries:
                view.appendPlainText("\n".join(new_entries))

        setattr(self, rendered_attribute, desired)
        # Coalesce parallel tab updates into one post-layout scroll operation.
        if not self._log_scroll_timer.isActive():
            self._log_scroll_timer.start()

    def _scroll_runtime_logs_to_end(self) -> None:
        scrollbar = self.send_log_view.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _refresh_controls(self) -> None:
        self.normal_message_button.setChecked(self.state.body_mode == "Normal Message")
        self.html_message_button.setChecked(self.state.body_mode == "HTML Message")
        self.sender_limit.blockSignals(True)
        self.sender_limit.setValue(int(getattr(self.state, "sender_limit", 300)))
        self.sender_limit.blockSignals(False)
        self.delay_from.blockSignals(True)
        self.delay_from.setValue(float(getattr(self.state, "delay_from", DEFAULT_SEND_DELAY_SECONDS)))
        self.delay_from.blockSignals(False)
        self.delay_to.blockSignals(True)
        self.delay_to.setValue(float(getattr(self.state, "delay_to", DEFAULT_SEND_DELAY_SECONDS)))
        self.delay_to.blockSignals(False)
        self.retry_count.blockSignals(True)
        self.retry_count.setValue(int(getattr(self.state, "retry_count", 3)))
        self.retry_count.blockSignals(False)
        self.retry_enable_checkbox.blockSignals(True)
        self.retry_enable_checkbox.setChecked(bool(getattr(self.state, "retry_enabled", True)))
        self.retry_enable_checkbox.blockSignals(False)
        self.automatic_send_checkbox.blockSignals(True)
        self.automatic_send_checkbox.setChecked(
            bool(getattr(self.state, "automatic_no_delay", False))
        )
        self.automatic_send_checkbox.blockSignals(False)
        self.fast_compose_checkbox.blockSignals(True)
        self.fast_compose_checkbox.setChecked(bool(getattr(self.state, "fast_compose", True)))
        self.fast_compose_checkbox.blockSignals(False)
        self._sync_automatic_sending_ui()
        self.delay_fixed_radio.blockSignals(True)
        self.delay_random_radio.blockSignals(True)
        self.delay_human_radio.blockSignals(True)
        delay_type = getattr(self.state, "delay_type", "Fixed")
        self.delay_fixed_radio.setChecked(delay_type == "Fixed")
        self.delay_random_radio.setChecked(delay_type != "Fixed" and delay_type != "Human-like pattern")
        self.delay_human_radio.setChecked(delay_type == "Human-like pattern")
        self.delay_fixed_radio.blockSignals(False)
        self.delay_random_radio.blockSignals(False)
        self.delay_human_radio.blockSignals(False)
        self.send_seq_radio.blockSignals(True)
        self.send_rand_radio.blockSignals(True)
        self.send_seq_radio.setChecked(getattr(self.state, "email_send_order", "Sequential") != "Random shuffle")
        self.send_rand_radio.setChecked(getattr(self.state, "email_send_order", "Sequential") == "Random shuffle")
        self.send_seq_radio.blockSignals(False)
        self.send_rand_radio.blockSignals(False)
        self.window_parallel_radio.blockSignals(True)
        self.window_sequential_radio.blockSignals(True)
        self.window_parallel_radio.setChecked(getattr(self.state, "window_send_mode", "Parallel") != "Sequential")
        self.window_sequential_radio.setChecked(getattr(self.state, "window_send_mode", "Parallel") == "Sequential")
        self.window_parallel_radio.blockSignals(False)
        self.window_sequential_radio.blockSignals(False)
        current_body = self._current_body_widget()
        if current_body is not None:
            current_body.set_mode(self.state.body_mode)
        self.active_windows_value.setText(str(len(self._browser_sessions)))
        self.launch_preset_label.setText(self.state.launch_preset or "None")
        self.progress_bar.setValue(0)
        self.ai_provider_combo.blockSignals(True)
        self.ai_provider_combo.setCurrentText(self.state.ai_provider)
        self.ai_provider_combo.blockSignals(False)
        self.ai_api_key_input.blockSignals(True)
        self.ai_api_key_input.setText(getattr(self.state, "ai_api_key", ""))
        self.ai_api_key_input.blockSignals(False)
        self._refresh_ai_models()
        self._sync_ai_connection_ui()

    def _log_action(self, message: str) -> None:
        timestamp = QDateTime.currentDateTime().toString("hh:mm:ss")
        self.state.activity_log.append(f"[{timestamp}] {message}")
        if len(self.state.activity_log) > 1000:
            del self.state.activity_log[:-1000]
        # Activity is intentionally local. Campaign actions must never create
        # remote database requests or one reporting thread per event.
        self._refresh_activity()
        if callable(self.notify):
            self.notify(message)

    _LANE_STATUS_COLORS = {"Done": "#89d185", "Sending": "#4fc1ff", "Stopped": "#d7ba7d", "Queued": "#9e9e9e"}

    def _row_target(self, row) -> int:
        """How many emails this row is expected to send (shown as sent/target)."""
        if row.lane_state == "done" or row.halt_reason:
            return row.lane_taken
        queue = self._lane_queue
        if row.lane_state not in {"running", "queued"} or queue is None:
            return 0
        limit = self._row_limit(row)
        lane_rows = [self._lane_row_of.get(lane_id) for lane_id in self._campaign_running_workers]
        active = sum(1 for item in lane_rows if item is not None and not item.paused) or 1
        mine = 0 if row.paused else sum(1 for item in lane_rows if item is row)
        share = ceil(queue.remaining() * mine / active)
        return row.lane_taken + min(limit - row.lane_taken, share)

    def _smtp_account_row(self, account: SmtpAccountHandle, index: int) -> QWidget:
        return self._lane_row_widget(account)

    def _lane_row_widget(self, row) -> QWidget:
        """One Active Sessions row: status, sent/target, Start/Stop, Try, errors, remove."""
        widget = QFrame()
        widget.setObjectName("sessionRow")
        row_layout = QVBoxLayout(widget)
        row_layout.setContentsMargins(_scaled_int(8, self._scale), _scaled_int(7, self._scale), _scaled_int(8, self._scale), _scaled_int(7, self._scale))
        row_layout.setSpacing(_scaled_int(4, self._scale))
        widget.setMinimumHeight(_scaled_int(52, self._scale))

        dot = QLabel("●")
        dot.setObjectName("sessionDot")
        name = self._row_name(row)
        label = QLabel(name if len(name) <= 25 else name[:22] + "...")
        label.setObjectName("sessionTitleSmall")
        tip = [name]
        item = self._smtp_credential_item(row.account_email)
        fixed_name = str(item.get("sender_name") or "") if item is not None else ""
        if fixed_name:
            tip.append(f"Sender name (Auto): {fixed_name}")
        label.setToolTip("\n".join(tip))

        status = self._lane_status(row)
        state = QLabel(status)
        state.setObjectName("sessionState")
        if row.halt_reason or status == "Failed":
            color = "#f48771"
        elif status == "Done" and row.errors:
            color = "#d7ba7d"  # finished, but some emails failed — see the ! details
        else:
            color = self._LANE_STATUS_COLORS.get(status)
        if color:
            state.setStyleSheet(f"color: {color};")
        state.setToolTip(row.halt_reason or status)
        sent, target = row.send_completed, self._row_target(row)
        count = QLabel(f"({sent}/{target})" if (target or sent) else "")
        count.setObjectName("sessionState")
        count.setToolTip(f"{sent} sent of {target} expected")

        can_send = self._row_can_send(row)
        running = row.lane_state == "running" and not row.paused
        toggle_button = QPushButton("Stop" if running else "Start")
        if running:
            toggle_button.setObjectName("warningButton")
            toggle_button.setStyleSheet("padding: 2px 6px;")
            toggle_button.setToolTip("Pause sending from this session")
        else:
            toggle_button.setStyleSheet(
                "QPushButton { padding: 2px 6px; background: #2e7d32; color: #ffffff; }"
                "QPushButton:hover { background: #388e3c; }"
                "QPushButton:disabled { background: #2f3a2f; color: #8a8a8a; }"
            )
            toggle_button.setEnabled(can_send)
            toggle_button.setToolTip(
                "Resume sending from this session"
                if row.lane_state == "running"
                else ("Send from this session now" if not self._campaign_active else "Join the running campaign")
            )
        toggle_button.clicked.connect(lambda _, r=row: self._lane_row_action(r))

        try_button = QPushButton("Try")
        try_button.setObjectName("secondaryButton")
        try_button.setStyleSheet("padding: 2px 6px;")
        try_button.setEnabled(can_send)
        try_button.setToolTip("Send a test email from this session")
        try_button.clicked.connect(lambda _, r=row: self._open_row_test(r))

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(_scaled_int(4, self._scale))
        bottom_row.addWidget(state)
        bottom_row.addWidget(count)
        bottom_row.addStretch()
        bottom_row.addWidget(toggle_button)
        bottom_row.addWidget(try_button)
        if row.errors or row.halt_reason:
            error_button = QPushButton("!")
            error_button.setObjectName("dangerButton")
            error_button.setFixedWidth(_scaled_int(24, self._scale))
            error_button.setStyleSheet("padding: 2px 0px;")
            error_button.setToolTip(f"{len(row.errors)} error(s) — click for details")
            error_button.clicked.connect(lambda _, r=row: self._show_row_errors(r))
            bottom_row.addWidget(error_button)
        remove_button = QPushButton("✕")
        remove_button.setObjectName("dangerButton")
        remove_button.setFixedWidth(_scaled_int(24, self._scale))
        remove_button.setStyleSheet("padding: 2px 0px;")
        remove_button.setToolTip("Remove this SMTP credential")
        remove_button.setEnabled(not self._campaign_active)
        remove_button.clicked.connect(lambda _, e=row.account_email: self._remove_smtp_credential(e))
        bottom_row.addWidget(remove_button)

        top_row = QHBoxLayout()
        top_row.setSpacing(_scaled_int(6, self._scale))
        top_row.addWidget(dot)
        top_row.addWidget(label)
        top_row.addStretch()

        row_layout.addLayout(top_row)
        row_layout.addLayout(bottom_row)
        return widget

    def refresh(self) -> None:
        self._refresh_controls()
        self._sync_subject_body_widgets()
        self._refresh_sessions()
        self._refresh_activity()


class EzyMailerApplication(QApplication):
    """Keep the Qt event loop alive while campaign QThreads shut down."""

    main_window: "MainWindow | None" = None

    def event(self, event) -> bool:
        if event.type() == QEvent.Quit:
            window = self.main_window
            dashboard = getattr(window, "dashboard_page", None) if window is not None else None
            if dashboard is not None and dashboard._campaign_workers_are_running():
                window._defer_until_campaign_workers_stop("close")
                event.accept()
                return True
        return super().event(event)


class _CurrentPageStack(QStackedWidget):
    """QStackedWidget sizes itself off the largest page by default, even
    while a smaller page is the one showing. That would keep the login
    window pinned to the dashboard's footprint. Reporting only the
    current page's own size lets the window hug whichever page is visible.
    """

    def sizeHint(self) -> QSize:
        current = self.currentWidget()
        return current.sizeHint() if current is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        current = self.currentWidget()
        return current.minimumSizeHint() if current is not None else super().minimumSizeHint()


class MainWindow(QMainWindow):
    session_check_finished = Signal(bool, str)

    def _system_is_dark(self) -> bool:
        palette = QApplication.palette()
        return palette.window().color().lightness() < 150

    def __init__(self):
        super().__init__()
        self.state = AppState()
        self._dark_mode = self._system_is_dark()
        self._toasts = []
        self._pending_launch_target = 0
        self._last_login_username = ""
        self._browser_bootstrap_thread: QThread | None = None
        self._browser_bootstrap_worker: BrowserBootstrapWorker | None = None
        self._browser_bootstrap_timer: QTimer | None = None
        self._browser_bootstrap_running = False
        self._session_check_token_in_flight: str | None = None
        self.session_check_finished.connect(self._on_active_login_session_checked)
        self._session_check_timer = QTimer(self)
        self._session_check_timer.setInterval(30000)
        self._session_check_timer.timeout.connect(self._check_active_login_session)
        self._pending_app_transition: str | None = None
        self._pending_logout_reason = ""
        self._campaign_stop_timer = QTimer(self)
        self._campaign_stop_timer.setInterval(100)
        self._campaign_stop_timer.timeout.connect(self._complete_pending_app_transition)
        self._scale = _compute_layout_scale(QApplication.primaryScreen())
        self._text_scale = _compute_text_scale(QApplication.primaryScreen())
        self._centered_once = False
        self.setWindowTitle(APP_TITLE)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self._dashboard_window_size = QSize(_scaled_int(1120, self._scale), _scaled_int(760, self._scale))
        self._build_ui()

    def _build_ui(self) -> None:
        container = QWidget()
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.title_bar = TitleBar(self, self.close, scale=self._scale)
        self.title_bar.set_logout_handler(self.handle_logout)
        self.title_bar.sync_window_state()
        self.launch_loader = LaunchLoaderDialog(self, scale=self._scale)

        self.stack = _CurrentPageStack()
        self.login_page = LoginPage(self.handle_login, scale=self._scale)
        self.dashboard_page = DashboardPage(self.state, self.handle_logout, self.show_toast, scale=self._scale)
        self.stack.addWidget(self.login_page)
        self.stack.addWidget(self.dashboard_page)
        root.addWidget(self.title_bar)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(container)
        self._apply_styles()
        self._login_window_size = self._compute_login_window_size()
        self.show_login()

    def _compute_login_window_size(self) -> QSize:
        # The window itself should hug the login card (10px outside it on
        # every side), not float a small card inside a large empty window.
        login_size = self.login_page.sizeHint()
        title_bar_height = self.title_bar.sizeHint().height()
        return QSize(login_size.width(), login_size.height() + title_bar_height)

    def _update_theme_button(self) -> None:
        if not hasattr(self, "title_bar"):
            return
        label = "Dark" if self._dark_mode else "Light"
        icon = "☾" if self._dark_mode else "☀"
        self.title_bar.theme_badge.setText(f"{icon} {label}")
        self.title_bar.theme_badge.setToolTip(
            "Switch to light mode" if self._dark_mode else "Switch to dark mode"
        )

    def toggle_theme(self) -> None:
        self._dark_mode = not self._dark_mode
        self._apply_styles()
        self._update_theme_button()
        self.show_toast(
            f"Switched to {'dark' if self._dark_mode else 'light'} mode",
            "success",
        )

    def show_toast(self, message: str, kind: str = "info") -> None:
        if kind == "info":
            normalized = message.lower()
            if re.search(r"failed|failure|error|unable|cannot|invalid|missing|incorrect", normalized):
                kind = "error"
            elif re.search(r"success|saved|connected|ready|created|updated|copied|reset", normalized):
                kind = "success"
        toast = Toast(self, message, kind, scale=self._scale)
        self._toasts.append(toast)
        toast.destroyed.connect(lambda: self._remove_toast(toast))
        toast.adjustSize()
        self._position_toast(toast)
        toast.show()
        toast.raise_()

    def _position_toast(self, toast: QWidget) -> None:
        x = max(12, (self.width() - toast.width()) // 2)
        y = max(self.title_bar.height() + 12, self.height() - toast.height() - 24)
        toast.move(x, y)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        for toast in self._toasts:
            self._position_toast(toast)

    def _remove_toast(self, toast: QWidget) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)

    def show_launch_loader(self, title: str, subtitle: str) -> None:
        self.launch_loader.set_message(title, subtitle, status_prefix="Preparing")
        self.launch_loader.show()
        self.launch_loader.raise_()
        self.launch_loader.activateWindow()

    def show_bootstrap_loader(self, title: str, subtitle: str) -> None:
        # This is a visual progress overlay, not a modal dialog. Application
        # modality can leave the parent disabled after the overlay closes.
        self.launch_loader.setWindowModality(Qt.NonModal)
        self.launch_loader.setModal(False)
        self.launch_loader.set_busy(title, subtitle, status_prefix="Configuring")
        self.launch_loader.show()
        self.launch_loader.raise_()
        self.launch_loader.activateWindow()

    def hide_launch_loader(self) -> None:
        self.launch_loader.setWindowModality(Qt.NonModal)
        self.launch_loader.setModal(False)
        self.launch_loader.releaseKeyboard()
        self.launch_loader.releaseMouse()
        self.launch_loader.hide()
        self.launch_loader.close()
        self.setEnabled(True)
        self.activateWindow()

    def _start_windows_browser_bootstrap(self) -> None:
        if self._browser_bootstrap_running:
            return

        browser_cache_dir = _browser_cache_dir()
        self._browser_bootstrap_running = True
        self.show_bootstrap_loader(
            "Preparing browser and app dependencies",
            "Checking the local runtime before the workspace opens.",
        )
        self.launch_loader.set_message(
            "Downloading Chromium",
            "Starting the one-time Chromium CDN download • ETA calculating",
            status_prefix="Downloading",
        )
        self.launch_loader.set_progress(2, 100, status_prefix="Downloading")

        # Do not call _log_action here: it records to the remote activity API
        # synchronously and can block the GUI before the downloader starts.
        self.state.activity_log.append("Preparing browser dependencies after login")
        self.dashboard_page._refresh_activity()

        worker = BrowserBootstrapWorker(browser_cache_dir)
        thread = threading.Thread(
            target=worker.run,
            name="ezymailer-browser-bootstrap",
            daemon=True,
        )
        self._browser_bootstrap_thread = thread
        self._browser_bootstrap_worker = worker
        self._browser_bootstrap_timer = QTimer(self)
        self._browser_bootstrap_timer.setInterval(250)
        self._browser_bootstrap_timer.timeout.connect(self._poll_browser_bootstrap)
        self._browser_bootstrap_timer.start()
        # Give the loader one event-loop tick to paint before network I/O.
        QTimer.singleShot(500, thread.start)

    def _poll_browser_bootstrap(self) -> None:
        worker = self._browser_bootstrap_worker
        if worker is None:
            return
        with worker._state_lock:
            progress = worker.latest_progress
            result = worker.result
        if progress is not None:
            self._update_browser_bootstrap_message(*progress)
        if result is not None:
            if self._browser_bootstrap_timer is not None:
                self._browser_bootstrap_timer.stop()
                self._browser_bootstrap_timer.deleteLater()
                self._browser_bootstrap_timer = None
            self._finish_windows_browser_bootstrap(*result)

    def _update_browser_bootstrap_message(self, title: str, subtitle: str, value: int, total: int) -> None:
        if self.launch_loader.isVisible():
            self.launch_loader.set_message(title, subtitle, status_prefix="Configuring")
            self.launch_loader.set_progress(value, total, status_prefix="Configuring")
            if value >= total and title in {"Browser ready", "Dependencies already ready"}:
                # Close synchronously from the GUI timer that received the
                # ready state. A deferred callback can be overwritten by the
                # loader's animation timer and leave the ready screen open.
                self.hide_launch_loader()

    def _finish_windows_browser_bootstrap(self, success: bool, message: str) -> None:
        if not self._browser_bootstrap_running and self._browser_bootstrap_worker is None:
            return
        self._browser_bootstrap_running = False
        self._browser_bootstrap_worker = None
        self._browser_bootstrap_thread = None

        browser_binary = self._browser_binary()
        if success and browser_binary is not None:
            if self.launch_loader.isVisible():
                self.launch_loader.set_message(
                    "Additional files configured",
                    "The app finished preparing its browser runtime.",
                    status_prefix="Done",
                )
                self.launch_loader.set_progress(100, 100, status_prefix="Done")
            self.show_toast("Browser runtime ready", "success")
            QTimer.singleShot(100, self.hide_launch_loader)
            return

        self.hide_launch_loader()
        warning_message = message or "Unable to auto-configure the browser runtime."
        print(f"Browser runtime bootstrap failed: {warning_message}")
        self.show_toast("Browser runtime setup needs attention", "warning")
        QMessageBox.warning(
            self,
            "Browser runtime setup",
            "The app could not auto-configure the browser runtime on this device.\n\n"
            "The login screen is still available, but campaign browser automation may require the bundled Chromium runtime to finish downloading.",
        )

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            self.title_bar.sync_window_state()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._centered_once:
            self._centered_once = True
            QTimer.singleShot(0, self._center_window_on_screen)

    def _center_window_on_screen(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return

        geometry = screen.availableGeometry()
        x = geometry.x() + (geometry.width() - self.width()) // 2
        y = geometry.y() + (geometry.height() - self.height()) // 2
        self.move(x, y)

    def _apply_styles(self) -> None:
        self.setFont(QFont("Segoe UI", _scaled_int(9 if IS_WINDOWS else 10, self._text_scale)))
        style = """
            QMainWindow {
                background: #1e1e1e;
            }
            QWidget {
                color: #d4d4d4;
                font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif;
                font-size: 7.2pt;
            }
            QWidget#tabPage {
                background: #1e1e1e;
            }
            QScrollArea,
            QAbstractScrollArea,
            QScrollArea > QWidget,
            QScrollArea > QWidget > QWidget {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: #1e1e1e;
                width: 10px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #4b4b4b;
                min-height: 24px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: #5d5d5d;
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical {
                background: transparent;
                border: none;
            }
            QScrollBar:horizontal {
                background: #1e1e1e;
                height: 10px;
                margin: 0px;
            }
            QScrollBar::handle:horizontal {
                background: #4b4b4b;
                min-width: 24px;
                border-radius: 4px;
            }
            QScrollBar::handle:horizontal:hover {
                background: #5d5d5d;
            }
            QScrollBar::add-line:horizontal,
            QScrollBar::sub-line:horizontal,
            QScrollBar::add-page:horizontal,
            QScrollBar::sub-page:horizontal {
                background: transparent;
                border: none;
            }
            QMenu {
                background: #252526;
                color: #d4d4d4;
                border: 1px solid #4b4b4b;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 28px 6px 10px;
                border-radius: 3px;
            }
            QMenu::item:selected {
                background: #094771;
                color: #ffffff;
            }
            QMenu::item:disabled {
                color: #777777;
            }
            QMenu::separator {
                height: 1px;
                background: #3c3c3c;
                margin: 4px 0px;
            }
            QFrame#heroPanel,
            QFrame#loginCard,
            QFrame#topBar,
            QFrame#sidebar,
            QFrame#panelCard,
            QFrame#contentArea {
                background: #1e1e1e;
                border: 1px solid #333333;
                border-radius: 8px;
            }
            QFrame#sidebar {
                border-radius: 0px;
                border-left: none;
                border-top: none;
                border-bottom: none;
            }
            QFrame#contentArea {
                border-radius: 0px;
                border-right: none;
                border-top: none;
                border-bottom: none;
            }
            QFrame#panelCard {
                border-radius: 6px;
                background: #252526;
            }
            QFrame#loginShell {
                background: #252526;
                border: 1px solid #333333;
                border-radius: 10px;
            }
            QFrame#loginShell QLabel {
                font-size: 9pt;
            }
            QFrame#loginShell QLineEdit {
                font-size: 9.5pt;
            }
            QFrame#loginShell QPushButton {
                font-size: 9.5pt;
            }
            QFrame#topBar {
                background: #1f1f1f;
                border-radius: 0px;
                border-left: none;
                border-right: none;
                border-top: none;
                border-bottom: 1px solid #333333;
            }
            QFrame#heroPanel {
                background: #252526;
            }
            QFrame#loginCard {
                background: #252526;
            }
            QFrame#toast {
                background: #263244;
                border: 1px solid #64748b;
                border-radius: 6px;
            }
            QFrame#loaderCard {
                background: #252526;
                border: 1px solid #333333;
                border-radius: 12px;
            }
            QDialog#launchLoader {
                background: rgba(0, 0, 0, 0.32);
            }
            QFrame#toast[kind="info"] {
                background: #164e63;
                border: 1px solid #22d3ee;
            }
            QFrame#toast[kind="success"] {
                background: #14532d;
                border: 1px solid #22c55e;
            }
            QFrame#toast[kind="warning"] {
                background: #78350f;
                border: 1px solid #f59e0b;
            }
            QFrame#toast[kind="error"] {
                background: #7f1d1d;
                border: 1px solid #ef4444;
            }
            QFrame#toast[kind="info"] QLabel#toastIcon {
                color: #9cdcfe;
            }
            QFrame#toast[kind="success"] QLabel#toastIcon {
                color: #89d185;
            }
            QFrame#toast[kind="warning"] QLabel#toastIcon {
                color: #d7ba7d;
            }
            QFrame#toast[kind="error"] QLabel#toastIcon {
                color: #f48771;
            }
            QFrame#toast[kind="info"] QLabel#toastText {
                color: #d4d4d4;
            }
            QFrame#toast[kind="success"] QLabel#toastText {
                color: #89d185;
            }
            QFrame#toast[kind="warning"] QLabel#toastText {
                color: #d7ba7d;
            }
            QFrame#toast[kind="error"] QLabel#toastText {
                color: #f48771;
            }
            QLabel#heroBadge {
                color: #569cd6;
                font-size: 8pt;
                font-weight: 700;
                letter-spacing: 0.6px;
            }
            QLabel#loginAppName {
                color: #ffffff;
                font-size: 14pt;
                font-weight: 800;
            }
            QLabel#loginKicker {
                color: #569cd6;
                font-size: 8pt;
                font-weight: 700;
            }
            QLabel#heroTitle {
                color: #ffffff;
                font-size: 18pt;
                font-weight: 800;
            }
            QLabel#heroSubtitle,
            QLabel#heroPoints,
            QLabel#heroFooter,
            QLabel#loginSubtitle,
            QLabel#loginHint,
            QLabel#sectionSubtitle,
            QLabel#sectionHint,
            QLabel#placeholderText,
            QLabel#brandSubtitle {
                color: #94a3b8;
            }
            QLabel#loginTitle {
                color: #ffffff;
                font-size: 16pt;
                font-weight: 800;
            }
            QLabel#loaderTitle {
                color: #ffffff;
                font-size: 12pt;
                font-weight: 800;
            }
            QLabel#loaderSubtitle,
            QLabel#loaderStatus {
                color: #9e9e9e;
            }
            QLabel#loginError {
                color: #fda4af;
                min-height: 18px;
            }
            QLabel#brandTitle {
                color: #ffffff;
                font-size: 10pt;
                font-weight: 800;
            }
            QLabel#versionBadge {
                background: #007acc;
                color: white;
                border-radius: 4px;
                padding: 1px 6px;
                font-size: 7pt;
                font-weight: 700;
            }
            QLabel#statusBadge {
                background: #1e4620;
                color: #89d185;
                border: 1px solid #2d5e34;
                border-radius: 4px;
                padding: 3px 7px;
                font-weight: 700;
            }
            QPushButton#themeButton {
                background: #3c3c3c;
                color: #f8fafc;
                border: 1px solid #5b6470;
                border-radius: 4px;
                padding: 3px 8px;
                font-weight: 800;
            }
            QPushButton#themeButton:hover {
                background: #505a66;
            }
            QLabel#sectionTitle {
                color: #ffffff;
                font-size: 10pt;
                font-weight: 800;
            }
            QLabel#fieldLabel {
                color: #c8c8c8;
                min-width: 100px;
            }
            QLabel#windowPill {
                background: #3c3c3c;
                color: #ffffff;
                border: 1px solid #4b4b4b;
                border-radius: 4px;
                padding: 3px 8px;
                font-weight: 700;
                max-width: 110px;
            }
            QLabel#toastIcon {
                color: #9cdcfe;
                font-weight: 900;
            }
            QLabel#toastText {
                color: #d4d4d4;
            }
            QLineEdit,
            QTextEdit,
            QSpinBox,
            QDoubleSpinBox,
            QComboBox,
            QTableWidget {
                background: #1e1e1e;
                color: #d4d4d4;
                border: 1px solid #3c3c3c;
                border-radius: 4px;
                padding: 5px 8px;
            }
            QLineEdit:focus,
            QTextEdit:focus,
            QSpinBox:focus,
            QDoubleSpinBox:focus,
            QComboBox:focus {
                border: 1px solid #007acc;
            }
            QSpinBox {
                min-height: 18px;
            }
            QTableWidget {
                gridline-color: #333333;
                selection-background-color: #094771;
            }
            QHeaderView::section {
                background: #2d2d30;
                color: #d4d4d4;
                border: none;
                padding: 6px 8px;
                font-weight: 700;
            }
            QListWidget {
                background: #1e1e1e;
                border: 1px solid #333333;
                border-radius: 4px;
                padding: 3px;
                color: #d4d4d4;
            }
            QListWidget::item {
                padding: 5px 7px;
                margin: 1px;
                border-radius: 4px;
            }
            QListWidget::item:selected {
                background: #094771;
            }
            QTabWidget::pane {
                border: none;
                background: transparent;
            }
            QTabBar::tab {
                background: #2d2d30;
                color: #d4d4d4;
                padding: 7px 10px;
                margin-right: 6px;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
                min-width: 96px;
            }
            QTabBar::tab:selected {
                background: #007acc;
                color: white;
            }
            QPushButton {
                border: none;
                border-radius: 4px;
                padding: 6px 10px;
                font-weight: 700;
            }
            QPushButton#macTrafficLightButton {
                background: transparent;
                border: none;
                padding: 0px;
                margin: 0px;
            }
            QPushButton#macTrafficLightButton:pressed {
                transform: none;
            }
            QPushButton#primaryButton,
            QPushButton#blastButton {
                background: #0e639c;
                color: white;
            }
            QPushButton#secondaryButton {
                background: #3c3c3c;
                color: #d4d4d4;
            }
            QPushButton#warningButton {
                background: #4d3d1f;
                color: #d7ba7d;
            }
            QPushButton#dangerButton {
                background: #5a1d1d;
                color: #f48771;
            }
            QPushButton#closeButton {
                background: #5a1d1d;
                color: #ffffff;
                border: 1px solid #733838;
                border-radius: 4px;
                padding: 0px;
                font-weight: 900;
            }
            QPushButton#closeButton:hover {
                background: #c43c3c;
                color: white;
            }
            QPushButton#windowControlButton {
                background: #3c3c3c;
                color: #d4d4d4;
                border: 1px solid #4b4b4b;
                border-radius: 4px;
                padding: 0px;
                font-weight: 800;
            }
            QPushButton#windowControlButton:hover {
                background: #505050;
                color: white;
            }
            QPushButton:checked {
                background: #007acc;
                color: white;
            }
            QPushButton:pressed {
                transform: translateY(1px);
            }
            QProgressBar {
                background: #1e1e1e;
                border: 1px solid #3c3c3c;
                border-radius: 4px;
                text-align: center;
                color: #d4d4d4;
                height: 20px;
            }
            QProgressBar::chunk {
                background: #007acc;
                border-radius: 4px;
            }
            QLabel#miniStatLabel {
                color: #9e9e9e;
                font-size: 8pt;
                text-transform: uppercase;
            }
            QLabel#countValue {
                color: #ffffff;
                font-size: 13pt;
                font-weight: 800;
            }
            QFrame#miniStat {
                background: #252526;
                border: 1px solid #333333;
                border-radius: 4px;
            }
            QFrame#sessionRow {
                background: #252526;
                border: 1px solid #333333;
                border-radius: 4px;
            }
            QLabel#sessionDot {
                color: #569cd6;
                font-size: 8pt;
            }
            QLabel#sessionTitleSmall {
                color: #ffffff;
                font-weight: 700;
                font-size: 8.5pt;
            }
            QLabel#sessionState {
                color: #9e9e9e;
                font-size: 7.5pt;
            }
            QPushButton#sessionAction {
                background: #0e639c;
                color: white;
                padding: 2px 6px;
                border-radius: 4px;
                min-height: 18px;
                font-size: 7.5pt;
            }
            QTextEdit#activityList,
            QTextEdit#bodyEditor,
            QTextEdit#htmlEditor,
            QPlainTextEdit#bodyEditor {
                background: #1e1e1e;
                border: 1px solid #3c3c3c;
                border-radius: 4px;
                color: #d4d4d4;
                font-family: Consolas, "Cascadia Code", "Courier New", monospace;
            }
            QFrame#panelCard QWidget QLabel#sectionHint {
                color: #9e9e9e;
            }
            QFrame#dialogCard {
                background: #252526;
                border: 1px solid #333333;
                border-radius: 4px;
            }
            QFrame#confirmCard {
                background: #252526;
                border: 1px solid #333333;
                border-radius: 4px;
            }
            QDialog#outputDialog {
                background: #1e1e1e;
            }
            QDialog#previewDialog {
                background: rgba(18, 18, 18, 0.96);
            }
            QDialog#confirmDialog {
                background: rgba(0, 0, 0, 0.28);
            }
            QLabel#confirmTitle {
                color: #ffffff;
                font-size: 11pt;
                font-weight: 800;
            }
            QLabel#confirmText {
                color: #d4d4d4;
            }
            QDialog#outputDialog QLabel,
            QDialog#outputDialog QRadioButton {
                color: #d4d4d4;
            }
            QDialog#outputDialog QDialogButtonBox {
                spacing: 8px;
            }
            QFrame#previewCard {
                background: #1e1e1e;
                border: 1px solid #333333;
                border-radius: 8px;
            }
            QDialog#previewDialog QPushButton#secondaryButton {
                background: #2d2d30;
                color: #d4d4d4;
                padding: 5px 10px;
                min-width: 54px;
            }
            QDialog#previewDialog QPushButton#secondaryButton:hover {
                background: #3e3e42;
                color: white;
            }
            QLabel#previewMeta {
                color: #9e9e9e;
            }
            QTextEdit#sourceEditor {
                background: #0f172a;
                color: #cbd5e1;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 10px;
                font-family: Consolas, "Cascadia Code", "Courier New", monospace;
                font-size: 8.5pt;
            }
            """
        import re

        def scale_font(match) -> str:
            value = float(match.group(1))
            return f"font-size: {value * self._text_scale:.1f}pt;"

        style = re.sub(r"font-size:\s*([0-9]+(?:\.[0-9]+)?)pt;", scale_font, style)
        style = style.replace("min-width: 96px;", f"min-width: {_scaled_int(96, self._scale)}px;")
        style = style.replace("width: 10px;", f"width: {_scaled_int(10, self._scale)}px;")
        style = style.replace("height: 10px;", f"height: {_scaled_int(10, self._scale)}px;")
        if not self._dark_mode:
            light_colors = {
                "#1e1e1e": "#f4f7fb",
                "#1f1f1f": "#ffffff",
                "#252526": "#ffffff",
                "#333333": "#d7dee8",
                "#3c3c3c": "#e7edf4",
                "#4b4b4b": "#b8c4d1",
                "#5d5d5d": "#94a3b8",
                "#2d2d30": "#eef2f7",
                "#d4d4d4": "#1f2937",
                "#c8c8c8": "#334155",
                "#94a3b8": "#64748b",
                "#9e9e9e": "#64748b",
                "#111827": "#ffffff",
                "#0f172a": "#f8fafc",
                "#cbd5e1": "#334155",
                "#094771": "#bfdbfe",
                "#202020": "#ffffff",
            }
            for dark_color, light_color in light_colors.items():
                style = style.replace(dark_color, light_color)
            style += """
                QMainWindow, QWidget#tabPage, QDialog#outputDialog { background: #f4f7fb; }
                QDialog#confirmDialog { background: rgba(15, 23, 42, 0.22); }
                QMessageBox { background: #ffffff; color: #0f172a; }
                QFrame#topBar, QFrame#sidebar, QFrame#contentArea { background: #ffffff; }
                QFrame#panelCard, QFrame#heroPanel, QFrame#loginCard, QFrame#loginShell,
                QFrame#dialogCard, QFrame#confirmCard, QFrame#loaderCard { background: #ffffff; }
                QLabel#brandTitle, QLabel#heroTitle, QLabel#loginTitle, QLabel#sectionTitle,
                QLabel#loaderTitle, QLabel#confirmTitle, QLabel#loginAppName { color: #0f172a; }
                QLabel#windowPill {
                    background: #e7edf4;
                    color: #334155;
                    border-color: #b8c4d1;
                }
                QDialog#confirmDialog QLabel, QMessageBox QLabel,
                QDialog#confirmDialog QRadioButton, QMessageBox QRadioButton { color: #0f172a; }
                QDialog#confirmDialog QDialogButtonBox QPushButton,
                QMessageBox QPushButton {
                    background: #e7edf4;
                    color: #1f2937;
                    border: 1px solid #cbd5e1;
                    border-radius: 4px;
                    padding: 6px 14px;
                    min-width: 72px;
                }
                QDialog#confirmDialog QDialogButtonBox QPushButton:hover,
                QMessageBox QPushButton:hover { background: #dbe5ef; color: #0f172a; }
                QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTableWidget, QListWidget,
                QTextEdit#activityList, QTextEdit#bodyEditor, QTextEdit#htmlEditor, QPlainTextEdit#bodyEditor {
                    background: #ffffff;
                    color: #1f2937;
                    border-color: #cbd5e1;
                }
                QHeaderView::section, QTabBar::tab { background: #eef2f7; color: #334155; }
                QMenu {
                    background: #ffffff;
                    color: #1f2937;
                    border: 1px solid #cbd5e1;
                }
                QMenu::item { color: #1f2937; }
                QMenu::item:selected { background: #dbeafe; color: #0f172a; }
                QMenu::item:disabled { color: #94a3b8; }
                QMenu::separator { background: #e2e8f0; }
                QPushButton#secondaryButton, QPushButton#themeButton,
                QPushButton#windowControlButton { background: #e7edf4; color: #1f2937; }
                QPushButton#secondaryButton:hover, QPushButton#themeButton:hover,
                QPushButton#windowControlButton:hover { background: #dbe5ef; color: #0f172a; }
                QFrame#toast[kind="info"] { background: #dbeafe; border: 1px solid #3b82f6; }
                QFrame#toast[kind="success"] { background: #dcfce7; border: 1px solid #22c55e; }
                QFrame#toast[kind="warning"] { background: #fef3c7; border: 1px solid #f59e0b; }
                QFrame#toast[kind="error"] { background: #fee2e2; border: 1px solid #ef4444; }
                QFrame#toast QLabel#toastText { color: #1f2937; }
                QFrame#toast[kind="info"] QLabel#toastIcon { color: #1d4ed8; }
                QFrame#toast[kind="success"] QLabel#toastIcon { color: #15803d; }
                QFrame#toast[kind="warning"] QLabel#toastIcon { color: #b45309; }
                QFrame#toast[kind="error"] QLabel#toastIcon { color: #b91c1c; }
            """
        self.setStyleSheet(style)

    def show_login(self) -> None:
        self.hide_launch_loader()
        self.title_bar.set_state("", False)
        self.stack.setCurrentWidget(self.login_page)
        self._resize_window_for_page(self._login_window_size)

    def show_dashboard(self) -> None:
        self.hide_launch_loader()
        self.title_bar.set_state(self.state.username, self.state.logged_in)
        self.dashboard_page.refresh()
        self.stack.setCurrentWidget(self.dashboard_page)
        self._resize_window_for_page(self._dashboard_window_size)

    def _resize_window_for_page(self, size: QSize) -> None:
        if self.isMaximized():
            return
        if self.size() == size:
            return
        self.resize(size)
        if self._centered_once:
            self._center_window_on_screen()

    def handle_login(self, username: str, auth_token: str = "", role: str = "", reset_workspace: bool = False) -> None:
        previous_username = self._last_login_username.strip()
        should_reset_workspace = bool(reset_workspace or (previous_username and previous_username != username))
        self.state.username = username
        self.state.role = role
        self.state.logged_in = True
        self.state.auth_token = auth_token
        self._last_login_username = username
        self.title_bar.set_state(self.state.username, self.state.logged_in)
        self.show_dashboard()
        try:
            if should_reset_workspace:
                self.dashboard_page._reset_campaign_form_state(confirm=False)
            self.dashboard_page.load_user_workspace()
        except Exception as exc:
            self.dashboard_page._log_action(f"Workspace load failed after login: {exc}")
            self.show_toast("Signed in, but workspace reload had an issue", "warning")
        self.dashboard_page._log_action("User authenticated")
        self.show_toast("Signed in successfully", "success")
        self._session_check_timer.start()
        QTimer.singleShot(150, self._start_windows_browser_bootstrap)

    def _check_active_login_session(self) -> None:
        if not self.state.logged_in or not self.state.auth_token:
            return
        if self._session_check_token_in_flight is not None:
            return

        auth_token = self.state.auth_token
        self._session_check_token_in_flight = auth_token

        def check_session() -> None:
            invalid_session = False
            try:
                api_get_settings(auth_token, timeout=3.0)
            except urllib.error.HTTPError as exc:
                invalid_session = exc.code in {401, 403}
            except Exception:
                pass
            self.session_check_finished.emit(invalid_session, auth_token)

        threading.Thread(
            target=check_session,
            name="ezymailer-session-check",
            daemon=True,
        ).start()

    def _on_active_login_session_checked(self, invalid_session: bool, auth_token: str) -> None:
        if self._session_check_token_in_flight == auth_token:
            self._session_check_token_in_flight = None
        if invalid_session and self.state.logged_in and self.state.auth_token == auth_token:
            self._perform_logout(confirm=False, reason="This account was signed in on another device.")

    def _defer_until_campaign_workers_stop(self, transition: str, reason: str = "") -> None:
        self._pending_app_transition = transition
        self._pending_logout_reason = reason
        self._session_check_timer.stop()
        self.dashboard_page._request_campaign_workers_stop()
        self.show_launch_loader(
            "Stopping campaign safely",
            "Waiting for active sending tabs to finish before closing.",
        )
        if not self._campaign_stop_timer.isActive():
            self._campaign_stop_timer.start()

    def _complete_pending_app_transition(self) -> None:
        if self.dashboard_page._campaign_workers_are_running():
            return
        self._campaign_stop_timer.stop()
        transition = self._pending_app_transition
        reason = self._pending_logout_reason
        self._pending_app_transition = None
        self._pending_logout_reason = ""
        if transition == "close":
            self.close()
        elif transition == "logout":
            self._perform_logout(confirm=False, reason=reason)

    def _perform_logout(self, *, confirm: bool, reason: str = "") -> None:
        if confirm and self.state.logged_in and self.state.username:
            reply = QMessageBox.question(
                self,
                "Confirm Logout",
                f"Log out user {self.state.username}?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        if self.dashboard_page._campaign_workers_are_running():
            self._defer_until_campaign_workers_stop("logout", reason)
            return
        self._session_check_timer.stop()
        self._session_check_token_in_flight = None
        self._last_login_username = self.state.username
        if self.state.logged_in and self.state.username:
            self.dashboard_page._log_action("User signed out")
        self.hide_launch_loader()
        try:
            self.dashboard_page._handle_campaign_cancel()
            self.dashboard_page._persist_sending_settings_state()
        except Exception:
            pass
        self.state = AppState()
        self.dashboard_page.state = self.state
        self.dashboard_page.refresh()
        self.login_page.username_input.clear()
        self.login_page.password_input.clear()
        self.login_page.error_label.setText("")
        self.show_login()
        self.show_toast(reason or "Logged out", "warning")

    def handle_logout(self) -> None:
        self._perform_logout(confirm=True)

    def closeEvent(self, event) -> None:
        dashboard = getattr(self, "dashboard_page", None)
        if dashboard is not None and dashboard._campaign_workers_are_running():
            self._defer_until_campaign_workers_stop("close")
            event.ignore()
            return
        try:
            if hasattr(self, "dashboard_page"):
                self.dashboard_page._request_campaign_workers_stop()
                self.dashboard_page._persist_subject_body_state()
                self.dashboard_page._persist_attachment_state()
                self.dashboard_page._persist_sending_settings_state()
        except Exception:
            pass
        super().closeEvent(event)


def main() -> int:
    _redirect_process_temp_dir()
    _keep_app_fully_active()
    try:
        ensure_api_server()
    except Exception as exc:
        print(f"Local login API failed to start: {exc}")

    app = EzyMailerApplication(sys.argv)
    dialog_centerer = _DialogCenterer(app)
    app.installEventFilter(dialog_centerer)
    window = MainWindow()
    app.main_window = window
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
