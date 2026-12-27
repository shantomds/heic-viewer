"""Checks GitHub Releases for a newer version and remembers the result.

Standard library only. One request to GitHub's public API, at most once a day, with a
generic User-Agent and no personal data. Users can turn it off by setting
{"enabled": false} in %LOCALAPPDATA%\\HEIC Viewer\\update.json.
"""
import json
import os
import time
import urllib.request

REPO = "shantomds/heic-viewer"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases/latest"
USER_AGENT = "HEIC-Viewer-UpdateCheck"      # generic: no user name, email or machine info
CHECK_EVERY = 24 * 3600


def _config_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "HEIC Viewer")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "update.json")


def load_config():
    try:
        with open(_config_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(cfg):
    try:
        with open(_config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except Exception:
        pass


def parse_version(s):
    parts = []
    for p in (s or "").strip().lstrip("vV").split(".")[:4]:
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def is_newer(latest, current):
    return parse_version(latest) > parse_version(current)


def fetch_latest(timeout=5):
    req = urllib.request.Request(API, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data.get("tag_name", ""), (data.get("html_url") or RELEASES)


def check(current_version, force=False):
    """Return {'tag','display','url'} if a newer, non-dismissed release exists, else None.

    Uses a cached result unless it is older than CHECK_EVERY (or force=True), so normal
    launches make no network request. Any failure (offline, rate-limited) returns None.
    """
    cfg = load_config()
    if not cfg.get("enabled", True):
        return None
    now = time.time()
    if not force and "tag" in cfg and now - cfg.get("last_check", 0) < CHECK_EVERY:
        tag, url = cfg.get("tag", ""), cfg.get("url", RELEASES)
    else:
        try:
            tag, url = fetch_latest()
        except Exception:
            return None
        cfg.update(last_check=now, tag=tag, url=url)
        save_config(cfg)
    if tag and is_newer(tag, current_version) and cfg.get("dismissed") != tag:
        return {"tag": tag, "display": tag.lstrip("vV"), "url": url}
    return None


def dismiss(tag):
    cfg = load_config()
    cfg["dismissed"] = tag
    save_config(cfg)


def set_enabled(on):
    cfg = load_config()
    cfg["enabled"] = bool(on)
    save_config(cfg)
