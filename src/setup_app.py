"""HEIC Viewer Setup: installs the app for the current user (no administrator rights).

    HEIC-Viewer-Setup.exe            window with options
    HEIC-Viewer-Setup.exe /S         silent install with the default options
    HEIC-Viewer-Setup.exe /S /D=dir  silent install into another folder

The app itself travels inside this EXE as payload.zip (added by build.ps1).
"""
import os
import shutil
import sys
import threading
import zipfile

import integration
from version import APP_NAME, VERSION


def payload():
    return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "payload.zip")


def install(folder, previews=True, shortcut=True, progress=lambda f: None):
    """Copies the app to `folder` and registers it. Returns the installed exe path."""
    integration.stop_processes(integration.processes_in(folder))   # an older copy, or its preview helper
    os.makedirs(folder, exist_ok=True)
    integration.move_aside(os.path.join(folder, integration.DLL_NAME))   # may be loaded in File Explorer
    shutil.rmtree(os.path.join(folder, "_internal"), ignore_errors=True)   # no files left from old versions
    with zipfile.ZipFile(payload()) as z:
        items = z.infolist()
        total = sum(i.file_size for i in items) or 1
        done = 0
        for i in items:
            z.extract(i, folder)
            done += i.file_size
            progress(done / total)
    size_kb = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(folder) for f in fs) // 1024
    integration.register(folder, previews=previews, shortcut=shortcut)
    integration.add_uninstall_entry(folder, size_kb)
    return os.path.join(folder, integration.EXE_NAME)


def silent(args):
    folder = next((a[3:] for a in args if a.upper().startswith("/D=")), integration.default_install_dir())
    try:
        install(os.path.abspath(folder))
    except Exception as exc:
        sys.stderr.write(f"Install failed: {exc}\n")
        sys.exit(1)


def window():
    import ctypes
    import tkinter as tk
    from tkinter import filedialog, ttk
    from win11 import style_title_bar, system_theme

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    root.withdraw()
    t = system_theme()
    px = root.winfo_fpixels("1i") / 96
    font = "Segoe UI Variable Text" if "Segoe UI Variable Text" in root.tk.call("font", "families") else "Segoe UI"
    root.title(f"{APP_NAME} Setup")
    w, h = int(520 * px), int(380 * px)
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    root.resizable(False, False)
    root.configure(bg=t["bg"])
    icon = os.path.join(getattr(sys, "_MEIPASS", ""), "heic_viewer.ico")
    if os.path.exists(icon):
        root.iconbitmap(default=icon)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Horizontal.TProgressbar", background=t["accent"], troughcolor=t["track"],
                    bordercolor=t["bg"], lightcolor=t["accent"], darkcolor=t["accent"], thickness=int(4 * px))

    pad = int(28 * px)
    body = tk.Frame(root, bg=t["bg"])
    body.pack(fill="both", expand=True, padx=pad, pady=(pad, 0))
    tk.Label(body, text=APP_NAME, bg=t["bg"], fg=t["fg"], font=(font, 20, "bold"), anchor="w").pack(fill="x")
    tk.Label(body, text=f"Version {VERSION}  ·  HEIC/HEIF photos and HEVC videos, without extra codecs",
             bg=t["bg"], fg=t["dim"], font=(font, 10), anchor="w").pack(fill="x", pady=(0, int(18 * px)))

    folder = tk.StringVar(value=integration.default_install_dir())
    previews = tk.BooleanVar(value=True)
    shortcut = tk.BooleanVar(value=True)
    row = tk.Frame(body, bg=t["bg"])
    row.pack(fill="x")
    tk.Label(row, text="Install to", bg=t["bg"], fg=t["dim"], font=(font, 9)).pack(anchor="w")
    path = tk.Label(row, textvariable=folder, bg=t["view"], fg=t["fg"], font=(font, 9), anchor="w",
                    padx=int(8 * px), pady=int(5 * px))
    path.pack(side="left", fill="x", expand=True)

    def browse():
        d = filedialog.askdirectory(initialdir=os.path.dirname(folder.get()))
        if d:
            folder.set(os.path.normpath(os.path.join(d, APP_NAME)))
    change = button(tk, row, t, font, px, "Change…", browse)
    change.pack(side="left", padx=(int(6 * px), 0))
    opts = tk.Frame(body, bg=t["bg"])
    opts.pack(fill="x", pady=(int(14 * px), 0))
    c1 = checkbox(tk, opts, t, font, px, "Show photo and video previews in File Explorer", previews)
    c2 = checkbox(tk, opts, t, font, px, "Add to the Start menu", shortcut)
    for c in (c1, c2):
        c.pack(anchor="w", pady=int(3 * px))
    status = tk.Label(body, text="", bg=t["bg"], fg=t["dim"], font=(font, 9), anchor="w", justify="left")
    bar = ttk.Progressbar(body, mode="determinate", maximum=1.0)

    foot = tk.Frame(root, bg=t["bg"])
    foot.pack(fill="x", side="bottom", padx=pad, pady=pad)
    main = button(tk, foot, t, font, px, "Install", None, accent=True)
    main.pack(side="right")
    cancel = button(tk, foot, t, font, px, "Cancel", root.destroy)
    cancel.pack(side="right", padx=int(8 * px))
    result = {}

    def finished():
        bar.pack_forget()
        if "error" in result:
            status.config(text=f"Couldn't install:\n{result['error']}", fg="#e81123")
            main.config(text="Try again", command=start)
            main.enable(True)
            cancel.config(text="Close")
            return
        status.config(text="Installed. To open photos and videos with a double-click, choose "
                           f"{APP_NAME} for .heic and .mov in Default apps.")
        cancel.config(text="Default apps", command=lambda: (integration.open_default_apps(), root.destroy()))
        main.config(text=f"Open {APP_NAME}", command=lambda: (os.startfile(result["exe"]), root.destroy()))
        main.enable(True)
        cancel.enable(True)

    def start():
        for widget in (change, c1, c2):
            widget.pack_forget() if widget is not change else widget.configure(state="disabled")
        main.enable(False)
        cancel.enable(False)
        status.config(text="Installing…", fg=t["dim"])
        status.pack(fill="x", pady=(int(18 * px), int(6 * px)))
        bar.pack(fill="x")

        def work():
            try:
                result["exe"] = install(folder.get(), previews.get(), shortcut.get(),
                                        lambda f: root.after(0, bar.configure, {"value": f}))
            except Exception as exc:
                result["error"] = exc
            root.after(0, finished)
        result.clear()
        threading.Thread(target=work, daemon=True).start()

    main.config(command=start)
    root.bind("<Return>", lambda e: main.invoke())
    root.bind("<Escape>", lambda e: root.destroy())
    root.update_idletasks()
    style_title_bar(root, t)
    root.deiconify()
    root.mainloop()


