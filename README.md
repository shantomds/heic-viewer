# HEIC Viewer

A fast, free photo and video viewer for Windows 10 and 11 that opens **HEIC/HEIF photos** and plays
**HEVC (H.265) videos**, the formats iPhones use, **without buying Microsoft's HEVC Video Extensions**.
It also adds real **previews in File Explorer** for those files.

## Features

- **Opens iPhone photos and videos**: `.heic`, `.heif`, `.hif`, `.mov`, `.mp4`, `.hevc`, plus JPG, PNG,
  WebP, AVIF, GIF, BMP and TIFF.
- **File Explorer previews** for HEIC photos and HEVC videos, about 0.1 s per photo.
- **Windows 11 look**: follows your dark or light mode and accent colour.
- **Quick browsing**: ← / → go through the folder, and the next photo is prepared in advance.
- **Zoom and pan**: mouse wheel zooms towards the pointer, drag to move, double-click for 100%.
- **Video playback with sound**: play/pause, seek bar, mute, rotate.
- **Convert to JPG, PNG or PDF** (Ctrl+E): one image, many files, or a whole folder at once. When you
  convert several images to PDF you can make one combined multi-page PDF or a separate PDF for each.
- **Drag and drop**: drop a photo or video from File Explorer onto the window to open it.
- **Save a copy** as JPG, PNG or PDF, including the current frame of a video.
- **Update notice**: tells you when a newer version is on GitHub, with a one-click **Download**.
  It checks at most once a day; turn it off with `{"enabled": false}` in
  `%LOCALAPPDATA%\HEIC Viewer\update.json`.
- **No admin rights needed**: installs for the current user only.

## Install

1. Download `HEIC-Viewer-Setup-<version>.exe` from the [Releases](../../releases) page.
2. Run it. Windows SmartScreen may say *"Windows protected your PC"* because the installer isn't
   code-signed: click **More info → Run anyway**.
3. Click **Install**. To open photos and videos with a double-click, click **Default apps** at the
   end and choose HEIC Viewer for `.heic` and `.mov`. Windows only lets you make that choice yourself.

To remove it: **Settings → Apps → Installed apps → HEIC Viewer → Uninstall**.

**Portable version:** unzip `HEIC-Viewer-<version>-portable.zip` anywhere and run `HEIC Viewer.exe`.
For File Explorer previews and *Open with*, run `"HEIC Viewer.exe" --register` once, and
`--unregister` before deleting the folder.

Silent install: `HEIC-Viewer-Setup-<version>.exe /S` (optional `/D=C:\path`).
Silent uninstall: `"%LOCALAPPDATA%\Programs\HEIC Viewer\HEIC Viewer.exe" --uninstall /S`.

## Keyboard shortcuts

| Key | Action |
|---|---|
| ← / → | Previous / next file in the folder |
| Mouse wheel, + / - | Zoom |
| 0 / 1 | Fit to window / actual size |
| R / L | Rotate right / left |
| Space | Play / pause video |
| Shift + ← / → | Jump 10 s back / forward |
| M | Mute |
| Ctrl+O / Ctrl+S | Open / save a copy |
| Ctrl+E | Convert to JPG / PNG / PDF (one file or a batch) |
| F11, Esc | Full screen, leave full screen or close |

## How it works

| Part | File | What it does |
|---|---|---|
| Viewer | `src/heic_viewer.py` | The window (Tkinter), photo cache, zoom drawing and the Convert dialog |
| Convert | `src/convert.py` | Converts images to JPG / PNG / PDF, single or batch (no Tk, easy to test) |
| Update check | `src/update.py` | Asks GitHub for the latest release (cached daily); the viewer shows a notice bar |
| Video | `src/video.py` | Decodes video with FFmpeg (PyAV) and plays sound with PortAudio |
| Previews engine | `src/thumbs.py` | Makes preview pictures; `--serve` runs it as a warm helper process |
| Explorer add-on | `thumbnailer/lib.rs` | A small COM DLL (`IThumbnailProvider`) that File Explorer loads; it asks the helper for each picture |
| Windows setup | `src/integration.py` | File types, Default apps entry, previews, Start menu, uninstall entry (all per user) |
| Installer | `src/setup_app.py` | The setup program |

The Explorer add-on deliberately does no decoding itself. Explorer only runs tiny, crash-safe
code, and the heavy work happens in a separate helper process that closes after a minute idle.

## Build from source

Requirements: Windows 10/11, [Python 3.12+](https://www.python.org/) and
[Rust](https://rustup.rs/) (either the `gnu` or `msvc` toolchain).

```powershell
py -m pip install -r requirements.txt
py build.py
```

Results appear in `dist\`. To run from source without building: `py src\heic_viewer.py photo.heic`.

## License

[GPL-3.0-or-later](LICENSE). The download bundles FFmpeg, x264/x265, libheif and other libraries;
see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
