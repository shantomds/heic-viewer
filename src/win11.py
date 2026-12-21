"""Windows 11 look: the app theme, accent colour and title bar colour, shared by the viewer and setup."""
import ctypes

DARK = dict(bg="#202020", view="#191919", hover="#333333", press="#2a2a2a", fg="#ffffff", dim="#a0a0a0",
            track="#454545", off="#5c5c5c")
LIGHT = dict(bg="#f3f3f3", view="#fafafa", hover="#e5e5e5", press="#dcdcdc", fg="#1b1b1b", dim="#616161",
             track="#c8c8c8", off="#b0b0b0")


def system_theme():
    """Windows' app theme (dark or light) and accent colour."""
    import winreg
    theme, accent = dict(DARK), None

    def read(key, name):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    try:
        if read(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme"):
            theme = dict(LIGHT)
    except OSError:
        pass
    try:
        c = read(r"Software\Microsoft\Windows\DWM", "AccentColor")       # 0xAABBGGRR
        accent = f"#{c & 255:02x}{c >> 8 & 255:02x}{c >> 16 & 255:02x}"
    except OSError:
        pass
    theme["accent"] = accent or "#0078d4"
    theme["dark"] = theme["bg"] == DARK["bg"]
    return theme


def style_title_bar(root, theme):
    """Windows 11 title bar in the same colour as the window."""
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        rgb = int(theme["bg"][1:], 16)
        bgr = (rgb & 255) << 16 | rgb & 0xFF00 | rgb >> 16
        for attr, value in ((20, int(theme["dark"])), (35, bgr)):   # immersive dark mode, caption colour
            v = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
    except Exception:
        pass
