# =====================================================================
#  unclonedtray.py  --  UnclonedTray-Py  v0.2.3
#  v0.2.3: the copy that brings the tray back after an installer closed it
#          is started through Task Scheduler (task "<name>-Respawn"), not
#          as a child process: on 2 Dec 2026 a Claude update stopped the
#          tray and its child copy together and nothing came back; the
#          child process stays as the fallback if the task cannot be made
#  v0.2.2: example break_reminder.py ships in python\modules\ (off until
#          ticked), modules\README.txt says how to add one; Modules menu
#          item "How to add a module" opens MODULES.md
#  v0.2.1: tray menu "Modules" submenu replaces "Modules folder": every
#          module with a check mark (click = enable/disable), files that
#          did not load greyed out with the reason, "Open modules folder"
#  v0.2.0: plugin API 1 - third-party modules are .py files in
#          python\modules\ (see python\MODULES.md), found at start, off
#          until the user enables them; module timers and Raw Input go
#          through the host, every module callback is guarded (5 errors
#          in a session disable the module, the rest keeps running);
#          optional daily update check against GitHub Releases for the
#          host and for modules that name their repo (off by default)
#  v0.1.12: "Report a bug" no longer depends on the mail draft (a PC whose
#          mailto: handler is a browser without a mail service shows
#          nothing): the report text goes to the clipboard and a message
#          says where to send it; the draft is still attempted
#  v0.1.11: menu item "Report a bug" - opens a mail draft to CONTACT with
#          the versions and the last log lines, and Explorer with the
#          log selected (a mailto: link cannot attach a file); contact
#          address and log path in About
#  v0.1.10: an installer that closes the tray (WM_QUERYENDSESSION lparam=0x1)
#          no longer leaves it dead: the tray starts a detached copy of
#          itself that waits RESPAWN_DELAY_S and then starts normally, and
#          exits cleanly instead of being killed as hung; the Restart
#          Manager registration of v0.1.9 alone did not bring it back
#  v0.1.9: registers with Restart Manager (RegisterApplicationRestart): an
#          installer that closes the tray (WM_QUERYENDSESSION lparam=0x1)
#          can start it again; before, it stayed off until the next logon
#  v0.1.8: KeyLock 0.2.5 - Caps Lock is also switched off with Shift: with
#          the Windows option "turn off Caps Lock with the SHIFT key" a
#          Caps press only switches it ON, so Always Off never worked;
#          the method that worked is remembered
#  v0.1.7: KeyLock 0.2.4 - after its own corrective key press KeyLock waits
#          SETTLE_MS and ignores the raw events of that press; re-reading
#          at once returned the stale pre-press state and flipped the key
#          again, leaving it in a random position
#  v0.1.6: KeyLock 0.2.3 - 1 s poll re-asserts Always On/Off even when a
#          toggle changed without a physical lock-key press (KVM, injected
#          input, resume); every toggle change, raw lock-key event and
#          forced correction goes to the run log
#  v0.1.5: renamed untray.py/.ico/.log -> unclonedtray.* ("un" read as "uninstall")
#  v0.1.4: run log untray.log next to the INI - start/exit, session end,
#          swallowed wndproc errors, uncaught exceptions, native crashes
#          (faulthandler); so a vanished process leaves a trace
#  v0.1.3: KeyLock (ex-NumLock) 0.2.2 - mode chosen in the menu is applied
#          after the menu closes; menu title "KeyLock" (INI section stays
#          [NumLock] for AHK compatibility)
#  v0.1.1: custom tray icon (untray.ico via LoadImageW, system fallback)
#
#  Python port of UnclonedTray for machines where AutoHotkey is not
#  available (e.g. the interpreter got quarantined by a corporate EDR).
#
#  Design constraints, in order:
#    - pure standard library + ctypes: no pip installs, no compiled
#      binaries, nothing for an EDR to flag except python.exe itself;
#    - NO keyboard hook: lock-key enforcement listens to Raw Input
#      (WM_INPUT) notifications and re-asserts the toggle state right
#      after the key is touched. Registration-based, not interception;
#    - KeepAwake uses SetThreadExecutionState: no synthetic input;
#    - DownloadsSorter moves via MoveFileExW WITHOUT
#      MOVEFILE_REPLACE_EXISTING: the OS itself refuses to overwrite,
#      existence test and move are the same syscall (no TOCTOU window);
#    - shares UnclonedTray.ini with the AutoHotkey host (same sections,
#      same keys), so a machine can switch implementations freely.
#
#  Run with pythonw.exe for a windowless tray process.
#  Part of the Uncloned Math toolset -- https://uncloned.work
# =====================================================================

import ctypes
import os
import sys
import subprocess
import time
import winreg
import configparser
import atexit
import faulthandler
import traceback
import urllib.parse
import urllib.request
import urllib.error
import importlib.util
import json
import re
import threading
from ctypes import wintypes

APP_NAME = "UnclonedTray-Py"
VERSION  = "0.2.3"
CONTACT  = "constr+tray@gmail.com"     # bug reports and feedback

API_VERSION     = 1                    # plugin API; a module must declare the same
MODULES_DIR     = "modules"            # third-party modules, next to this script
HOST_REPO       = "constarik/uncloned-tray"
HOST_TAG_PREFIX = "py-v"               # release tags of this implementation
MAX_MODULE_ERRORS = 5                  # per session, then the module is disabled

user32   = ctypes.WinDLL("user32",   use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32  = ctypes.WinDLL("shell32",  use_last_error=True)

# ----------------------------- win32 ---------------------------------

WM_DESTROY   = 0x0002
WM_COMMAND   = 0x0111
WM_TIMER     = 0x0113
WM_INPUT     = 0x00FF
WM_APP       = 0x8000
WM_TRAY      = WM_APP + 1
WM_UPDATES   = WM_APP + 2              # update check finished (posted by its thread)
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_INFO = 0x1

MF_STRING, MF_CHECKED, MF_POPUP, MF_SEPARATOR = 0x0, 0x8, 0x10, 0x800
MF_GRAYED = 0x1
TPM_RETURNCMD, TPM_RIGHTBUTTON = 0x100, 0x2
IDI_APPLICATION = 32512
IMAGE_ICON      = 1
LR_LOADFROMFILE = 0x10
LR_DEFAULTSIZE  = 0x40

VK = {"Num": 0x90, "Caps": 0x14, "Scroll": 0x91}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2

RIDEV_INPUTSINK   = 0x100
RID_INPUT         = 0x10000003
RIM_TYPEKEYBOARD  = 1

ES_CONTINUOUS       = 0x80000000
ES_SYSTEM_REQUIRED  = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

TIMER_CLOSE   = 5                      # host timers; module timers start at
TIMER_UPDATES = 6                      # MODULE_TIMER_BASE, allocated by the host
MODULE_TIMER_BASE = 100
UPDATE_FIRST_MS   = 60_000             # first check a minute after start
UPDATE_TICK_MS    = 600_000            # then look every 10 min whether a day passed
UPDATE_INTERVAL_S = 86_400
UPDATE_TIMEOUT_S  = 15
POLL_INTERVAL_MS = 1000
SETTLE_MS = 500
APPLY_DELAY_MS = 150
SORT_INTERVAL_MS = 30000
ENFORCE_DELAY_MS = 30

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)

class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", ctypes.c_wchar * 128),
                ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", ctypes.c_wchar * 256), ("uVersion", wintypes.UINT),
                ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", wintypes.DWORD)]

class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]

class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]

class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wintypes.USHORT), ("Flags", wintypes.USHORT),
                ("Reserved", wintypes.USHORT), ("VKey", wintypes.USHORT),
                ("Message", wintypes.UINT), ("ExtraInformation", wintypes.ULONG)]

