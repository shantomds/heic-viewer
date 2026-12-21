"""Windows integration: file types, default-app entry, File Explorer previews, Start menu
shortcut and the "Installed apps" (uninstall) entry. Everything is per user (HKCU), so no
administrator rights are needed. Standard library only: the setup program uses it too.
"""
import ctypes
import os
import subprocess
import sys
import winreg
from ctypes import wintypes as W

from version import APP_NAME, PUBLISHER, VERSION

EXE_NAME = "HEIC Viewer.exe"
DLL_NAME = "heic_thumb.dll"
CLSID = "{7B3E6A52-4C1D-4E8A-9F2B-6D5C3A1E8F47}"        # must match thumbnailer/lib.rs
THUMB_IF = "{e357fccd-a995-4576-b01f-234630154e96}"     # IThumbnailProvider
CLASSES = r"Software\Classes"
APP_KEY = r"Software\HEICViewer"
BACKUP = APP_KEY + r"\ThumbnailBackup"
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\HEICViewer"
REGISTERED = r"Software\RegisteredApplications"
APPLICATION = CLASSES + r"\Applications\\" + EXE_NAME
TYPES = {
    "HEICViewer.Photo": ("HEIC Photo", (".heic", ".heif", ".hif")),
    "HEICViewer.Video": ("HEVC Video", (".hevc", ".h265", ".mov", ".mp4", ".m4v", ".mkv")),
}
THUMB_EXTS = (".heic", ".heif", ".hif", ".mov", ".mp4", ".m4v", ".hevc", ".h265")
HKCU = winreg.HKEY_CURRENT_USER


def default_install_dir():
    return os.path.join(os.environ["LOCALAPPDATA"], "Programs", APP_NAME)


def app_dir():
    """Folder of the running HEIC Viewer.exe (or of the source files when not built)."""
    return os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))


def start_menu_link():
    return os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs", APP_NAME + ".lnk")


# ---------------------------------------------------------------- registry helpers
def set_value(path, name, value, kind=winreg.REG_SZ):
    with winreg.CreateKeyEx(HKCU, path, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, kind, value)


def get_value(path, name=""):
    try:
        with winreg.OpenKey(HKCU, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def delete_value(path, name):
    try:
        with winreg.OpenKey(HKCU, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def delete_tree(path):
    try:
        with winreg.OpenKey(HKCU, path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            while True:
                try:
                    child = winreg.EnumKey(k, 0)
                except OSError:
                    break
                delete_tree(path + "\\" + child)
        winreg.DeleteKey(HKCU, path)
    except OSError:
        pass


def thumb_keys():
    keys = [CLASSES + rf"\{e}\ShellEx\{THUMB_IF}" for e in THUMB_EXTS]
    keys += [CLASSES + rf"\SystemFileAssociations\{e}\ShellEx\{THUMB_IF}" for e in THUMB_EXTS]
    keys += [CLASSES + rf"\{p}\ShellEx\{THUMB_IF}" for p in TYPES]
    return keys


def backup_name(key):
    # same naming as the 1.0 PowerShell script, so its backups are still restored
    return ("HKCU:\\" + key).replace("\\", "|")


def notify_shell():
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)   # SHCNE_ASSOCCHANGED


# ---------------------------------------------------------------- register / unregister
def register(folder=None, previews=True, shortcut=True):
    folder = folder or app_dir()
    exe, dll = os.path.join(folder, EXE_NAME), os.path.join(folder, DLL_NAME)
    cmd, icon = f'"{exe}" "%1"', f'"{exe}",0'

    caps = APP_KEY + r"\Capabilities"
    set_value(caps, "ApplicationName", APP_NAME)
    set_value(caps, "ApplicationDescription", "View HEIC/HEIF photos and play HEVC (H.265) videos")
    set_value(caps, "ApplicationIcon", icon)
    set_value(REGISTERED, APP_NAME, caps)
    set_value(APPLICATION, "FriendlyAppName", APP_NAME)
    set_value(APPLICATION + r"\shell\open\command", "", cmd)
    set_value(APPLICATION + r"\DefaultIcon", "", icon)

    for progid, (name, exts) in TYPES.items():
        key = CLASSES + "\\" + progid
        set_value(key, "", name)
        set_value(key, "FriendlyTypeName", name)
        set_value(key + r"\DefaultIcon", "", icon)
        set_value(key + r"\shell\open", "FriendlyAppName", APP_NAME)
        set_value(key + r"\shell\open\command", "", cmd)
        for ext in exts:
            set_value(CLASSES + rf"\{ext}\OpenWithProgids", progid, b"", winreg.REG_BINARY)
            set_value(caps + r"\FileAssociations", ext, progid)
            set_value(APPLICATION + r"\SupportedTypes", ext, "")
    delete_tree(CLASSES + r"\HEICViewer.Image")             # left by version 1.0
    for ext in (".heic", ".heif"):
        delete_value(CLASSES + rf"\{ext}\OpenWithProgids", "HEICViewer.Image")

    if previews and os.path.exists(dll):
        clsid = CLASSES + r"\CLSID\\" + CLSID
        set_value(clsid, "", APP_NAME + " Thumbnail Provider")
        set_value(clsid, "DisableProcessIsolation", 1, winreg.REG_DWORD)
        set_value(clsid + r"\InprocServer32", "", dll)
        set_value(clsid + r"\InprocServer32", "ThreadingModel", "Apartment")
        for key in thumb_keys():
            old = get_value(key)
            if old and old.upper() != CLSID and get_value(BACKUP, backup_name(key)) is None:
                set_value(BACKUP, backup_name(key), old)
            set_value(key, "", CLSID)
    else:
        remove_previews()

    if shortcut:
        make_shortcut(exe)
    notify_shell()


def remove_previews():
    for key in thumb_keys():
        old = get_value(BACKUP, backup_name(key))
        if old:
            set_value(key, "", old)
        elif (get_value(key) or "").upper() == CLSID:
            delete_tree(key)
    delete_tree(BACKUP)
    delete_tree(CLASSES + r"\CLSID\\" + CLSID)


def unregister():
    remove_previews()
    for progid, (_, exts) in TYPES.items():
        delete_tree(CLASSES + "\\" + progid)
        for ext in exts:
            delete_value(CLASSES + rf"\{ext}\OpenWithProgids", progid)
    delete_tree(CLASSES + r"\HEICViewer.Image")
    delete_tree(APPLICATION)
    delete_value(REGISTERED, APP_NAME)
    delete_tree(APP_KEY)
    delete_tree(UNINSTALL)
    try:
        os.remove(start_menu_link())
    except OSError:
        pass
    notify_shell()


def add_uninstall_entry(folder, size_kb):
    exe = os.path.join(folder, EXE_NAME)
    for name, value in (("DisplayName", APP_NAME), ("DisplayVersion", VERSION), ("Publisher", PUBLISHER),
                        ("DisplayIcon", exe), ("InstallLocation", folder),
                        ("UninstallString", f'"{exe}" --uninstall'),
                        ("QuietUninstallString", f'"{exe}" --uninstall /S')):
        set_value(UNINSTALL, name, value)
    for name, value in (("EstimatedSize", int(size_kb)), ("NoModify", 1), ("NoRepair", 1)):
        set_value(UNINSTALL, name, value, winreg.REG_DWORD)


def make_shortcut(exe):
    link = start_menu_link()
    os.makedirs(os.path.dirname(link), exist_ok=True)
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:HV_LINK);"
          "$s.TargetPath=$env:HV_EXE;$s.WorkingDirectory=Split-Path $env:HV_EXE;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   env={**os.environ, "HV_LINK": link, "HV_EXE": exe},
                   creationflags=0x08000000, capture_output=True, timeout=30)


