"""Thumbnail engine shared by the File Explorer extension (heic_thumb.dll) and the viewer.

serve() is the long-lived helper: the DLL starts one `HEIC Viewer.exe --serve` and talks to it
over stdin/stdout, so the start-up cost is paid once rather than per file.
  request : "<size>\\t<path>\\n" in UTF-8
  response: <u32 width><u32 height> + BGRA pixels, or width = height = 0 on failure
While a folder is being read in order it prepares the next few files in the background.
It exits after IDLE_EXIT seconds without work, or as soon as its parent goes away.
"""
import os
import re
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

IMAGE_EXTS = {".heic", ".heif", ".hif", ".avif", ".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
VIDEO_EXTS = {".hevc", ".h265", ".265", ".mov", ".mp4", ".m4v", ".mkv", ".3gp"}
# only what the extension is registered for is worth preparing ahead
SHELL_EXTS = {".heic", ".heif", ".hif", ".mov", ".mp4", ".m4v", ".hevc", ".h265"}
IDLE_EXIT = 60
AHEAD = 3
FAILED = struct.pack("<II", 0, 0)


def natural_key(name):
    """Sorts like File Explorer: IMG_9 before IMG_10."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", name.lower()) if p]


def list_media(folder, exts):
    try:
        names = [n for n in os.listdir(folder) if os.path.splitext(n)[1].lower() in exts]
    except OSError:
        return []
    return [os.path.join(folder, n) for n in sorted(names, key=natural_key)]


def video_frame(src, size):
    import av
    with av.open(src) as c:
        vs = c.streams.video[0]
        vs.codec_context.thread_type = "AUTO"
        dur = c.duration / av.time_base if c.duration else 0
        target = min(1.0, dur / 3) if dur > 2 else 0.0   # skip black fade-ins
        if target:
            c.seek(int(target * av.time_base), backward=True)
        frame = None
        for n, f in enumerate(c.decode(vs)):       # seek lands on a keyframe; decode up to the target
            frame = f
            if f.time is None or f.time >= target or n > 300:
                break
        if frame is None:
            raise ValueError("no video frames")
        rot = int(round(getattr(frame, "rotation", 0) / 90)) * 90 % 360
        s = min(1.0, size * 2 / max(frame.width, frame.height))   # cheap pre-scale in FFmpeg
        img = frame.reformat(width=max(2, int(frame.width * s)) & ~1,
                             height=max(2, int(frame.height * s)) & ~1, format="rgb24").to_image()
        return img.rotate(rot, expand=True) if rot else img


def thumbnail(src, size):
    """Returns <u32 width><u32 height> + BGRA pixels."""
    from PIL import Image, ImageOps
    size = max(16, int(size))
    if os.path.splitext(src)[1].lower() in VIDEO_EXTS:
        img = video_frame(src, size)
    else:
        img = Image.open(src)
        img.draft("RGB", (size * 2, size * 2))         # speeds up JPEGs; ignored by other formats
        # shrink first, then rotate the small copy rather than 12 MP
        img.thumbnail((size, size), Image.Resampling.LANCZOS, reducing_gap=3.0)
        img = ImageOps.exif_transpose(img)
    img.thumbnail((size, size), Image.Resampling.LANCZOS)
    has_alpha = "A" in img.getbands() or "transparency" in img.info
    img = img.convert("RGBA")
    if has_alpha:
        img = Image.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, 255)), img)
    return struct.pack("<II", *img.size) + img.tobytes("raw", "BGRA")


def _safe_thumbnail(src, size):
    try:
        mtime = os.stat(src).st_mtime_ns
        return mtime, thumbnail(src, size)
    except Exception:
        return 0, FAILED


def serve():
    import ctypes
    import msvcrt
    import pillow_heif
    pillow_heif.register_heif_opener()
    pillow_heif.options.DECODE_THREADS = 2      # best total speed with AHEAD files at once

    k32 = ctypes.windll.kernel32
    k32.GetStdHandle.restype = ctypes.c_void_p
    inp = os.fdopen(msvcrt.open_osfhandle(k32.GetStdHandle(-10), os.O_RDONLY | os.O_BINARY), "rb")
    out = os.fdopen(msvcrt.open_osfhandle(k32.GetStdHandle(-11), os.O_BINARY), "wb")

    pool = ThreadPoolExecutor(AHEAD)
    ready = {}                    # (path, size) -> (future, time queued)
    listing = {"folder": None, "files": [], "at": 0.0}
    last = {"path": None, "used": time.monotonic(), "busy": False}

    def watchdog():
        while True:
            time.sleep(5)
            if not last["busy"] and time.monotonic() - last["used"] > IDLE_EXIT:
                os._exit(0)
    threading.Thread(target=watchdog, daemon=True).start()

    def files_in(folder):
        now = time.monotonic()
        if listing["folder"] != folder or now - listing["at"] > 30:
            listing.update(folder=folder, files=list_media(folder, SHELL_EXTS), at=now)
        return listing["files"]

    def look_ahead(path, size):
        """Prepare the next files, but only while requests really follow the folder order."""
        prev, last["path"] = last["path"], path
        if not prev or os.path.dirname(prev) != os.path.dirname(path):
            return
        files = files_in(os.path.dirname(path))
        try:
            i, j = files.index(path), files.index(prev)
        except ValueError:
            return
        if not 0 < abs(i - j) <= AHEAD:
            return
        step = 1 if i > j else -1
        now = time.monotonic()
        for key in [k for k, (_, at) in ready.items() if now - at > 30]:
            ready.pop(key)[0].cancel()
        for n in range(1, AHEAD + 1):
            k = i + step * n
            if 0 <= k < len(files) and (files[k], size) not in ready:
                ready[(files[k], size)] = (pool.submit(_safe_thumbnail, files[k], size), now)

    for line in inp:
        last["busy"] = True
        data = FAILED
        try:
            size, path = line.decode("utf-8").rstrip("\r\n").split("\t", 1)
            size = int(size)
            hit = ready.pop((path, size), None)
            look_ahead(path, size)
            if hit:
                mtime, data = hit[0].result()
                if data is FAILED or mtime != os.stat(path).st_mtime_ns:   # changed meanwhile
                    hit = None
            if not hit:
                data = _safe_thumbnail(path, size)[1]
        except Exception:
            data = FAILED
        out.write(data)
        out.flush()
        last["used"], last["busy"] = time.monotonic(), False
    os._exit(0)