class RAWINPUT(ctypes.Structure):
    # keyboard-only: we register usage page 1 / usage 6 exclusively,
    # so the data member is always RAWKEYBOARD.
    _fields_ = [("header", RAWINPUTHEADER), ("keyboard", RAWKEYBOARD)]

# Explicit prototypes: on 64-bit Python default int coercion truncates
# handles, so every handle-bearing call gets argtypes/restype up front.
user32.CreateWindowExW.restype  = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
    wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, ctypes.c_void_p, wintypes.HINSTANCE, ctypes.c_void_p]
user32.DefWindowProcW.restype   = ctypes.c_longlong
user32.DefWindowProcW.argtypes  = [wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM]
user32.RegisterClassW.argtypes  = [ctypes.POINTER(WNDCLASSW)]
user32.LoadIconW.restype        = wintypes.HICON
user32.LoadIconW.argtypes       = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadImageW.restype       = wintypes.HANDLE
user32.LoadImageW.argtypes      = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.CreatePopupMenu.restype  = ctypes.c_size_t
user32.AppendMenuW.argtypes     = [ctypes.c_size_t, wintypes.UINT,
                                   ctypes.c_size_t, wintypes.LPCWSTR]
user32.DestroyMenu.argtypes     = [ctypes.c_size_t]
user32.TrackPopupMenu.restype   = ctypes.c_int
user32.TrackPopupMenu.argtypes  = [ctypes.c_size_t, wintypes.UINT, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
user32.SetTimer.restype         = ctypes.c_size_t
user32.SetTimer.argtypes        = [wintypes.HWND, ctypes.c_size_t,
                                   wintypes.UINT, ctypes.c_void_p]
user32.KillTimer.argtypes       = [wintypes.HWND, ctypes.c_size_t]
user32.PostMessageW.argtypes    = [wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM]
user32.GetKeyState.restype      = ctypes.c_short
user32.GetRawInputData.restype  = wintypes.UINT
user32.GetRawInputData.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT), wintypes.UINT]
kernel32.GetModuleHandleW.restype   = wintypes.HMODULE
kernel32.MoveFileExW.argtypes       = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
kernel32.GetFileAttributesW.restype = wintypes.DWORD
kernel32.CreateMutexW.restype       = wintypes.HANDLE
kernel32.RegisterApplicationRestart.restype  = ctypes.c_long        # HRESULT
kernel32.RegisterApplicationRestart.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
shell32.Shell_NotifyIconW.argtypes  = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
user32.GetForegroundWindow.restype       = wintypes.HWND
user32.GetWindowThreadProcessId.restype   = wintypes.DWORD
user32.GetWindowThreadProcessId.argtypes  = [wintypes.HWND, ctypes.c_void_p]
user32.AttachThreadInput.argtypes        = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.FindWindowW.restype  = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.MapVirtualKeyW.argtypes           = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype            = wintypes.UINT
kernel32.GetCurrentThreadId.restype      = wintypes.DWORD
user32.OpenClipboard.argtypes     = [wintypes.HWND]
user32.SetClipboardData.restype   = wintypes.HANDLE
user32.SetClipboardData.argtypes  = [wintypes.UINT, wintypes.HANDLE]
kernel32.GlobalAlloc.restype      = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes     = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalLock.restype       = ctypes.c_void_p
kernel32.GlobalLock.argtypes      = [wintypes.HANDLE]
kernel32.GlobalUnlock.argtypes    = [wintypes.HANDLE]
kernel32.GlobalFree.argtypes      = [wintypes.HANDLE]


# ----------------------------- config --------------------------------

class Config:
    """Same file, same sections, same keys as the AutoHotkey host.
    AHK's IniWrite produces UTF-16 LE with BOM; we detect the BOM and
    keep whatever encoding the file already has."""

    def __init__(self, path):
        self.path = path
        self.encoding = "utf-8"
        self.cp = configparser.ConfigParser(interpolation=None)
        if os.path.exists(path):
            with open(path, "rb") as f:
                if f.read(2) in (b"\xff\xfe", b"\xfe\xff"):
                    self.encoding = "utf-16"
            try:
                self.cp.read(path, encoding=self.encoding)
            except (configparser.Error, UnicodeError):
                pass                       # unreadable INI == empty INI

    def get_bool(self, section, key, default):
        try:
            return self.cp.getboolean(section, key)
        except (configparser.Error, ValueError):
            return default

    def get_str(self, section, key, default):
        return self.cp.get(section, key, fallback=default)

    def set_val(self, section, key, value):
        if not self.cp.has_section(section):
            self.cp.add_section(section)
        if isinstance(value, bool):
            value = "1" if value else "0"
        self.cp.set(section, key, str(value))
        try:
            with open(self.path, "w", encoding=self.encoding) as f:
                self.cp.write(f)
        except OSError:
            pass                           # read-only location: run un-persisted


# ----------------------------- plugins -------------------------------

class Plugin:
    """Base class of every module, built-in or third-party (python\\MODULES.md).

    A module declares who it is (class attributes) and overrides the hooks
    it needs. It never touches the tray, the window or timers directly:
    the host owns them and calls the module, catching whatever it raises."""

    Name, Version = "?", "?"      # Name = INI section; unique across modules
    Title      = None             # menu/UI caption; defaults to Name
    Author     = ""
    Repo       = ""               # "owner/repo" on GitHub: update check (third-party)
    TagPrefix  = "v"              # release tags of that repo: <prefix><version>
    ApiVersion = API_VERSION      # must equal the host's API_VERSION to load
    RawKeys    = ()               # virtual-key codes whose Raw Input it wants

    @property
    def caption(self):
        return self.Title or self.Name

    def __init__(self, host):
        self.host = host
        self.cfg = host.cfg
        self.enabled = True
        self.builtin = True       # set by the host
        self.source = ""          # file of a third-party module
        self.errors = 0           # guarded-callback failures this session

    # --- hooks ----------------------------------------------------------
    def init(self): pass                          # enabled: start working
    def shutdown(self): pass                      # disabled or exit: release
    def build_menu(self, menu): pass              # fill own submenu (host.add_*)
    def status(self): return ""                   # one line for About
    def on_raw_key(self, vkey, flags, hdev): pass # a key from RawKeys was touched

    # --- host services ------------------------------------------------------
    def notify(self, text):
        self.host.balloon(self.caption, text)

    def log(self, text):
        log("%s: %s" % (self.caption, text))

    def set_timer(self, name, ms, fn, once=False):
        """Call fn every ms (once=True: a single time). Re-arming the same
        name restarts it. All timers of a module stop when it is disabled."""
        self.host.set_timer(self, name, ms, fn, once)

    def kill_timer(self, name):
        self.host.kill_timer(self, name)