def open_default_apps():
    os.startfile("ms-settings:defaultapps?registeredAppUser=" + APP_NAME.replace(" ", "%20"))


# ---------------------------------------------------------------- processes
def processes_in(folder):
    """(pid, path) of running programs started from `folder`, other than this one."""
    k32 = ctypes.windll.kernel32

    class Entry(ctypes.Structure):
        _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", ctypes.c_void_p),
                    ("module", W.DWORD), ("threads", W.DWORD), ("parent", W.DWORD), ("prio", ctypes.c_long),
                    ("flags", W.DWORD), ("name", ctypes.c_wchar * 260)]
    k32.CreateToolhelp32Snapshot.restype = W.HANDLE
    k32.OpenProcess.restype = W.HANDLE
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    folder = os.path.normcase(os.path.abspath(folder)) + os.sep
    found, e = [], Entry()
    e.size = ctypes.sizeof(Entry)
    ok = k32.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        if e.pid != os.getpid() and e.name.lower() == EXE_NAME.lower():
            h = k32.OpenProcess(0x1000, False, e.pid)            # QUERY_LIMITED_INFORMATION
            if h:
                buf, n = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) and \
                        os.path.normcase(buf.value).startswith(folder):
                    found.append(e.pid)
                k32.CloseHandle(h)
        ok = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return found


def stop_processes(pids):
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = W.HANDLE
    for pid in pids:
        h = k32.OpenProcess(0x0001 | 0x00100000, False, pid)   # TERMINATE | SYNCHRONIZE
        if h:
            k32.TerminateProcess(h, 0)
            k32.WaitForSingleObject(h, 5000)
            k32.CloseHandle(h)


def move_aside(path):
    """Moves a file that may be in use (the preview DLL inside File Explorer) out of the way.
    A loaded DLL can be renamed but not deleted; the copy in %TEMP% is harmless."""
    if not os.path.exists(path):
        return
    try:
        os.remove(path)
    except OSError:
        tmp = os.path.join(os.environ["TEMP"], f"heic_thumb_old_{os.getpid()}_{id(path)}.dll")
        try:
            os.replace(path, tmp)
        except OSError:
            pass


def restart_explorer():
    subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], creationflags=0x08000000, capture_output=True)
    import time
    time.sleep(1.5)
    if b"explorer.exe" not in subprocess.run(["tasklist", "/fi", "imagename eq explorer.exe"],
                                             capture_output=True, creationflags=0x08000000).stdout.lower():
        subprocess.Popen(["explorer.exe"])


# ---------------------------------------------------------------- uninstall
def message(text, flags=0x40):
    return ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, flags | 0x10000)   # MB_SETFOREGROUND


def uninstall_interactive():
    folder = app_dir()
    if "/S" not in sys.argv and message(f"Remove {APP_NAME} from this PC?", 0x24) != 6:   # Yes/No
        return
    stop_processes(processes_in(folder))
    unregister()
    move_aside(os.path.join(folder, DLL_NAME))
    # remove the folder once this program has exited
    subprocess.Popen(f'cmd /c ping -n 3 127.0.0.1 >nul & rmdir /s /q "{folder}"',
                     creationflags=0x08000000 | 0x00000008, close_fds=True)            # no window, detached
    if "/S" not in sys.argv:
        message(f"{APP_NAME} has been removed.\n\nPreviews it made stay in File Explorer until "
                "it restarts or you sign in again.")
