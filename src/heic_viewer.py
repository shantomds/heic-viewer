"""HEIC Viewer - views HEIC/HEIF photos and plays HEVC (H.265) videos on Windows.

Usage:  "HEIC Viewer.exe" [file]      or      pythonw heic_viewer.py [file]
        "HEIC Viewer.exe" --serve     (helper for the File Explorer extension, see thumbs.py)
        "HEIC Viewer.exe" --register | --unregister | --uninstall   (see integration.py)

Photos:  + / - or wheel zoom · 0 fit · 1 actual size · drag to pan · double-click zoom
Videos:  Space play/pause · Shift+Left/Right seek 10 s · M mute · click the bar to seek
Both:    Left/Right previous/next file in folder · R / L rotate · Ctrl+S save a copy
         (for a video: the current frame) · Ctrl+O open · F11 full screen · Esc exit
"""
import ctypes
import os
import sys
import threading
import time

import thumbs
from thumbs import IMAGE_EXTS, VIDEO_EXTS

EXTS = IMAGE_EXTS | VIDEO_EXTS
ICON_FONT = "Segoe Fluent Icons"
# Segoe Fluent Icons code points
G_OPEN, G_SAVE, G_ROTATE, G_FULL, G_UNFULL = "\ue8e5", "\ue74e", "\ue7ad", "\ue740", "\ue73f"
G_IN, G_OUT, G_FIT, G_PREV, G_NEXT = "\ue8a3", "\ue71f", "\ue9a6", "\ue76b", "\ue76c"
G_PLAY, G_PAUSE, G_VOL, G_MUTE = "\ue768", "\ue769", "\ue767", "\ue74f"

from win11 import style_title_bar, system_theme  # noqa: E402


def fmt_time(t):
    t = max(0, int(t))
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


# ---------------------------------------------------------------- photos
class Photo:
    """A decoded photo plus half/quarter/eighth-size copies, so zoomed-out drawing is cheap."""

    def __init__(self, img):
        self.levels = [img]
        while len(self.levels) < 4 and min(self.levels[-1].size) > 256:
            self.levels.append(self.levels[-1].reduce(2))

    @property
    def full(self):
        return self.levels[0]

    @classmethod
    def open(cls, path):
        from PIL import Image, ImageOps
        img = ImageOps.exif_transpose(Image.open(path))
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() or "transparency" in img.info else "RGB")
        img.load()
        return cls(img)

    def rotated(self, deg):
        from PIL import Image
        op = Image.Transpose.ROTATE_90 if deg == 90 else Image.Transpose.ROTATE_270
        new = Photo.__new__(Photo)
        new.levels = [lv.transpose(op) for lv in self.levels]
        return new

    def crop(self, box, size, scale, best):
        """The part `box` (full-size pixels) of the photo, drawn at `size`."""
        from PIL import Image
        lv = 0
        while lv + 1 < len(self.levels) and scale * 2 ** (lv + 1) <= 1:
            lv += 1
        src = self.levels[lv]
        kx, ky = src.width / self.full.width, src.height / self.full.height
        box = (max(0, box[0] * kx), max(0, box[1] * ky),
               min(src.width, box[2] * kx), min(src.height, box[3] * ky))
        how = (Image.Resampling.NEAREST if scale >= 3 else
               Image.Resampling.LANCZOS if best else Image.Resampling.BILINEAR)
        return src.resize(size, how, box=box)


class PhotoCache:
    """Decodes photos on background threads and keeps the neighbours ready."""

    def __init__(self):
        from concurrent.futures import ThreadPoolExecutor
        self.pool = ThreadPoolExecutor(2)
        self.jobs = {}

    def get(self, path):
        if path not in self.jobs:
            self.jobs[path] = self.pool.submit(Photo.open, path)
        return self.jobs[path]

    def keep(self, paths):
        for p in [p for p in self.jobs if p not in paths]:
            self.jobs.pop(p).cancel()

    def close(self):
        self.keep(())
        self.pool.shutdown(wait=False, cancel_futures=True)