class NumLockPlugin(Plugin):
    Name, Version = "NumLock", "0.2.6"     # Name = INI section (shared with AHK)
    Title = "KeyLock"
    RawKeys = (VK["Num"], VK["Caps"], VK["Scroll"])

    MODES    = ["Always On", "Always Off", "On", "Off", "Normal"]
    KEYS     = ["Num", "Caps", "Scroll"]
    LABEL    = {"Num": "Num Lock", "Caps": "Caps Lock", "Scroll": "Scroll Lock"}
    DEFAULTS = {"Num": "Always On", "Caps": "Always Off", "Scroll": "Normal"}

    def init(self):
        self.current = {}
        self.last = {}             # last seen toggle state per key
        self.fails = {}            # consecutive corrections that did not stick
        self.off_with_shift = False  # Caps goes off with Shift (learned)
        self.method = "key"
        self.own_input_until = 0.0 # our own injected presses are not logged
        for key in self.KEYS:
            mode = self.cfg.get_str(self.Name, key, self.DEFAULTS[key])
            if mode not in self.MODES:          # guard against hand-edited INI
                mode = self.DEFAULTS[key]
            self.current[key] = mode
            self.apply(key)
        self.set_timer("poll", POLL_INTERVAL_MS, lambda: self.poll("poll"))

    def _fg(self):
        me  = kernel32.GetCurrentThreadId()
        fg  = user32.GetForegroundWindow()
        tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        return me, fg, tid

    def read_states(self):
        # GetKeyState reflects the CALLING thread's input state, which goes
        # stale in a background tray process. Attach to the foreground
        # thread (or, when that is ourselves or refuses the attach, to the
        # taskbar thread) and read all three toggle bits under one attach.
        me, fg, tid = self._fg()
        cands = []
        if tid and tid != me:
            cands.append(tid)
        tray = user32.FindWindowW("Shell_TrayWnd", None)
        ttid = user32.GetWindowThreadProcessId(tray, None) if tray else 0
        if ttid and ttid != me and ttid not in cands:
            cands.append(ttid)
        attached = 0
        for t in cands:
            if user32.AttachThreadInput(me, t, True):
                attached = t
                break
        try:
            return {k: bool(user32.GetKeyState(VK[k]) & 1) for k in self.KEYS}
        finally:
            if attached:
                user32.AttachThreadInput(me, attached, False)

    def is_on(self, key):
        return self.read_states()[key]

    def fg_title(self):
        fg = user32.GetForegroundWindow()
        if not fg:
            return "-"
        buf = ctypes.create_unicode_buffer(80)
        user32.GetWindowTextW(fg, buf, 80)
        return buf.value or "-"

    def press(self, key, shift=False):
        vk   = 0xA0 if shift else VK[key]            # VK_LSHIFT
        scan = user32.MapVirtualKeyW(vk, 0)          # real scan code per key
        self.method = "Shift" if shift else "key"
        ext  = KEYEVENTF_EXTENDEDKEY if key == "Num" else 0
        # the foreground thread needs time to process our press before its
        # toggle bit is current; until then neither re-read nor react
        self.own_input_until = time.monotonic() + SETTLE_MS / 1000.0
        user32.keybd_event(vk, scan, ext, 0)
        user32.keybd_event(vk, scan, ext | KEYEVENTF_KEYUP, 0)

    def set_toggle(self, key, want_on, why="apply"):
        if self.is_on(key) != want_on:
            shift = key == "Caps" and not want_on and self.off_with_shift
            log("KeyLock: %s forced %s (%s, mode %s, via %s)" % (
                self.LABEL[key], "ON" if want_on else "OFF", why, self.current[key],
                "Shift" if shift else "key"))
            self.press(key, shift)
            self.last[key] = want_on
            self.fails[key] = 1

    def apply(self, key):
        mode = self.current[key]
        if mode in ("Always On", "On"):
            self.set_toggle(key, True)
        elif mode in ("Always Off", "Off"):
            self.set_toggle(key, False)
        # "Normal": leave the current state alone

    def poll(self, src):
        # Runs once a second ("poll") and ENFORCE_DELAY_MS after a lock key
        # was touched ("key"). Logs every toggle change and puts Always
        # On/Off keys back, whoever flipped them.
        if time.monotonic() < self.own_input_until:
            return          # our own press is still settling
        me, fg, tid = self._fg()
        if tid == me:
            return          # our own menu is foreground: toggle state is stale
        st = self.read_states()
        for key in self.KEYS:
            on = st[key]
            if key in self.last and self.last[key] != on:
                log("KeyLock: %s %s (%s, fg '%s')" % (
                    self.LABEL[key], "ON" if on else "OFF", src, self.fg_title()))
            self.last[key] = on
            mode = self.current[key]
            want = True if mode == "Always On" else False if mode == "Always Off" else None
            if want is None or on == want:
                if self.fails.get(key) and key == "Caps" and want is False:
                    self.off_with_shift = (self.method == "Shift")
                self.fails[key] = 0
                continue
            n = self.fails.get(key, 0)
            if n >= 3:
                # the reading and reality disagree: stop pressing the key,
                # otherwise we would flip the real state every second
                if n == 3:
                    log("KeyLock: %s does not stay %s after 3 corrections - "
                        "left alone until it changes" % (
                            self.LABEL[key], "ON" if want else "OFF"))
                    self.fails[key] = 4
                continue
            self.fails[key] = n + 1
            # Caps OFF: alternate between the Caps key and Shift, starting
            # with whichever worked last time
            shift = key == "Caps" and not want and (self.off_with_shift != (n % 2 == 1))
            log("KeyLock: %s forced %s (%s, mode %s, via %s)" % (
                self.LABEL[key], "ON" if want else "OFF", src, mode,
                "Shift" if shift else "key"))
            self.press(key, shift)
            self.last[key] = want

    def enforce(self):
        self.poll("key")

    def on_raw_key(self, vkey, flags=0, hdev=1):
        if time.monotonic() < self.own_input_until:
            return          # raw events of our own corrective press
        if not (flags & 1):
            name = next((self.LABEL[k] for k in self.KEYS if VK[k] == vkey), hex(vkey))
            log("KeyLock: %s key down, %s" % (
                name, "keyboard" if hdev else "INJECTED (no device)"))
        self.set_timer("enforce", ENFORCE_DELAY_MS, self.enforce, once=True)

    def select_mode(self, key, mode):
        # Applied only after the menu has closed and focus went back to
        # the previous window -- inside the menu the toggle state is stale.
        self.current[key] = mode
        self.cfg.set_val(self.Name, key, mode)
        self.pending = getattr(self, "pending", set()) | {key}
        self.set_timer("apply", APPLY_DELAY_MS, self.apply_pending, once=True)

    def apply_pending(self):
        for key in getattr(self, "pending", set()):
            self.apply(key)
        self.pending = set()

    def build_menu(self, menu):
        for key in self.KEYS:
            sub = self.host.new_menu()
            for mode in self.MODES:
                self.host.add_item(sub, mode,
                    lambda k=key, md=mode: self.select_mode(k, md),
                    checked=(self.current.get(key) == mode))
            self.host.add_submenu(menu, self.LABEL[key], sub)

    def status(self):
        parts = [f"{k}: {self.current[k]}" for k in self.KEYS
                 if self.current.get(k, "Normal") != "Normal"]
        return ", ".join(parts) if parts else "all normal"


class KeepAwakePlugin(Plugin):
    Name, Version = "KeepAwake", "0.2.0"

    def init(self):
        # Off by default -- deliberate opt-in (persisted across runs).
        self.awake        = self.cfg.get_bool(self.Name, "Awake", False)
        self.keep_display = self.cfg.get_bool(self.Name, "KeepDisplay", True)
        self.apply()

    def apply(self):
        flags = ES_CONTINUOUS
        if self.awake:
            flags |= ES_SYSTEM_REQUIRED
            if self.keep_display:
                flags |= ES_DISPLAY_REQUIRED
        kernel32.SetThreadExecutionState(flags)

    def toggle_awake(self):
        self.awake = not self.awake
        self.cfg.set_val(self.Name, "Awake", self.awake)
        self.apply()
        self.notify("Keep awake: " + ("ON" if self.awake else "OFF"))

    def toggle_display(self):
        self.keep_display = not self.keep_display
        self.cfg.set_val(self.Name, "KeepDisplay", self.keep_display)
        self.apply()                    # re-apply immediately if hold is active

    def build_menu(self, menu):
        self.host.add_item(menu, "Keep awake", self.toggle_awake, self.awake)
        self.host.add_item(menu, "Keep display on", self.toggle_display,
                           self.keep_display)

    def shutdown(self):
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)   # release the hold

    def status(self):
        if not self.awake:
            return "off"
        return "system + display" if self.keep_display else "system only"