def checkbox(tk, parent, t, font, px, text, var):
    """Windows 11 style checkbox: an accent-coloured box with a white tick when on."""
    row = tk.Frame(parent, bg=t["bg"], cursor="hand2")
    n = int(18 * px)
    box = tk.Canvas(row, width=n + 2, height=n + 2, bg=t["bg"], highlightthickness=0)
    box.pack(side="left")
    label = tk.Label(row, text=text, bg=t["bg"], fg=t["fg"], font=(font, 10))
    label.pack(side="left", padx=(int(8 * px), 0))

    def draw(*_):
        box.delete("all")
        on = var.get()
        r = int(4 * px)
        pts = [1 + r, 1, n + 1 - r, 1, n + 1, 1, n + 1, 1 + r, n + 1, n + 1 - r, n + 1, n + 1, n + 1 - r, n + 1,
               1 + r, n + 1, 1, n + 1, 1, n + 1 - r, 1, 1 + r, 1, 1]
        box.create_polygon(pts, smooth=True, fill=t["accent"] if on else t["view"],
                           outline=t["accent"] if on else t["dim"])
        if on:
            k = n / 18
            box.create_line(5 * k, 9.5 * k, 8 * k, 12.5 * k, 14 * k, 6 * k, fill="#ffffff", width=max(2, int(1.6 * px)),
                            capstyle="round", joinstyle="round")

    def toggle(_=None):
        var.set(not var.get())
    for w in (row, box, label):
        w.bind("<Button-1>", toggle)
    var.trace_add("write", draw)
    draw()
    return row


def button(tk, parent, t, font, px, text, command, accent=False):
    """Windows 11 style push button."""
    bg = t["accent"] if accent else t["hover"]
    b = tk.Button(parent, text=text, command=command, relief="flat", bd=0, cursor="hand2",
                  bg=bg, fg="#ffffff" if accent else t["fg"], activebackground=t["press"] if not accent else bg,
                  activeforeground="#ffffff" if accent else t["fg"], disabledforeground=t["off"],
                  font=(font, 10), padx=int(18 * px), pady=int(5 * px), highlightthickness=0)

    def enable(on):
        b.config(state="normal" if on else "disabled", bg=bg if on else t["track"])
    b.enable = enable
    return b


if __name__ == "__main__":
    if any(a.upper() == "/S" for a in sys.argv[1:]):
        silent(sys.argv[1:])
    else:
        window()
