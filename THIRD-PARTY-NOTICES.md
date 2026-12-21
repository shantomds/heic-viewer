# Third-party software

The HEIC Viewer download includes the following software. Their licenses apply to those parts.

| Component | Used for | License |
|---|---|---|
| [Python](https://www.python.org/) 3.14 | runtime | PSF License |
| [Tcl/Tk](https://www.tcl.tk/) (via Python's tkinter) | windows and buttons | Tcl/Tk License (BSD-style) |
| [Pillow](https://python-pillow.github.io/) | image handling | MIT-CMU (HPND) |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | HEIC/HEIF photos | BSD-3-Clause |
| ↳ [libheif](https://github.com/strukturag/libheif) | HEIF container | LGPL-3.0 |
| ↳ [libde265](https://github.com/strukturag/libde265) | HEVC photo decoding | LGPL-3.0 |
| ↳ [x265](https://www.x265.org/) | HEVC encoder (linked by libheif, not used) | GPL-2.0-or-later |
| [PyAV](https://github.com/PyAV-Org/PyAV) | video playback | BSD-3-Clause |
| ↳ [FFmpeg](https://ffmpeg.org/) and its bundled libraries, including x264 and x265 | video decoding | GPL-2.0-or-later (this build) |
| [python-sounddevice](https://github.com/spatialaudio/python-sounddevice) / [PortAudio](https://www.portaudio.com/) | video sound | MIT |
| [NumPy](https://numpy.org/) | audio buffers | BSD-3-Clause |
| [PyInstaller](https://pyinstaller.org/) bootloader | packaging | GPL-2.0 with bootloader exception |

Because the FFmpeg and x265 builds used are GPL-licensed, the HEIC Viewer download as a whole is
distributed under the GNU General Public License, version 3 or later (see `LICENSE`). The source
code for every component is available at the links above; the exact versions used are listed in
`requirements.txt`.

HEVC (H.265) is covered by patents in some countries. HEIC Viewer only decodes it, for personal
viewing. Check your local rules before distributing it commercially.