class DownloadsSorterPlugin(Plugin):
    Name, Version = "DownloadsSorter", "0.2.1"

    FRESH_SECONDS = 15         # do not touch files younger than N seconds
    OTHER_FOLDER  = "Other"
    MAX_COLLISION = 999        # give up rather than spin forever

    CATEGORIES = {
        "Images":        ["jpg","jpeg","png","gif","bmp","webp","svg","tif","tiff","ico","heic"],
        "Documents":     ["pdf","doc","docx","txt","rtf","odt","md","tex"],
        "Spreadsheets":  ["xls","xlsx","csv","ods"],
        "Presentations": ["ppt","pptx","odp"],
        "Archives":      ["zip","rar","7z","tar","gz","xz","iso"],
        "Video":         ["mp4","mkv","avi","mov","webm","wmv","m4v"],
        "Audio":         ["mp3","wav","flac","aac","ogg","m4a"],
        "Installers":    ["exe","msi","msix"],
        "Code":          ["py","js","ts","java","c","cpp","h","cs","ahk",
                          "json","xml","html","css","sh","bat","ps1","jar"],
    }
    SKIP_EXT = {"crdownload", "part", "tmp", "download"}   # incomplete downloads

    def init(self):
        self.ext_cat = {}
        for cat, exts in self.CATEGORIES.items():
            for e in exts:
                self.ext_cat[e] = cat
        self.auto = self.cfg.get_bool(self.Name, "Auto", True)
        if self.auto:
            self.set_timer("sort", SORT_INTERVAL_MS, lambda: self.run_sort(False))

    def toggle_auto(self):
        self.auto = not self.auto
        self.cfg.set_val(self.Name, "Auto", self.auto)
        if self.auto:
            self.set_timer("sort", SORT_INTERVAL_MS, lambda: self.run_sort(False))
        else:
            self.kill_timer("sort")
        self.notify("Auto-watch: " + ("ON" if self.auto else "OFF"))

    def downloads_path(self):
        # Registry-first (OneDrive-aware), env fallback -- mirrors the AHK host.
        guid = "{374DE290-123F-4565-9164-39C4925E467B}"
        base = r"Software\Microsoft\Windows\CurrentVersion\Explorer"
        for hive in ("User Shell Folders", "Shell Folders"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + "\\" + hive) as k:
                    raw, _ = winreg.QueryValueEx(k, guid)
                path = os.path.expandvars(raw)
                if os.path.isdir(path):
                    return path
            except OSError:
                pass
        return os.path.join(os.environ.get("USERPROFILE", ""), "Downloads")

    def run_sort(self, manual):
        n = self.sort_once()
        if manual or n > 0:
            self.notify(f"Files moved: {n}")

    def sort_once(self):
        """Sorts loose files in the Downloads ROOT once. Subfolders are
        never touched; nothing is ever deleted. Returns files moved."""
        dl = self.downloads_path()
        if not os.path.isdir(dl):
            return 0
        try:      # collect first, then move (do not mutate during enumeration)
            entries = [e for e in os.scandir(dl) if e.is_file()]
        except OSError:
            return 0
        moved, now = 0, time.time()
        for e in entries:
            attrs = kernel32.GetFileAttributesW(e.path)
            if attrs != 0xFFFFFFFF and (attrs & 0x6):     # hidden(2) / system(4)
                continue
            ext = os.path.splitext(e.name)[1].lstrip(".").lower()
            if ext in self.SKIP_EXT:
                continue
            try:
                if now - e.stat().st_mtime < self.FRESH_SECONDS:
                    continue                              # still being written
            except OSError:
                continue
            cat = self.ext_cat.get(ext, self.OTHER_FOLDER)
            if self.move_atomic(e.path, os.path.join(dl, cat), e.name):
                moved += 1
        return moved

    def move_atomic(self, src, target_dir, name):
        """MoveFileExW WITHOUT MOVEFILE_REPLACE_EXISTING: if the destination
        exists the OS refuses the call and nothing is touched. The existence
        test and the move are the same syscall -- no check-then-act window
        for anyone to race. Same primitive as the AHK module."""
        try:
            os.makedirs(target_dir, exist_ok=True)
        except OSError:
            return False
        base, ext = os.path.splitext(name)
        n = 1
        while n <= self.MAX_COLLISION:
            dest = os.path.join(target_dir,
                                name if n == 1 else f"{base} ({n}){ext}")
            if kernel32.MoveFileExW(src, dest, 0):
                return True
            err = ctypes.get_last_error()
            if err not in (80, 183):    # ERROR_FILE_EXISTS / ERROR_ALREADY_EXISTS
                return False            # locked/busy/permission: next scan's problem
            n += 1
        return False                    # absurd collision count -- give up safely

    def build_menu(self, menu):
        self.host.add_item(menu, "Sort now", lambda: self.run_sort(True))
        self.host.add_item(menu, "Auto-watch", self.toggle_auto, self.auto)
        self.host.add_sep(menu)
        self.host.add_item(menu, "Show folder",
                           lambda: os.startfile(self.downloads_path()))

    def status(self):
        return "auto" if self.auto else "manual"


# ----------------------------- autostart -----------------------------

class Autostart:
    KEY  = r"Software\Microsoft\Windows\CurrentVersion\Run"
    NAME = "UnclonedTray-Py"

    @staticmethod
    def command():
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pyw):
            pyw = sys.executable
        return f'"{pyw}" "{os.path.abspath(__file__)}"'

    @staticmethod
    def is_enabled():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, Autostart.KEY) as k:
                winreg.QueryValueEx(k, Autostart.NAME)
            return True
        except OSError:
            return False

    @staticmethod
    def toggle():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, Autostart.KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            if Autostart.is_enabled():
                winreg.DeleteValue(k, Autostart.NAME)
                return False
            winreg.SetValueEx(k, Autostart.NAME, 0, winreg.REG_SZ,
                              Autostart.command())
            return True


# ----------------------------- host ----------------------------------