# ---------------------------------------------------------------- window
def make_ui():
    """Defined in a function so that the --serve helper never loads Tk."""
    import tkinter as tk
    from tkinter import filedialog, messagebox
    from tkinter import font as tkfont

    class IconButton(tk.Canvas):
        """Flat Windows 11 style button: an icon with a rounded highlight and a tooltip."""

        def __init__(self, parent, ui, glyph, tip, command):
            self.w, self.h = ui.px(40), ui.px(36)
            super().__init__(parent, width=self.w, height=self.h, bg=ui.t["bg"], highlightthickness=0)
            self.ui, self.tip, self.command = ui, tip, command
            self.enabled, self.popup, self.timer = True, None, None
            r, m = ui.px(5), ui.px(2)
            a, b, c, d = m, m, self.w - m, self.h - m
            pts = [a + r, b, c - r, b, c, b, c, b + r, c, d - r, c, d, c - r, d, a + r, d, a, d, a, d - r, a, b + r, a, b]
            self.back = self.create_polygon(pts, smooth=True, fill=ui.t["bg"], outline="")
            self.icon = self.create_text(self.w // 2, self.h // 2, text=glyph, fill=ui.t["fg"], font=ui.icon_font)
            self.bind("<Enter>", self.enter)
            self.bind("<Leave>", self.leave)
            self.bind("<ButtonPress-1>", lambda e: self.shade("press"))
            self.bind("<ButtonRelease-1>", self.release)

        def shade(self, name):
            self.itemconfig(self.back, fill=self.ui.t[name if self.enabled else "bg"])

        def set(self, glyph=None, enabled=None):
            if glyph:
                self.itemconfig(self.icon, text=glyph)
            if enabled is not None and enabled != self.enabled:
                self.enabled = enabled
                self.itemconfig(self.icon, fill=self.ui.t["fg" if enabled else "off"])
                if not enabled:
                    self.shade("bg")

        def enter(self, _):
            self.shade("hover")
            self.timer = self.after(500, self.show_tip)

        def leave(self, _=None):
            self.shade("bg")
            if self.timer:
                self.after_cancel(self.timer)
                self.timer = None
            if self.popup:
                self.popup.destroy()
                self.popup = None

        def release(self, e):
            inside = 0 <= e.x < self.w and 0 <= e.y < self.h
            self.leave()
            if inside:
                self.shade("hover")
                if self.enabled:
                    self.command()

        def show_tip(self):
            self.timer = None
            t = self.ui.t
            self.popup = p = tk.Toplevel(self, bg=t["track"])
            p.overrideredirect(True)
            p.attributes("-topmost", True)
            tk.Label(p, text=self.tip, bg=t["hover"], fg=t["fg"], font=self.ui.small_font,
                     padx=self.ui.px(8), pady=self.ui.px(4)).pack(padx=1, pady=1)
            p.update_idletasks()
            x = self.winfo_rootx() + (self.w - p.winfo_reqwidth()) // 2
            y = self.winfo_rooty() + self.h + self.ui.px(4)
            if y + p.winfo_reqheight() > self.winfo_screenheight() - self.ui.px(48):
                y = self.winfo_rooty() - p.winfo_reqheight() - self.ui.px(4)
            p.geometry(f"+{max(0, x)}+{y}")

    class Viewer:
        def __init__(self, root, path=None):
            self.root = root
            self.files, self.index = [], -1
            self.photo = None
            self.player = None
            self.pending = None         # path being decoded
            self.cache = PhotoCache()
            self.tk_img = self.item = None
            self.zoom = None            # None = fit to window
            self.offset = [0.0, 0.0]
            self.drag = None
            self.fullscreen = False
            self.sharpen = self.draw_job = None
            self.last_ui = 0.0

            self.scale = root.winfo_fpixels("1i") / 96
            self.t = t = system_theme()
            families = tkfont.families()
            text = "Segoe UI Variable Text" if "Segoe UI Variable Text" in families else "Segoe UI"
            self.icon_font = (ICON_FONT if ICON_FONT in families else "Segoe MDL2 Assets", 12)
            self.small_font = (text, 9)

            root.title("HEIC Viewer")
            w = min(self.px(1200), root.winfo_screenwidth() * 9 // 10)
            h = min(self.px(800), root.winfo_screenheight() * 8 // 10)
            root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
            root.minsize(self.px(560), self.px(360))
            root.configure(bg=t["bg"])

            self.top = tk.Frame(root, bg=t["bg"])
            self.bottom = tk.Frame(root, bg=t["bg"])
            self.canvas = tk.Canvas(root, bg=t["view"], highlightthickness=0)
            self.bar = tk.Canvas(root, height=self.px(16), bg=t["bg"], highlightthickness=0, cursor="hand2")
            self.layout()

            def button(parent, glyph, tip, cmd, side="left"):
                b = IconButton(parent, self, glyph, tip, cmd)
                b.pack(side=side, padx=self.px(1), pady=self.px(4))
                return b
            button(self.top, G_OPEN, "Open (Ctrl+O)", self.open_dialog)
            self.b_save = button(self.top, G_SAVE, "Save a copy (Ctrl+S)", self.save_as)
            self.b_rotate = button(self.top, G_ROTATE, "Rotate (R)", lambda: self.rotate(-90))
            self.b_full = button(self.top, G_FULL, "Full screen (F11)", self.toggle_fullscreen, "right")
            self.b_prev = button(self.bottom, G_PREV, "Previous (Left)", lambda: self.step(-1))
            self.b_next = button(self.bottom, G_NEXT, "Next (Right)", lambda: self.step(1))
            self.b_play = button(self.bottom, G_PAUSE, "Play or pause (Space)", self.toggle_play)
            self.b_mute = button(self.bottom, G_VOL, "Mute (M)", self.toggle_mute)
            self.info = tk.Label(self.bottom, bg=t["bg"], fg=t["dim"], font=self.small_font, anchor="w")
            self.info.pack(side="left", padx=self.px(10))
            self.b_in = button(self.bottom, G_IN, "Zoom in (+)", lambda: self.zoom_by(1.25), "right")
            self.pct = tk.Label(self.bottom, bg=t["bg"], fg=t["fg"], font=self.small_font, width=6)
            self.pct.pack(side="right")
            self.b_out = button(self.bottom, G_OUT, "Zoom out (-)", lambda: self.zoom_by(0.8), "right")
            self.b_fit = button(self.bottom, G_FIT, "Fit to window (0)", lambda: self.set_zoom(None), "right")

            for keys, fn in {
                ("<Control-o>",): self.open_dialog, ("<Control-s>",): self.save_as,
                ("<Left>",): lambda: self.step(-1), ("<Right>",): lambda: self.step(1),
                ("<Shift-Left>",): lambda: self.seek_by(-10), ("<Shift-Right>",): lambda: self.seek_by(10),
                ("<space>",): self.toggle_play, ("m",): self.toggle_mute,
                ("<plus>", "<equal>", "<KP_Add>"): lambda: self.zoom_by(1.25),
                ("<minus>", "<KP_Subtract>"): lambda: self.zoom_by(0.8),
                ("0",): lambda: self.set_zoom(None), ("1",): lambda: self.set_zoom(1.0),
                ("r",): lambda: self.rotate(-90), ("l",): lambda: self.rotate(90),
                ("<F11>",): self.toggle_fullscreen, ("<Escape>",): self.escape,
            }.items():
                for k in keys:
                    root.bind(k, lambda e, fn=fn: fn())
            c = self.canvas
            c.bind("<Configure>", lambda e: self.on_resize())
            c.bind("<MouseWheel>", lambda e: self.zoom_by(1.2 ** (e.delta / 120), (e.x, e.y)))
            c.bind("<ButtonPress-1>", self.press)
            c.bind("<B1-Motion>", self.do_drag)
            c.bind("<Double-Button-1>", self.double_click)
            self.bar.bind("<Button-1>", self.bar_seek)
            self.bar.bind("<B1-Motion>", self.bar_seek)
            root.protocol("WM_DELETE_WINDOW", self.quit)

            self.refresh_buttons()
            if path:
                self.load_path(path)
            self.tick()
            # load the video engine in the background so the first video opens quickly
            threading.Thread(target=self.warm_up, daemon=True).start()

        def px(self, n):
            return round(n * self.scale)

        @staticmethod
        def warm_up():
            time.sleep(0.7)
            try:
                import video  # noqa: F401
            except Exception:
                pass

        def layout(self):
            for w in (self.top, self.bottom, self.bar, self.canvas):
                w.pack_forget()
            if not self.fullscreen:
                self.top.pack(fill="x", side="top", padx=self.px(6))
                self.bottom.pack(fill="x", side="bottom", padx=self.px(6))
            if self.player:
                self.bar.pack(fill="x", side="bottom")
            self.canvas.pack(fill="both", expand=True)

        def refresh_buttons(self):
            photo, video, many = self.photo is not None, self.player is not None, len(self.files) > 1
            self.b_save.set(enabled=photo or video)
            self.b_rotate.set(enabled=photo or video)
            for b in (self.b_in, self.b_out, self.b_fit):
                b.set(enabled=photo)
            self.b_prev.set(enabled=many)
            self.b_next.set(enabled=many)
            for b in (self.b_play, self.b_mute):
                b.set(enabled=video)

        # ---------- files ----------
        def open_dialog(self):
            def pat(exts):
                return " ".join("*" + x for x in sorted(exts))
            path = filedialog.askopenfilename(
                title="Open photo or video",
                filetypes=[("Photos and videos", pat(EXTS)), ("Photos", pat(IMAGE_EXTS)),
                           ("Videos", pat(VIDEO_EXTS)), ("All files", "*.*")])
            if path:
                self.load_path(path)

        def load_path(self, path):
            path = os.path.abspath(path)
            self.files, self.index = [path], 0
            self.load_current()                     # show the photo first, list the folder after
            self.root.after(1, lambda: self.list_folder(path))

        def list_folder(self, path):
            if self.current() != path:
                return
            files = thumbs.list_media(os.path.dirname(path), EXTS)
            match = [i for i, f in enumerate(files) if f.lower() == path.lower()]
            if match:
                self.files, self.index = files, match[0]
                self.files[self.index] = path
            self.prepare_neighbours()
            self.refresh_buttons()
            self.update_info()

        def current(self):
            return self.files[self.index] if self.files else None

        def stop_video(self):
            if self.player is not None:
                self.player.close()
                self.player = None
                self.layout()

        def prepare_neighbours(self):
            n, paths = len(self.files), [self.current()]
            for d in (1, -1):
                p = self.files[(self.index + d) % n]
                if os.path.splitext(p)[1].lower() in IMAGE_EXTS and p not in paths:
                    paths.append(p)
            self.cache.keep(paths)
            for p in paths[1:]:
                self.cache.get(p)

        def load_current(self):
            self.stop_video()
            path = self.current()
            self.root.title(f"{os.path.basename(path)} - HEIC Viewer")
            self.pending = None
            if os.path.splitext(path)[1].lower() in VIDEO_EXTS:
                self.photo = None
                self.clear()
                try:
                    from video import VideoPlayer
                    self.player = VideoPlayer(path, self.canvas_size())
                except Exception as exc:
                    self.show_message(f"Can't play {os.path.basename(path)}", exc)
                self.layout()
            else:
                self.pending = path             # the old photo stays up until this one is ready
                self.cache.get(path)
                self.check_pending()
            self.refresh_buttons()
            self.update_info()

        def check_pending(self):
            job = self.cache.get(self.pending)
            if not job.done():
                return
            path, self.pending = self.pending, None
            self.zoom, self.offset = None, [0.0, 0.0]
            try:
                self.photo = job.result()
            except Exception as exc:
                self.photo = None
                self.show_message(f"Can't open {os.path.basename(path)}", exc)
            else:
                self.draw(best=False)      # sharpened a moment later
            if len(self.files) > 1:
                self.prepare_neighbours()
            self.refresh_buttons()
            self.update_info()

        def step(self, d):
            if len(self.files) > 1:
                self.index = (self.index + d) % len(self.files)
                self.load_current()

        def save_as(self):
            img = self.player.last_img if self.player else self.photo and self.photo.full
            if img is None:
                return
            base = os.path.splitext(os.path.basename(self.current()))[0]
            if self.player:
                base += f"_{fmt_time(self.player.clock()).replace(':', '-')}"
            out = filedialog.asksaveasfilename(
                title="Save a copy", initialfile=base + ".jpg", defaultextension=".jpg",
                initialdir=os.path.dirname(self.current()), filetypes=[("JPEG", "*.jpg"), ("PNG", "*.png")])
            if not out:
                return
            try:
                if out.lower().endswith((".jpg", ".jpeg")):
                    img.convert("RGB").save(out, "JPEG", quality=95)
                else:
                    img.save(out)
                self.info.config(text=f"Saved {os.path.basename(out)}")
            except Exception as exc:
                messagebox.showerror("Couldn't save", str(exc))

        # ---------- main loop ----------
        def tick(self):
            p = self.player
            if p is not None:
                img = p.next_frame()
                if img is not None:
                    self.show_frame(img)
                if p.error and p.last_img is None:
                    self.show_message("Can't play this video", p.error)
                now = time.perf_counter()
                if now - self.last_ui > 0.1:
                    self.last_ui = now
                    self.update_video_ui()
            elif self.pending:
                self.check_pending()
            self.root.after(5 if p else 8 if self.pending else 60, self.tick)

        # ---------- video ----------
        def show_frame(self, img):
            cw, ch = self.canvas_size()
            if self.item and self.tk_img and (self.tk_img.width(), self.tk_img.height()) == img.size:
                self.tk_img.paste(img)          # much cheaper than a new image per frame
                self.canvas.coords(self.item, cw // 2, ch // 2)
            else:
                self.put(img, cw // 2, ch // 2, "center")

        def update_video_ui(self):
            p = self.player
            pos = min(max(p.clock(), 0), p.duration or 0)
            self.b_play.set(G_PLAY if p.paused else G_PAUSE)
            self.b_mute.set(G_MUTE if p.muted else G_VOL)
            self.update_info(f"{fmt_time(pos)} / {fmt_time(p.duration)}")
            b, m, y, r = self.bar, self.px(14), self.px(8), self.px(2)
            w = max(1, b.winfo_width() - 2 * m)
            x = m + w * (pos / p.duration if p.duration else 0)
            k = self.px(6)
            b.delete("all")
            b.create_line(m, y, m + w, y, fill=self.t["track"], width=2 * r, capstyle="round")
            b.create_line(m, y, x, y, fill=self.t["accent"], width=2 * r, capstyle="round")
            b.create_oval(x - k, y - k, x + k, y + k, fill=self.t["accent"], outline=self.t["bg"], width=r)

        def bar_seek(self, e):
            p, m = self.player, self.px(14)
            if p and p.duration:
                f = (e.x - m) / max(1, self.bar.winfo_width() - 2 * m)
                p.seek(min(1.0, max(0.0, f)) * p.duration)

        def seek_by(self, s):
            if self.player:
                self.player.seek(self.player.clock() + s)

        def toggle_play(self):
            p = self.player
            if p is None:
                return
            if p.ended:
                p.seek(0)
                p.set_paused(False)
            else:
                p.set_paused(not p.paused)
            self.update_video_ui()

        def toggle_mute(self):
            if self.player:
                self.player.muted = not self.player.muted
                self.update_video_ui()

        # ---------- drawing ----------
        def canvas_size(self):
            return max(self.canvas.winfo_width(), 64), max(self.canvas.winfo_height(), 64)

        def clear(self):
            self.canvas.delete("all")
            self.item = self.tk_img = None

        def put(self, img, x, y, anchor):
            from PIL import ImageTk
            new = ImageTk.PhotoImage(img)
            if self.item:
                self.canvas.itemconfig(self.item, image=new, anchor=anchor)
                self.canvas.coords(self.item, x, y)
            else:
                self.canvas.delete("all")
                self.item = self.canvas.create_image(x, y, image=new, anchor=anchor)
            self.tk_img = new

        def on_resize(self):
            if self.player:
                self.player.target = self.canvas_size()
                if self.player.last_img is not None:
                    self.show_frame(self.player.last_img)
            elif self.photo:
                self.redraw_soon()
            elif not self.files:
                self.show_message("Open a photo or video", "Press Ctrl+O or click here")

        def fit_scale(self):
            cw, ch = self.canvas_size()
            w, h = self.photo.full.size
            return min(cw / w, ch / h, 1.0)

        def current_scale(self):
            return self.fit_scale() if self.zoom is None else self.zoom

        def set_zoom(self, z, at=None):
            if self.photo is None:
                return
            old = self.current_scale()
            if z is not None:
                z = max(min(0.05, self.fit_scale()), min(16.0, z))
                cw, ch = self.canvas_size()
                ax, ay = (at[0] - cw / 2, at[1] - ch / 2) if at else (0, 0)
                k = z / old                     # keep the point under the mouse where it is
                self.offset = [ax - (ax - self.offset[0]) * k, ay - (ay - self.offset[1]) * k]
            else:
                self.offset = [0.0, 0.0]
            self.zoom = z
            self.redraw_soon()

        def zoom_by(self, f, at=None):
            if self.photo is not None:
                self.set_zoom(self.current_scale() * f, at)

        def double_click(self, e):
            if self.photo is not None:
                self.set_zoom(1.0 if self.zoom is None and self.fit_scale() < 1 else None, (e.x, e.y))
            elif self.player:
                self.toggle_fullscreen()

        def rotate(self, deg):
            if self.player:
                self.player.user_rot = (self.player.user_rot + deg) % 360
                self.player.seek(self.player.clock())    # re-decode with the new rotation
            elif self.photo is not None:
                self.photo = self.photo.rotated(deg)
                self.offset = [0.0, 0.0]
                self.draw()
                self.update_info()

        def press(self, e):
            self.drag = (e.x, e.y)
            if not self.files:
                self.open_dialog()

        def do_drag(self, e):
            if self.drag and self.photo is not None:
                self.offset[0] += e.x - self.drag[0]
                self.offset[1] += e.y - self.drag[1]
                self.drag = (e.x, e.y)
                self.redraw_soon()

        def redraw_soon(self):
            """Draw quickly while things move (once per batch of events), then sharpen."""
            if self.draw_job is None:
                self.draw_job = self.root.after_idle(lambda: self.draw(best=False))

        def draw(self, best=True):
            for job in (self.draw_job, self.sharpen):
                if job is not None:
                    self.root.after_cancel(job)
            self.draw_job = self.sharpen = None
            if self.photo is None:
                return
            s = self.current_scale()
            (cw, ch), (w, h) = self.canvas_size(), self.photo.full.size
            dw, dh = w * s, h * s
            for i, (d, c) in enumerate(((dw, cw), (dh, ch))):      # never drag the photo out of view
                lim = max(0.0, (d - c) / 2)
                self.offset[i] = max(-lim, min(lim, self.offset[i]))
            left, top = (cw - dw) / 2 + self.offset[0], (ch - dh) / 2 + self.offset[1]
            x0, y0 = max(0, round(left)), max(0, round(top))
            x1, y1 = min(cw, round(left + dw)), min(ch, round(top + dh))
            size = (max(1, x1 - x0), max(1, y1 - y0))
            box = ((x0 - left) / s, (y0 - top) / s, (x0 - left + size[0]) / s, (y0 - top + size[1]) / s)
            self.put(self.photo.crop(box, size, s, best), x0, y0, "nw")
            self.pct.config(text=f"{s * 100:.0f}%")
            if not best:
                self.sharpen = self.root.after(120, self.draw)

        def update_info(self, extra=None):
            if not self.files:
                return
            parts = [os.path.basename(self.current())]
            if len(self.files) > 1:
                parts.insert(0, f"{self.index + 1} of {len(self.files)}")
            if extra:
                parts.append(extra)
            elif self.photo is not None and not self.pending:
                parts.append("{} x {}".format(*self.photo.full.size))
            self.info.config(text="     ".join(parts))
            if self.photo is None:
                self.pct.config(text="")

        def show_message(self, title, detail=""):
            self.clear()
            cw, ch = self.canvas_size()
            self.canvas.create_text(cw // 2, ch // 2 - self.px(14), text=title, fill=self.t["fg"],
                                    font=(self.small_font[0], 15))
            self.canvas.create_text(cw // 2, ch // 2 + self.px(16), text=str(detail), fill=self.t["dim"],
                                    font=(self.small_font[0], 10), width=cw * 3 // 4, justify="center")

        def toggle_fullscreen(self):
            self.fullscreen = not self.fullscreen
            self.root.attributes("-fullscreen", self.fullscreen)
            self.canvas.config(bg="#000000" if self.fullscreen else self.t["view"])
            self.layout()

        def escape(self):
            self.toggle_fullscreen() if self.fullscreen else self.quit()

        def quit(self):
            self.root.withdraw()                    # feels instant
            if self.player:
                self.player.close()
            self.cache.close()
            self.root.destroy()

    return tk, Viewer


def main():
    if sys.argv[1:] == ["--serve"]:
        thumbs.serve()
        return
    if len(sys.argv) >= 2 and sys.argv[1] in ("--register", "--unregister", "--uninstall"):
        import integration
        {"--register": integration.register, "--unregister": integration.unregister,
         "--uninstall": integration.uninstall_interactive}[sys.argv[1]]()
        return
    if len(sys.argv) == 5 and sys.argv[1] == "--thumb":   # one-shot form used by version 1 of the DLL
        import pillow_heif
        pillow_heif.register_heif_opener()
        try:
            data = thumbs.thumbnail(sys.argv[2], sys.argv[3])
            with open(sys.argv[4], "wb") as f:
                f.write(data)
        except Exception:
            sys.exit(1)
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp on high-DPI screens
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HEICViewer.App")
    except Exception:
        pass
    import pillow_heif
    pillow_heif.register_heif_opener()
    tk, Viewer = make_ui()
    root = tk.Tk()
    root.withdraw()                                 # no white flash while the window is built
    icon = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "heic_viewer.ico")
    if os.path.exists(icon):
        try:
            root.iconbitmap(default=icon)
        except Exception:
            pass
    Viewer(root, sys.argv[1] if len(sys.argv) > 1 else None)
    root.update_idletasks()
    style_title_bar(root, system_theme())
    root.deiconify()
    root.mainloop()
    os._exit(0)                                     # don't wait for a photo still decoding


if __name__ == "__main__":
    main()
