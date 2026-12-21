"""Builds HEIC Viewer.

    py build.py

Needs Python 3.12+ (with the packages in requirements.txt) and Rust (rustup, for the
File Explorer preview DLL). Results in dist/:
    HEIC-Viewer-Setup-<version>.exe     installer (per user, no admin rights)
    HEIC-Viewer-<version>-portable.zip  the same app without an installer
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC, BUILD, DIST = (os.path.join(ROOT, d) for d in ("src", "build", "dist"))
ICON = os.path.join(ROOT, "assets", "heic_viewer.ico")
sys.path.insert(0, SRC)
from version import APP_NAME, PUBLISHER, VERSION  # noqa: E402


def run(*cmd, **kw):
    print(">", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def version_file(name, description, original):
    nums = ", ".join((VERSION.split(".") + ["0"] * 4)[:4])
    path = os.path.join(BUILD, f"version_{name}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({nums}), prodvers=({nums})),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', '{PUBLISHER}'),
    StringStruct('FileDescription', '{description}'),
    StringStruct('FileVersion', '{VERSION}'),
    StringStruct('LegalCopyright', 'GPL-3.0-or-later'),
    StringStruct('OriginalFilename', '{original}'),
    StringStruct('ProductName', '{APP_NAME}'),
    StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""")
    return path


def pyinstaller(script, name, *extra, description, onefile=False):
    work = os.path.join(BUILD, "pyinstaller", name)
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
        "--onefile" if onefile else "--onedir", "--name", name, "--icon", ICON,
        "--add-data", f"{ICON}{os.pathsep}.", "--paths", SRC,
        "--version-file", version_file(name, description, name + ".exe"),
        "--workpath", work, "--specpath", work,
        "--distpath", DIST if onefile else os.path.join(BUILD, "app"), *extra, os.path.join(SRC, script))


def zip_folder(folder, out):
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _, files in os.walk(folder):
            for f in files:
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, folder))


def main():
    shutil.rmtree(BUILD, ignore_errors=True)
    os.makedirs(BUILD)
    os.makedirs(DIST, exist_ok=True)

    # 1. File Explorer preview DLL
    run("cargo", "build", "--release", "--manifest-path", os.path.join(ROOT, "thumbnailer", "Cargo.toml"),
        "--target-dir", os.path.join(BUILD, "cargo"))
    dll = os.path.join(BUILD, "cargo", "release", "heic_thumb.dll")

    # 2. The app (one folder: starts fast, and the DLL needs a fixed path to it)
    pyinstaller("heic_viewer.py", APP_NAME, "--collect-all", "pillow_heif",
                "--exclude-module", "setup_app", "--exclude-module", "ssl", "--exclude-module", "_ssl",
                "--exclude-module", "_hashlib", description=APP_NAME)
    app = os.path.join(BUILD, "app", APP_NAME)
    shutil.copy2(dll, app)
    for doc in ("LICENSE", "THIRD-PARTY-NOTICES.md"):
        shutil.copy2(os.path.join(ROOT, doc), app)

    # 3. Portable zip and the installer's payload (same contents)
    portable = os.path.join(DIST, f"HEIC-Viewer-{VERSION}-portable.zip")
    zip_folder(app, portable)
    payload = os.path.join(BUILD, "payload.zip")
    shutil.copy2(portable, payload)

    # 4. Installer: one EXE with the payload inside
    pyinstaller("setup_app.py", f"HEIC-Viewer-Setup-{VERSION}", "--add-data", f"{payload}{os.pathsep}.",
                "--exclude-module", "PIL", "--exclude-module", "numpy",
                description=f"{APP_NAME} Setup", onefile=True)

    for f in sorted(os.listdir(DIST)):
        print(f"{f}: {os.path.getsize(os.path.join(DIST, f)) / 2**20:.1f} MB")


if __name__ == "__main__":
    main()