class TrayHost:
    MODULES = None    # filled after class definitions

    def __init__(self):
        self.cfg = Config(self.find_ini())
        self.plugins = []
        self.skipped = []          # third-party files not loaded: (file, reason)
        self.actions = {}          # menu command id -> (owning module or None, callable)
        self.next_id = 1000
        self._menu_owner = None    # module whose build_menu is running
        self.timers = {}           # timer id -> (module, name, fn, once)
        self.timer_ids = {}        # (module Name, timer name) -> timer id
        self.next_timer = MODULE_TIMER_BASE
        self.updates = {}          # "host" or module Name -> (tag, url)
        self._update_result = None # handed over by the check thread
        self._update_busy = False
        self._update_manual = False
        self.hwnd = None
        self.nid = None
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

    @staticmethod
    def find_ini():
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (os.path.join(here, "UnclonedTray.ini"),
                     os.path.join(os.path.dirname(here), "UnclonedTray.ini")):
            if os.path.exists(cand):
                return cand
        return os.path.join(here, "UnclonedTray.ini")

    def by_name(self, name):
        for p in self.plugins:
            if p.Name == name:
                return p
        return None

    # ------------------------- window --------------------------------

    def create_window(self):
        self.wndproc = WNDPROC(self._wndproc)      # keep a ref: no GC
        wc = WNDCLASSW()
        wc.lpfnWndProc   = self.wndproc
        wc.lpszClassName = APP_NAME + "_Host"
        wc.hInstance     = kernel32.GetModuleHandleW(None)
        if not user32.RegisterClassW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = user32.CreateWindowExW(0, wc.lpszClassName, APP_NAME,
                                           0, 0, 0, 0, 0, None, None,
                                           wc.hInstance, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                if lparam in (WM_RBUTTONUP, WM_LBUTTONUP):
                    self.show_menu()
                return 0
            if msg == WM_TIMER:
                if wparam == TIMER_CLOSE:
                    user32.KillTimer(hwnd, TIMER_CLOSE)
                    self.quit("closed by an installer")
                elif wparam == TIMER_UPDATES:
                    user32.SetTimer(hwnd, TIMER_UPDATES, UPDATE_TICK_MS, None)
                    self.maybe_check_updates()
                elif wparam in self.timers:
                    p, name, fn, once = self.timers[wparam]
                    if once:
                        self.kill_timer(p, name)
                    if p.enabled:
                        self.guarded(p, fn)
                return 0
            if msg == WM_UPDATES:
                self.apply_update_result()
                return 0
            if msg == WM_INPUT:
                self.handle_raw_input(lparam)
                return 0
            if msg == self.taskbar_created:
                # Explorer restarted: the tray area is new, re-add the icon.
                self.add_tray_icon()
                return 0
            if msg == 0x0011:                       # WM_QUERYENDSESSION
                lp = (lparam or 0) & 0xFFFFFFFF
                log("WM_QUERYENDSESSION lparam=0x%X" % lp)
                if lp == 0x1:                       # ENDSESSION_CLOSEAPP alone: an
                    spawn_respawn()                 # installer, not logoff/shutdown
                    user32.SetTimer(hwnd, TIMER_CLOSE, CLOSE_DELAY_MS, None)
                return 1
            if msg == 0x0016:                       # WM_ENDSESSION
                log("WM_ENDSESSION ending=%d lparam=0x%X"
                    % (wparam or 0, (lparam or 0) & 0xFFFFFFFF))
                if wparam:
                    user32.KillTimer(hwnd, TIMER_CLOSE)
                    self.quit("session end")
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log("wndproc error (msg=0x%04X):\n%s" % (msg, traceback.format_exc()))
            # a wndproc must never propagate into foreign frames
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ------------------------- raw input ------------------------------

    def register_raw_input(self):
        rid = RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, self.hwnd)   # generic kbd
        user32.RegisterRawInputDevices(ctypes.byref(rid), 1,
                                       ctypes.sizeof(RAWINPUTDEVICE))

    def handle_raw_input(self, lparam):
        size = wintypes.UINT(0)
        user32.GetRawInputData(ctypes.c_void_p(lparam), RID_INPUT, None,
                               ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER))
        if size.value == 0:
            return
        buf = ctypes.create_string_buffer(size.value)
        got = user32.GetRawInputData(ctypes.c_void_p(lparam), RID_INPUT, buf,
                                     ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER))
        if got != size.value:
            return
        ri = ctypes.cast(buf, ctypes.POINTER(RAWINPUT)).contents
        if ri.header.dwType != RIM_TYPEKEYBOARD:
            return
        vkey = ri.keyboard.VKey
        for p in self.plugins:
            if p.enabled and vkey in p.RawKeys:
                self.guarded(p, p.on_raw_key, vkey, ri.keyboard.Flags,
                             ri.header.hDevice)

    # ------------------------- module services ------------------------

    def guarded(self, p, fn, *args):
        """Every call into a module goes through here: an exception is
        logged with the module's name; after MAX_MODULE_ERRORS in a session
        the module is switched off, the host and the others keep running."""
        try:
            return fn(*args)
        except Exception:
            p.errors += 1
            log("module %s error %d/%d:\n%s" % (p.Name, p.errors, MAX_MODULE_ERRORS,
                                               traceback.format_exc()))
            if p.errors >= MAX_MODULE_ERRORS and p.enabled:
                self.stop_module(p)
                log("module %s disabled for this session after %d errors"
                    % (p.Name, p.errors))
                self.balloon(APP_NAME, f"{p.caption} stopped after repeated "
                             "errors - see the log")
            return None

    def stop_module(self, p):
        try:
            p.shutdown()
        except Exception:
            log("module %s shutdown error:\n%s" % (p.Name, traceback.format_exc()))
        for (_, name) in [k for k in self.timer_ids if k[0] == p.Name]:
            self.kill_timer(p, name)
        p.enabled = False

    def set_timer(self, p, name, ms, fn, once=False):
        key = (p.Name, name)
        tid = self.timer_ids.get(key)
        if tid is None:
            self.next_timer += 1
            tid = self.timer_ids[key] = self.next_timer
        self.timers[tid] = (p, name, fn, once)
        user32.SetTimer(self.hwnd, tid, int(ms), None)   # same id: re-armed

    def kill_timer(self, p, name):
        tid = self.timer_ids.get((p.Name, name))
        if tid is not None:
            user32.KillTimer(self.hwnd, tid)
            self.timers.pop(tid, None)

    # ------------------------- third-party modules --------------------

    @staticmethod
    def modules_dir():
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), MODULES_DIR)

    def load_external(self):
        """Classes derived from Plugin in python\\modules\\*.py. A module seen
        for the first time is registered switched off: foreign code runs
        only after the user ticks Enabled in its submenu."""
        folder = self.modules_dir()
        if not os.path.isdir(folder):
            return []
        taken = {c.Name for c in TrayHost.MODULES} | {"Updates"}
        found = []
        for fname in sorted(os.listdir(folder)):
            if not fname.endswith(".py") or fname.startswith("_"):
                continue
            path = os.path.join(folder, fname)
            modname = "unclonedtray_ext_" + re.sub(r"\W", "_", fname[:-3])
            try:
                spec = importlib.util.spec_from_file_location(modname, path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[modname] = mod
                spec.loader.exec_module(mod)
            except Exception as e:
                sys.modules.pop(modname, None)
                self.skipped.append((fname, "load error: %s" % e))
                log("module file %s failed to load:\n%s" % (fname, traceback.format_exc()))
                continue
            classes = [c for c in vars(mod).values()
                       if isinstance(c, type) and issubclass(c, Plugin)
                       and c is not Plugin and c.__module__ == modname]
            if not classes:
                self.skipped.append((fname, "no module class"))
                continue
            for cls in classes:
                why = None
                declared = any("ApiVersion" in vars(k) for k in cls.__mro__
                               if k is not Plugin)
                if not declared:
                    why = "does not declare ApiVersion"
                elif cls.ApiVersion != API_VERSION:
                    why = "needs plugin API %s, host has %s" % (cls.ApiVersion, API_VERSION)
                elif not cls.Name or cls.Name == "?" or cls.Name in taken:
                    why = "name '%s' missing or already taken" % cls.Name
                if why:
                    self.skipped.append((fname, why))
                    log("module %s in %s skipped: %s" % (cls.__name__, fname, why))
                    continue
                taken.add(cls.Name)
                found.append((cls, path))
        return found

    # ------------------------- update check ---------------------------

    def updates_on(self):
        return self.cfg.get_bool("Updates", "Check", False)

    def update_targets(self):
        targets = [("host", APP_NAME, HOST_REPO, HOST_TAG_PREFIX, VERSION)]
        for p in self.plugins:
            if not p.builtin and p.Repo:
                targets.append((p.Name, p.caption, p.Repo, p.TagPrefix, p.Version))
        return targets

    def maybe_check_updates(self):
        if not self.updates_on():
            return
        try:
            last = float(self.cfg.get_str("Updates", "LastCheck", "0"))
        except ValueError:
            last = 0.0
        if time.time() - last >= UPDATE_INTERVAL_S:
            self.check_updates(manual=False)

    def check_updates(self, manual=True):
        """Network work runs in a thread; the result is posted back to the
        window and applied there (menu, balloons, INI stay single-threaded)."""
        if self._update_busy:
            return
        self._update_busy, self._update_manual = True, manual
        targets = self.update_targets()

        def work():
            found, errors = {}, []
            for key, caption, repo, prefix, current in targets:
                try:
                    rel = latest_release(repo, prefix)
                    if rel and parse_version(rel[0], prefix) > parse_version(current, ""):
                        found[key] = rel
                except Exception as e:
                    errors.append("%s: %s" % (caption, e))
            self._update_result = (found, errors)
            user32.PostMessageW(self.hwnd, WM_UPDATES, 0, 0)

        threading.Thread(target=work, daemon=True).start()

    def apply_update_result(self):
        found, errors = self._update_result or ({}, [])
        self._update_busy = False
        self.updates = found
        self.cfg.set_val("Updates", "LastCheck", "%d" % time.time())
        for e in errors:
            log("update check: " + e)
        notified = set(filter(None, self.cfg.get_str("Updates", "Notified", "").split(";")))
        fresh = []
        for key, (tag, url) in found.items():
            mark = "%s=%s" % (key, tag)
            if self._update_manual or mark not in notified:
                p = self.by_name(key)
                fresh.append("%s %s" % (p.caption if p else APP_NAME, tag))
                notified.add(mark)
        self.cfg.set_val("Updates", "Notified", ";".join(sorted(notified)))
        log("update check: %s%s" % (", ".join("%s=%s" % (k, v[0]) for k, v in found.items())
                                     or "up to date", " (%d errors)" % len(errors) if errors else ""))
        if fresh:
            self.balloon(APP_NAME, "Update available: " + ", ".join(fresh)
                         + "\nTray menu -> Update available")
        elif self._update_manual:
            self.balloon(APP_NAME, "Check failed - see the log" if errors and not found
                         else "Everything is up to date")

    def toggle_updates(self):
        on = not self.updates_on()
        self.cfg.set_val("Updates", "Check", on)
        if on:
            user32.SetTimer(self.hwnd, TIMER_UPDATES, UPDATE_FIRST_MS, None)
        else:
            user32.KillTimer(self.hwnd, TIMER_UPDATES)
        self.balloon(APP_NAME, "Daily update check: " + ("ON" if on else "OFF"))

    def open_modules_dir(self):
        folder = self.modules_dir()
        os.makedirs(folder, exist_ok=True)
        os.startfile(folder)

    # ------------------------- tray icon ------------------------------

    def load_app_icon(self):
        # unclonedtray.ico next to the script (multi-size, generated once with
        # Pillow -- NOT a runtime dependency); system default as fallback.
        ico = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "unclonedtray.ico")
        if os.path.exists(ico):
            h = user32.LoadImageW(None, ico, IMAGE_ICON, 0, 0,
                                  LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if h:
                return h
        return user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

    def add_tray_icon(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.load_app_icon()
        nid.szTip = f"{APP_NAME} v{VERSION}"
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self.nid = nid

    def balloon(self, title, text):
        if not self.nid:
            return
        self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_INFO
        self.nid.szInfoTitle = title[:63]
        self.nid.szInfo = text[:255]
        self.nid.dwInfoFlags = NIIF_INFO
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))

    # ------------------------- menu -----------------------------------

    def new_menu(self):
        return user32.CreatePopupMenu()

    def _bind(self, fn):
        self.next_id += 1
        self.actions[self.next_id] = (self._menu_owner, fn)
        return self.next_id

    def add_item(self, menu, label, fn, checked=False):
        flags = MF_STRING | (MF_CHECKED if checked else 0)
        user32.AppendMenuW(menu, flags, self._bind(fn), label)

    def add_sep(self, menu):
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

    def add_submenu(self, menu, label, sub):
        user32.AppendMenuW(menu, MF_POPUP, sub, label)

    def show_menu(self):
        # Rebuilt from scratch on every open: check marks always reflect
        # the current state and there is no stale-handle bookkeeping.
        self.actions = {}
        self.next_id = 1000
        root = self.new_menu()
        if "host" in self.updates:
            tag, url = self.updates["host"]
            self.add_item(root, f"Update available: {tag}",
                          lambda u=url: os.startfile(u))
            self.add_sep(root)
        third_party = False
        for p in self.plugins:
            if not p.builtin and not third_party:
                self.add_sep(root)              # third-party modules below the line
                third_party = True
            sub = self.new_menu()
            if p.Name in self.updates:
                tag, url = self.updates[p.Name]
                self.add_item(sub, f"Update available: {tag}",
                              lambda u=url: os.startfile(u))
                self.add_sep(sub)
            if p.enabled:
                self._menu_owner = p
                self.guarded(p, p.build_menu, sub)
                self._menu_owner = None
                self.add_sep(sub)
            self.add_item(sub, "Enabled",
                          (lambda pp=p: self.toggle_module(pp)), p.enabled)
            self.add_submenu(root, p.caption, sub)
        self.add_sep(root)
        self.add_item(root, "Run at startup", self.toggle_autostart,
                      Autostart.is_enabled())
        upd = self.new_menu()
        self.add_item(upd, "Check daily", self.toggle_updates, self.updates_on())
        self.add_item(upd, "Check now", self.check_updates)
        self.add_submenu(root, "Updates", upd)
        self.add_submenu(root, "Modules", self.build_modules_menu())
        self.add_sep(root)
        self.add_item(root, "About", self.show_about)
        self.add_item(root, "Report a bug", self.report_bug)
        self.add_item(root, "Exit", self.quit)

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)   # menu must close on outside click
        cmd = user32.TrackPopupMenu(root, TPM_RETURNCMD | TPM_RIGHTBUTTON,
                                    pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, 0, 0, 0)  # MS-recommended WM_NULL nudge
        user32.DestroyMenu(root)
        owner, fn = self.actions.get(cmd, (None, None))
        if owner:
            self.guarded(owner, fn)           # a module's own menu item
        elif fn:
            try:
                fn()
            except Exception as e:
                self.msgbox(f"Action failed:\n{e}")

    def build_modules_menu(self):
        """Every module with a check mark (click = enable/disable), files
        that did not load greyed out with the reason, then the folder."""
        sub = self.new_menu()
        third_party = False
        for p in self.plugins:
            if not p.builtin and not third_party:
                self.add_sep(sub)               # third-party modules below the line
                third_party = True
            label = f"{p.caption}  v{p.Version}"
            if not p.builtin:
                label += f"  ({os.path.basename(p.source)})"
            self.add_item(sub, label, (lambda pp=p: self.toggle_module(pp)), p.enabled)
        if self.skipped:
            self.add_sep(sub)
            for fname, why in self.skipped:
                user32.AppendMenuW(sub, MF_STRING | MF_GRAYED, 0,
                                   f"{fname} - not loaded: {why}")
        self.add_sep(sub)
        self.add_item(sub, "How to add a module", self.open_modules_guide)
        self.add_item(sub, "Open modules folder", self.open_modules_dir)
        return sub

    def open_modules_guide(self):
        guide = os.path.join(os.path.dirname(os.path.abspath(__file__)), "MODULES.md")
        if os.path.exists(guide):
            subprocess.Popen(["notepad.exe", guide])  # .md may have no handler
        else:
            os.startfile(f"https://github.com/{HOST_REPO}/blob/main/python/MODULES.md")

    # ------------------------- actions --------------------------------

    def toggle_module(self, p):
        if p.enabled:
            self.stop_module(p)
        else:
            p.enabled = True
            p.errors = 0
            try:
                p.init()
            except Exception as e:
                log("module %s failed to start:\n%s" % (p.Name, traceback.format_exc()))
                self.stop_module(p)
                self.msgbox(f"Module '{p.Name}' failed to start:\n{e}")
                return
        self.cfg.set_val(p.Name, "Enabled", p.enabled)
        self.balloon(APP_NAME,
                     f"{p.caption}: {'enabled' if p.enabled else 'disabled'}")

    def toggle_autostart(self):
        on = Autostart.toggle()
        self.balloon(APP_NAME, "Run at startup: " + ("ON" if on else "OFF"))

    def show_about(self):
        lines = [f"{APP_NAME} v{VERSION}", "",
                 "Python port of UnclonedTray: pure stdlib + ctypes,",
                 "no keyboard hooks, no compiled binaries.", "", "Modules:"]
        for p in self.plugins:
            line = (f"  {p.caption}  v{p.Version}  -- "
                    f"{'enabled' if p.enabled else 'disabled'}")
            if p.enabled:
                st = self.guarded(p, p.status)
                if st:
                    line += f"  ({st})"
            if not p.builtin:
                line += f"  [third-party: {os.path.basename(p.source)}"
                line += f", {p.Author}]" if p.Author else "]"
            lines.append(line)
        for fname, why in self.skipped:
            lines.append(f"  {fname}  -- not loaded: {why}")
        lines += ["", f"Plugin API {API_VERSION}, modules folder: {self.modules_dir()}",
                  "Daily update check: " + ("on" if self.updates_on() else "off"),
                  "", f"Config: {self.cfg.path}", f"Log: {log_path()}", "",
                  f"Bugs & feedback: {CONTACT}",
                  "(menu \"Report a bug\": report text to the clipboard,",
                  " mail draft, log selected in Explorer)",
                  "", "Python  |  uncloned.work"]
        self.msgbox("\n".join(lines))

    def report_bug(self):
        # Must work on a PC with no mail program: the report text goes to
        # the clipboard and the message says where to send it. A mailto:
        # draft is still attempted, and Explorer opens with the log
        # selected (a mailto: link cannot attach a file).
        path = log_path()
        tail = log_tail(REPORT_LOG_LINES)
        copied = set_clipboard("\r\n".join(bug_report_lines(self.plugins, tail)))
        log("bug report: text %s" % ("copied to the clipboard" if copied
                                     else "NOT copied (clipboard busy)"))
        self.msgbox(
            f"Send the bug report to {CONTACT}\n\n"
            + ("1. The report text (versions, last log lines) is now in the\n"
               "    clipboard: paste it into a mail with Ctrl+V and add what\n"
               "    happened.\n" if copied else
               "1. Write what happened and which version this is\n"
               f"    ({APP_NAME} v{VERSION}).\n")
            + "2. Attach the log file:\n"
            f"    {path}\n\n"
            "After OK: Explorer opens with the log selected, and a mail\n"
            "draft - if this PC has a mail program.")
        if os.path.exists(path):
            subprocess.Popen('explorer /select,"%s"' % path)
        try:
            os.startfile(bug_report_url(self.plugins, tail))
            log("bug report: mail draft requested")
        except OSError as e:
            log("bug report: no mail draft (%s)" % e)

    def msgbox(self, text):
        user32.MessageBoxW(None, text, APP_NAME, 0x40)   # MB_ICONINFORMATION

    # ------------------------- lifecycle ------------------------------

    def start(self):
        self.create_window()
        mods = [(cls, "") for cls in TrayHost.MODULES]
        builtin_count = len(mods)
        mods += self.load_external()
        new_found = []
        for i, (cls, src) in enumerate(mods):
            try:
                p = cls(self)
            except Exception:
                self.skipped.append((os.path.basename(src) or cls.__name__,
                                     "constructor failed"))
                log("module %s constructor failed:\n%s" % (cls.__name__, traceback.format_exc()))
                continue
            p.builtin = i < builtin_count
            p.source = src
            if p.builtin:
                p.enabled = self.cfg.get_bool(p.Name, "Enabled", True)
            else:
                if not self.cfg.cp.has_option(p.Name, "Enabled"):
                    self.cfg.set_val(p.Name, "Enabled", False)   # first sighting
                    new_found.append(p)
                    log("new module found: %s %s by %s in %s"
                        % (p.Name, p.Version, p.Author or "?", src))
                p.enabled = self.cfg.get_bool(p.Name, "Enabled", False)
            self.plugins.append(p)
            if p.enabled:
                try:
                    p.init()
                except Exception as e:
                    log("module %s failed to start:\n%s" % (p.Name, traceback.format_exc()))
                    self.stop_module(p)
                    self.msgbox(f"Module '{p.Name}' failed to start "
                                f"and was disabled:\n{e}")
        # Registered unconditionally; WM_INPUT goes only to enabled modules
        # that list the key in RawKeys. Registration alone is passive.
        self.register_raw_input()
        if self.updates_on():
            user32.SetTimer(self.hwnd, TIMER_UPDATES, UPDATE_FIRST_MS, None)
        self.add_tray_icon()
        active = ", ".join(p.caption for p in self.plugins if p.enabled)
        text = "Active: " + (active or "no modules")
        if new_found:
            text += "\nNew module(s), off until enabled: " + ", ".join(
                p.caption for p in new_found)
        self.balloon(f"{APP_NAME} v{VERSION}", text)

    def run(self):
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def quit(self, reason="exit requested from tray menu"):
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        log(reason if isinstance(reason, str) else "exit requested from tray menu")
        for p in self.plugins:
            if p.enabled:
                self.stop_module(p)
        if self.nid:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
        user32.DestroyWindow(self.hwnd)


TrayHost.MODULES = [NumLockPlugin, KeepAwakePlugin, DownloadsSorterPlugin]


# ----------------------------- run log -------------------------------

_LOG = None

def log(text):
    if not _LOG:
        return
    try:
        _LOG.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.rstrip() + "\n")
        _LOG.flush()
    except Exception:
        pass


def log_path():
    return os.path.join(os.path.dirname(TrayHost.find_ini()), "unclonedtray.log")


REPORT_LOG_LINES = 15       # log tail quoted in the bug-report draft
REPORT_URL_MAX   = 2000     # longer mailto: links are cut or refused by the shell


def log_tail(n):
    try:
        with open(log_path(), encoding="utf-8", errors="replace") as f:
            return [ln.rstrip() for ln in f.readlines()[-n:]]
    except OSError:
        return []


def bug_report_lines(plugins, tail):
    """Text of a bug report: versions and the given log lines."""
    wv = sys.getwindowsversion()
    lines = ["What happened:", "", "", "",
             "Please attach unclonedtray.log (selected in the Explorer window).",
             "",
             f"{APP_NAME} v{VERSION}",
             "Modules: " + ", ".join(
                 f"{p.caption} {p.Version} {'on' if p.enabled else 'off'}"
                 + ("" if p.builtin else " (3rd-party)")
                 for p in plugins),
             f"Windows {wv.major}.{wv.minor} build {wv.build}, "
             f"Python {sys.version.split()[0]}",
             ""]
    if tail:
        lines += [f"Last {len(tail)} log lines:"] + tail
    return lines


def bug_report_url(plugins, tail):
    """mailto: link with the report as the body, cut to what the shell takes."""
    to = urllib.parse.quote(CONTACT, safe="@")     # "+" must travel as %2B
    subject = urllib.parse.quote(f"{APP_NAME} v{VERSION} bug")
    while True:
        url = "mailto:%s?subject=%s&body=%s" % (to, subject, urllib.parse.quote(
            "\r\n".join(bug_report_lines(plugins, tail))))
        if len(url) <= REPORT_URL_MAX or not tail:
            return url
        tail = tail[1:]                       # drop the oldest line until it fits


def parse_version(text, prefix):
    """'py-v0.2.10' with prefix 'py-v' -> (0, 2, 10); () if it does not parse.
    Tuples compare numerically: 0.2.10 > 0.2.9."""
    text = (text or "").strip()
    if prefix and text.startswith(prefix):
        text = text[len(prefix):]
    elif prefix:
        return ()
    text = text.lstrip("vV")
    if not re.fullmatch(r"\d+(\.\d+)*", text):
        return ()
    return tuple(int(x) for x in text.split("."))


def latest_release(repo, prefix):
    """(tag, page url) of the highest published release of repo whose tag
    is prefix + version, or None. Drafts and pre-releases are ignored; one
    repo can carry several release streams (py-v*, ahk-v*). Raises on
    network errors; no releases at all is simply None."""
    url = "https://api.github.com/repos/%s/releases?per_page=30" % repo
    req = urllib.request.Request(url, headers={
        "User-Agent": "%s/%s" % (APP_NAME, VERSION),
        "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=UPDATE_TIMEOUT_S) as r:
            releases = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None                      # repo gone or private
        raise
    best = None
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        v = parse_version(rel.get("tag_name", ""), prefix)
        if v and (best is None or v > best[0]):
            best = (v, rel["tag_name"], rel.get("html_url", ""))
    return (best[1], best[2]) if best else None


def set_clipboard(text):
    """Put text on the clipboard; False if the clipboard could not be taken."""
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    for _ in range(5):                        # another program may hold it briefly
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(0x0002, size)            # GMEM_MOVEABLE
        if not h:
            return False
        ptr = kernel32.GlobalLock(h)
        if not ptr:
            kernel32.GlobalFree(h)
            return False
        ctypes.memmove(ptr, data, size)
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(13, h):            # CF_UNICODETEXT
            kernel32.GlobalFree(h)
            return False
        return True                           # the clipboard owns the memory now
    finally:
        user32.CloseClipboard()


def open_log():
    """unclonedtray.log next to the INI; kept under ~1 MB by restarting it."""
    global _LOG
    path = log_path()
    try:
        mode = "w" if (os.path.exists(path) and os.path.getsize(path) > 1 << 20) else "a"
        _LOG = open(path, mode, encoding="utf-8", buffering=1)
    except OSError:
        return
    faulthandler.enable(_LOG)                 # native crashes (access violations)
    sys.stderr = _LOG                         # pythonw has no console
    sys.excepthook = lambda t, v, tb: log("uncaught:\n" +
                                          "".join(traceback.format_exception(t, v, tb)))
    atexit.register(lambda: log("process exit (pid %d)" % os.getpid()))


def register_restart():
    """Let Restart Manager relaunch the tray after an installer closed it."""
    args = '"%s"' % os.path.abspath(__file__)     # arguments only, exe is implied
    hr = kernel32.RegisterApplicationRestart(args, 0)
    log("restart registration %s  %s"
        % ("ok" if hr == 0 else "FAILED hr=0x%08X" % (hr & 0xFFFFFFFF), args))


RESPAWN_DELAY_S = 90        # the copy left behind waits this long, then starts
CLOSE_DELAY_MS  = 2000      # own exit after the close request, if no WM_ENDSESSION
_RESPAWNED = False


RESPAWN_TASK = APP_NAME + "-Respawn"

_RESPAWN_TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts %s again after an installer closed it. Made by the tray itself; safe to delete.</Description>
  </RegistrationInfo>
  <Triggers />
  <Principals>
    <Principal id="Author">
      <UserId>%s</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>Parallel</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%s</Command>
      <Arguments>%s</Arguments>
      <WorkingDirectory>%s</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _respawn_by_task(script):
    """Start the waiting copy through Task Scheduler. It is then no child of
    the tray and in no job of whoever started the tray, so what stops or
    kills the tray cannot take the copy along. The task has no trigger: it
    is registered and run at once (the copy itself does the waiting; a
    registration trigger got the copy interrupted in a test). No time limit
    and parallel runs allowed, because the tray it starts stays its running
    instance. True when the task was started."""
    from xml.sax.saxutils import escape
    user = os.environ.get("USERNAME", "")
    if os.environ.get("USERDOMAIN"):
        user = "%s\\%s" % (os.environ["USERDOMAIN"], user)
    xml = _RESPAWN_TASK_XML % (
        escape(APP_NAME), escape(user), escape(sys.executable),
        escape('"%s" --respawn %d' % (script, RESPAWN_DELAY_S)),
        escape(os.path.dirname(script)))
    path = os.path.join(os.environ.get("TEMP") or os.path.dirname(script),
                        RESPAWN_TASK + ".xml")
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                       "System32", "schtasks.exe")
    def schtasks(*args):
        return subprocess.run([exe] + list(args),
                              creationflags=0x08000000,       # CREATE_NO_WINDOW
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=3)
    try:
        with open(path, "w", encoding="utf-16") as f:
            f.write(xml)
        r = schtasks("/Create", "/TN", RESPAWN_TASK, "/XML", path, "/F")
        if r.returncode == 0:
            r = schtasks("/Run", "/TN", RESPAWN_TASK)
    except (OSError, subprocess.SubprocessError) as e:
        log("respawn task failed: %s" % e)
        return False
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if r.returncode != 0:
        log("respawn task failed (rc %d): %s"
            % (r.returncode, r.stdout.decode("mbcs", "replace").strip()[:200]))
        return False
    return True


def spawn_respawn():
    """An installer is closing the tray: leave a detached copy that waits and
    then starts normally (it has no window meanwhile, so it is not closed)."""
    global _RESPAWNED
    if _RESPAWNED:
        return
    script = os.path.abspath(__file__)
    if _respawn_by_task(script):            # preferred: outlives the tray's job
        _RESPAWNED = True
        log("respawn scheduled in %d s (task %s)" % (RESPAWN_DELAY_S, RESPAWN_TASK))
        return
    cmd = [sys.executable, script, "--respawn", str(RESPAWN_DELAY_S)]
    base = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    for flags in (base | 0x01000000, base):  # first with CREATE_BREAKAWAY_FROM_JOB
        try:
            p = subprocess.Popen(cmd, creationflags=flags, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL,
                                 cwd=os.path.dirname(script))
            _RESPAWNED = True
            log("respawn scheduled in %d s (pid %d)" % (RESPAWN_DELAY_S, p.pid))
            return
        except OSError as e:
            log("respawn start failed (flags 0x%X): %s" % (flags, e))


def main():
    # Third-party modules do "from unclonedtray_api import Plugin, ...":
    # the running script itself is that module, so there is one Plugin class.
    sys.modules["unclonedtray_api"] = sys.modules[__name__]
    open_log()
    respawn = 0
    if "--respawn" in sys.argv:
        try:
            respawn = max(1, int(sys.argv[sys.argv.index("--respawn") + 1]))
        except (IndexError, ValueError):
            respawn = RESPAWN_DELAY_S
        log("respawn: pid %d waits %d s" % (os.getpid(), respawn))
        time.sleep(respawn)
    log("start v%s pid %d  %s" % (VERSION, os.getpid(), sys.executable))
    kernel32.CreateMutexW(None, False, APP_NAME + "_SingleInstance")
    if ctypes.get_last_error() == 183:            # ERROR_ALREADY_EXISTS
        log("already running - this instance quits")
        if not respawn:
            user32.MessageBoxW(None, APP_NAME + " is already running.",
                               APP_NAME, 0x30)    # MB_ICONWARNING
        return
    register_restart()
    host = TrayHost()
    host.start()
    host.run()


if __name__ == "__main__":
    main()
