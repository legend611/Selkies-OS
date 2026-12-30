#!/usr/bin/env python3
import hashlib
import json
import mimetypes
import os
import pwd
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

HOST = "127.0.0.1"
PORT = 8765
ALLOWED_HOSTS = {f"{HOST}:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{HOST}:{PORT}", f"http://localhost:{PORT}"}

HOME_DIR = "/config"
USER_NAME = "abc"
SYS_APPS_DIR = "/usr/share/applications"
DESKTOP_DIR = os.path.join(HOME_DIR, "Desktop")
LOCAL_APPS_DIR = os.path.join(HOME_DIR, ".local/share/applications")
DOCK_DIR = os.path.join(HOME_DIR, ".config/plank/dock1/launchers")
STATE_DIR = os.path.join(HOME_DIR, ".app-manager")
DB_PATH = os.path.join(STATE_DIR, "installed.json")
ALLOWED_ICON_ROOTS = ("/usr/share/icons", "/usr/share/pixmaps", os.path.join(HOME_DIR, ".local/share/icons"))

MAX_DEB_BYTES = 500 * 1024 * 1024  # 500 MB cap
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{0,127}$")
ICON_RE = re.compile(r"^[a-zA-Z0-9._+\-/]+$")
FIELD_CODE_RE = re.compile(r"%[fFuUdDnNickvm]")

CSRF_TOKEN = secrets.token_urlsafe(24)

FEATURED_APPS = [
    {"package": "vlc", "name": "VLC Media Player", "category": "Media", "desc": "Play videos, streams, and audio files."},
    {"package": "gimp", "name": "GIMP", "category": "Design", "desc": "Full image and photo editor."},
    {"package": "inkscape", "name": "Inkscape", "category": "Design", "desc": "Vector graphics and logo editor."},
    {"package": "audacity", "name": "Audacity", "category": "Media", "desc": "Record and edit audio."},
    {"package": "libreoffice", "name": "LibreOffice", "category": "Office", "desc": "Documents, spreadsheets, and slides."},
    {"package": "geany", "name": "Geany", "category": "Dev", "desc": "Fast lightweight code editor."},
    {"package": "mousepad", "name": "Mousepad", "category": "Utility", "desc": "Simple clean notepad."},
    {"package": "flameshot", "name": "Flameshot", "category": "Utility", "desc": "Screenshot and annotation tool."},
    {"package": "galculator", "name": "Calculator", "category": "Utility", "desc": "Desktop scientific calculator."},
    {"package": "xarchiver", "name": "Xarchiver", "category": "Utility", "desc": "Open and extract zip/tar archives."},
    {"package": "filezilla", "name": "FileZilla", "category": "Utility", "desc": "FTP and SFTP file transfer client."},
    {"package": "supertux", "name": "SuperTux", "category": "Games", "desc": "Classic 2D jump-and-run game."},
    {"package": "supertuxkart", "name": "SuperTuxKart", "category": "Games", "desc": "3D arcade kart racing game."},
]

_job_lock = threading.Lock()
_db_lock = threading.Lock()
_job = {"running": False, "title": "", "status": "Ready", "error": "", "log": "", "updated_at": time.time()}


def _set_job(running: bool, title: str, status: str, error: str = "", log: str = "") -> None:
    with _job_lock:
        _job["running"] = running
        _job["title"] = title
        _job["status"] = status
        _job["error"] = error
        _job["log"] = log[-4000:]
        _job["updated_at"] = time.time()


def _get_job() -> dict:
    with _job_lock:
        return dict(_job)


def _ensure_dirs() -> None:
    for d in (DESKTOP_DIR, LOCAL_APPS_DIR, DOCK_DIR, STATE_DIR):
        os.makedirs(d, exist_ok=True)


def _chown_abc(path: str) -> None:
    try:
        pw = pwd.getpwnam(USER_NAME)
        os.chown(path, pw.pw_uid, pw.pw_gid)
    except Exception:
        pass


def _load_db() -> list[dict]:
    with _db_lock:
        if not os.path.exists(DB_PATH):
            return []
        try:
            with open(DB_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []


def _save_db(items: list[dict]) -> None:
    _ensure_dirs()
    with _db_lock:
        tmp = DB_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2)
        os.replace(tmp, DB_PATH)
        _chown_abc(DB_PATH)


def _parse_desktop(path: str) -> dict | None:
    if not os.path.isfile(path):
        return None
    data = {}
    in_main = False
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("["):
                    if in_main:
                        break
                    in_main = (line == "[Desktop Entry]")
                    continue
                if not in_main or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k not in data:
                    data[k] = v.strip()
    except Exception:
        return None
    if data.get("Type") != "Application":
        return None
    if data.get("NoDisplay", "").lower() == "true" or data.get("Hidden", "").lower() == "true":
        return None
    if not data.get("Name") or not data.get("Exec"):
        return None
    return data


def _list_sys_desktop_files() -> set[str]:
    if not os.path.isdir(SYS_APPS_DIR):
        return set()
    return {f for f in os.listdir(SYS_APPS_DIR) if f.endswith(".desktop")}


def _safe_id(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "-", name).strip("-")
    if not clean:
        clean = hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]
    return clean[:80]


def _sync_shortcut(item: dict) -> None:
    _ensure_dirs()
    local_desktop = os.path.join(LOCAL_APPS_DIR, f"{item['id']}.desktop")
    desk_file = os.path.join(DESKTOP_DIR, f"{item['id']}.desktop")
    dock_file = os.path.join(DOCK_DIR, f"{item['id']}.dockitem")

    if os.path.isfile(item.get("source_desktop", "")):
        shutil.copy2(item["source_desktop"], local_desktop)
        os.chmod(local_desktop, 0o755)
        _chown_abc(local_desktop)

    if item.get("on_desktop", True) and os.path.isfile(local_desktop):
        shutil.copy2(local_desktop, desk_file)
        os.chmod(desk_file, 0o755)
        _chown_abc(desk_file)
    elif os.path.exists(desk_file):
        os.remove(desk_file)

    if item.get("on_dock", True) and os.path.isfile(local_desktop):
        with open(dock_file, "w", encoding="utf-8") as f:
            f.write(f"[PlankDockItemPreferences]\nLauncher=file://{local_desktop}\n")
        _chown_abc(dock_file)
    elif os.path.exists(dock_file):
        os.remove(dock_file)


def _remove_shortcut_files(item_id: str) -> None:
    for p in (
        os.path.join(DESKTOP_DIR, f"{item_id}.desktop"),
        os.path.join(LOCAL_APPS_DIR, f"{item_id}.desktop"),
        os.path.join(DOCK_DIR, f"{item_id}.dockitem"),
    ):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


def _find_icon_path(icon_name: str) -> str | None:
    if not icon_name or not ICON_RE.match(icon_name) or ".." in icon_name:
        return None
    if os.path.isabs(icon_name):
        real = os.path.realpath(icon_name)
        if os.path.isfile(real) and any(real == r or real.startswith(r + os.sep) for r in ALLOWED_ICON_ROOTS):
            return real
        return None

    exts = (".svg", ".png", ".xpm")
    candidates = [
        f"/usr/share/pixmaps/{icon_name}",
        f"/usr/share/icons/hicolor/scalable/apps/{icon_name}",
        f"/usr/share/icons/hicolor/256x256/apps/{icon_name}",
        f"/usr/share/icons/hicolor/128x128/apps/{icon_name}",
        f"/usr/share/icons/hicolor/64x64/apps/{icon_name}",
        f"/usr/share/icons/hicolor/48x48/apps/{icon_name}",
        os.path.join(HOME_DIR, f".local/share/icons/{icon_name}"),
    ]
    for base in candidates:
        for path in (base, *(base + e for e in exts)):
            if os.path.isfile(path):
                real = os.path.realpath(path)
                if any(real == r or real.startswith(r + os.sep) for r in ALLOWED_ICON_ROOTS):
                    return real
    for root in ("/usr/share/icons/hicolor", "/usr/share/pixmaps"):
        if not os.path.isdir(root):
            continue
        for dirpath, _, filenames in os.walk(root):
            for ext in exts:
                target = icon_name + ext
                if target in filenames:
                    real = os.path.realpath(os.path.join(dirpath, target))
                    if any(real == r or real.startswith(r + os.sep) for r in ALLOWED_ICON_ROOTS):
                        return real
    return None


def _detect_session_env() -> list[str]:
    live_display = ":1"
    if os.path.isdir("/tmp/.X11-unix"):
        socks = sorted(f for f in os.listdir("/tmp/.X11-unix") if f.startswith("X") and f[1:].isdigit())
        if socks:
            live_display = ":" + socks[0][1:]

    xdg_rt = f"/tmp/runtime-{USER_NAME}"
    dbus_addr = ""
    xauth = ""
    try:
        abc_uid = pwd.getpwnam(USER_NAME).pw_uid
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            pdir = os.path.join("/proc", pid)
            try:
                if os.stat(pdir).st_uid != abc_uid:
                    continue
                with open(os.path.join(pdir, "environ"), "rb") as f:
                    raw = f.read().decode("utf-8", errors="ignore")
            except Exception:
                continue
            if "DISPLAY=" not in raw:
                continue
            for entry in raw.split("\x00"):
                if entry.startswith("XDG_RUNTIME_DIR="):
                    xdg_rt = entry.split("=", 1)[1]
                elif entry.startswith("DBUS_SESSION_BUS_ADDRESS="):
                    dbus_addr = entry.split("=", 1)[1]
                elif entry.startswith("XAUTHORITY="):
                    xauth = entry.split("=", 1)[1]
            if dbus_addr:
                break
    except Exception:
        pass

    env_pairs = [
        f"HOME={HOME_DIR}",
        f"USER={USER_NAME}",
        f"LOGNAME={USER_NAME}",
        f"DISPLAY={live_display}",
        f"XDG_RUNTIME_DIR={xdg_rt}",
    ]
    if dbus_addr:
        env_pairs.append(f"DBUS_SESSION_BUS_ADDRESS={dbus_addr}")
    if xauth:
        env_pairs.append(f"XAUTHORITY={xauth}")
    return env_pairs


def _launch_desktop_file(desktop_path: str) -> tuple[bool, str]:
    info = _parse_desktop(desktop_path)
    if not info:
        return False, "Desktop entry missing or invalid."
    raw_exec = FIELD_CODE_RE.sub("", info["Exec"]).strip()
    try:
        cmd = shlex.split(raw_exec)
    except ValueError:
        cmd = raw_exec.split()
    if not cmd:
        return False, "Empty launch command."

    if info.get("Terminal", "").lower() == "true":
        for term in ("x-terminal-emulator", "xterm"):
            if shutil.which(term):
                cmd = [term, "-e", *cmd]
                break

    env_pairs = _detect_session_env()
    try:
        subprocess.Popen(
            ["runuser", "-u", USER_NAME, "--", "env", *env_pairs, *cmd],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, f"Launched {info['Name']}."
    except Exception as e:
        return False, str(e)


def _dpkg_query_desktops(package: str) -> list[str]:
    try:
        r = subprocess.run(
            ["dpkg", "-L", package],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode != 0:
            return []
        out = []
        for line in r.stdout.splitlines():
            line = line.strip()
            if line.startswith(SYS_APPS_DIR + "/") and line.endswith(".desktop"):
                out.append(os.path.basename(line))
        return out
    except Exception:
        return []


def _dpkg_name_from_deb(deb_path: str) -> str:
    try:
        r = subprocess.run(["dpkg-deb", "-f", deb_path, "Package"], capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            pkg = r.stdout.strip()
            if PKG_RE.match(pkg):
                return pkg
    except Exception:
        pass
    return ""


def _apt_cache_empty() -> bool:
    lists_dir = "/var/lib/apt/lists"
    if not os.path.isdir(lists_dir):
        return True
    return not any(f.endswith("_Packages") or f.endswith("_Packages.lz4") or f.endswith("_Packages.gz") for f in os.listdir(lists_dir))


def _register_desktops(package: str, new_files: list[str], fallback_name: str) -> int:
    items = _load_db()
    existing_ids = {x["id"] for x in items}
    added = 0

    for fname in sorted(set(new_files)):
        src = os.path.join(SYS_APPS_DIR, fname)
        info = _parse_desktop(src)
        if not info:
            continue
        base_id = _safe_id("sp-" + fname[:-8])
        item_id = base_id
        if any(x["source_desktop"] == src for x in items):
            for x in items:
                if x["source_desktop"] == src:
                    _sync_shortcut(x)
            added += 1
            continue
        idx = 2
        while item_id in existing_ids:
            item_id = f"{base_id}-{idx}"
            idx += 1
        existing_ids.add(item_id)
        item = {
            "id": item_id,
            "package": package,
            "name": info["Name"],
            "icon": info.get("Icon", ""),
            "comment": info.get("Comment", "") or fallback_name,
            "source_desktop": src,
            "on_desktop": True,
            "on_dock": True,
            "installed_at": int(time.time()),
        }
        _sync_shortcut(item)
        items.append(item)
        added += 1

    _save_db(items)
    return added


def _run_apt_install(package: str, label: str) -> None:
    try:
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
        before = _list_sys_desktop_files()
        _set_job(True, f"Installing {label}", "Updating package list...")
        r_upd = subprocess.run(["apt-get", "update", "-qq"], env=env, capture_output=True, text=True, timeout=180)
        log = (r_upd.stdout or "") + (r_upd.stderr or "")

        _set_job(True, f"Installing {label}", f"Downloading and installing {package}...", log=log)
        r_inst = subprocess.run(
            ["apt-get", "install", "-y", "--no-install-recommends", package],
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
        )
        log += "\n" + (r_inst.stdout or "") + (r_inst.stderr or "")
        if r_inst.returncode != 0:
            _set_job(False, f"Failed: {label}", f"Install failed for {package}.", error="Check package name or log below.", log=log)
            return

        after = _list_sys_desktop_files()
        candidates = list(after - before)
        if not candidates:
            candidates = _dpkg_query_desktops(package)

        added = _register_desktops(package, candidates, label)
        if added > 0:
            _set_job(False, f"Installed {label}", f"Added {label} to your desktop and bottom dock!", log=log)
        else:
            _set_job(False, f"Installed {label}", f"{package} installed (no desktop app icon found; it may be a command-line tool).", log=log)
    except Exception as e:
        _set_job(False, f"Failed: {label}", "Install error.", error=str(e))


def _run_deb_install(tmp_path: str, orig_filename: str) -> None:
    pkg = _dpkg_name_from_deb(tmp_path) or orig_filename.rsplit(".", 1)[0]
    try:
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
        before = _list_sys_desktop_files()
        _set_job(True, f"Installing {orig_filename}", "Updating package list...")
        subprocess.run(["apt-get", "update", "-qq"], env=env, capture_output=True, text=True, timeout=180)

        _set_job(True, f"Installing {orig_filename}", "Installing .deb package and dependencies...")
        r_inst = subprocess.run(
            ["apt-get", "install", "-y", "--no-downgrades", tmp_path],
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
        )
        log = (r_inst.stdout or "") + (r_inst.stderr or "")
        if r_inst.returncode != 0:
            _set_job(False, f"Failed: {orig_filename}", "Install failed.", error="The .deb could not be installed.", log=log)
            return

        after = _list_sys_desktop_files()
        candidates = list(after - before)
        if not candidates and PKG_RE.match(pkg):
            candidates = _dpkg_query_desktops(pkg)

        added = _register_desktops(pkg, candidates, orig_filename)
        if added > 0:
            _set_job(False, f"Installed {pkg}", f"Added {pkg} to your desktop and bottom dock!", log=log)
        else:
            _set_job(False, f"Installed {pkg}", f"Installed {pkg} (no graphical desktop shortcut found).", log=log)
    except Exception as e:
        _set_job(False, f"Failed: {orig_filename}", "Install error.", error=str(e))
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


def _run_uninstall(item_id: str) -> None:
    items = _load_db()
    target = next((x for x in items if x["id"] == item_id), None)
    if not target:
        _set_job(False, "Uninstall", "App not found.", error="App entry not found.")
        return

    pkg = target.get("package", "")
    name = target.get("name", pkg)
    _remove_shortcut_files(item_id)
    remaining = [x for x in items if x["id"] != item_id]
    _save_db(remaining)

    still_used = any(x.get("package") == pkg for x in remaining)
    if not still_used and PKG_RE.match(pkg):
        try:
            env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
            _set_job(True, f"Removing {name}", f"Uninstalling {pkg}...")
            r = subprocess.run(["apt-get", "remove", "-y", pkg], env=env, capture_output=True, text=True, timeout=300)
            log = (r.stdout or "") + (r.stderr or "")
            if r.returncode != 0:
                _set_job(False, f"Removed shortcut: {name}", "Shortcut removed; package removal returned an error.", error="See log.", log=log)
                return
            _set_job(False, f"Removed {name}", f"{name} removed from desktop, dock, and system.", log=log)
        except Exception as e:
            _set_job(False, f"Removed shortcut: {name}", "Uninstall error.", error=str(e))
    else:
        _set_job(False, f"Removed {name}", f"Removed {name} shortcut.")


def _search_packages(query: str) -> list[dict]:
    q = query.strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9+.\- ]{1,60}$", q):
        return []
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    if _apt_cache_empty():
        subprocess.run(["apt-get", "update", "-qq"], env=env, capture_output=True, text=True, timeout=180)
    r = subprocess.run(["apt-cache", "search", "--names-only", q], capture_output=True, text=True, timeout=20)
    lines = r.stdout.splitlines() if r.returncode == 0 else []
    if not lines:
        r = subprocess.run(["apt-cache", "search", q], capture_output=True, text=True, timeout=20)
        lines = r.stdout.splitlines() if r.returncode == 0 else []

    installed_pkgs = {x.get("package") for x in _load_db()}
    results = []
    for line in lines:
        if " - " not in line:
            continue
        pkg, desc = line.split(" - ", 1)
        pkg = pkg.strip()
        if not PKG_RE.match(pkg):
            continue
        if pkg.startswith("lib") and "-dev" in pkg:
            continue
        results.append({
            "package": pkg,
            "name": pkg,
            "desc": desc.strip()[:120],
            "installed": pkg in installed_pkgs,
        })
        if len(results) >= 40:
            break
    return results


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>App Store — Selkies Proxy</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {
    --bg: #070a12;
    --surface: #0f1523;
    --surface-2: #141c2f;
    --border: rgba(148, 163, 184, 0.16);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #00e5ff;
    --accent-2: #a855f7;
    --ok: #10f5a8;
    --danger: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    background:
      radial-gradient(circle at 15% 10%, rgba(0,229,255,0.12), transparent 40%),
      radial-gradient(circle at 85% 90%, rgba(168,85,247,0.14), transparent 42%),
      var(--bg);
    color: var(--text);
    min-height: 100vh;
    padding: 20px;
  }
  .wrap { max-width: 980px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
  header {
    display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
    padding: 16px 20px; border-radius: 16px; background: var(--surface); border: 1px solid var(--border);
  }
  .title-box h1 {
    margin: 0; font-size: 22px; font-weight: 800; letter-spacing: -0.02em;
    background: linear-gradient(135deg, #fff 35%, var(--accent));
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
  }
  .title-box p { margin: 3px 0 0; font-size: 12.5px; color: var(--muted); }
  .tabs { display: flex; gap: 8px; flex-wrap: wrap; }
  .tab {
    padding: 9px 14px; border-radius: 10px; border: 1px solid var(--border);
    background: rgba(255,255,255,0.03); color: var(--text); font-size: 13px; font-weight: 600; cursor: pointer;
  }
  .tab.active { border-color: var(--accent); background: rgba(0,229,255,0.12); color: var(--accent); }
  .job-bar {
    display: none; padding: 12px 16px; border-radius: 12px; background: var(--surface);
    border: 1px solid rgba(0,229,255,0.35); flex-direction: column; gap: 6px;
  }
  .job-bar.show { display: flex; }
  .job-top { display: flex; justify-content: space-between; align-items: center; gap: 10px; font-size: 13px; }
  .job-title { font-weight: 700; color: var(--accent); }
  .job-err { color: var(--danger); font-size: 12px; }
  details pre {
    margin: 6px 0 0; padding: 10px; border-radius: 8px; background: #060911;
    color: var(--muted); font-size: 11px; max-height: 160px; overflow: auto; white-space: pre-wrap;
  }
  .notice {
    padding: 10px 14px; border-radius: 11px; background: rgba(255,255,255,0.03);
    border: 1px solid var(--border); font-size: 12.5px; color: var(--muted);
  }
  .panel { display: none; flex-direction: column; gap: 14px; }
  .panel.active { display: flex; }
  .search-row { display: flex; gap: 8px; }
  input[type="text"] {
    flex: 1; padding: 11px 14px; border-radius: 11px; border: 1px solid var(--border);
    background: #070a12; color: var(--text); font-size: 14px; outline: none;
  }
  input[type="text"]:focus { border-color: var(--accent); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 12px; }
  .card {
    padding: 16px; border-radius: 14px; background: var(--surface); border: 1px solid var(--border);
    display: flex; flex-direction: column; gap: 10px; justify-content: space-between;
  }
  .card-head { display: flex; align-items: center; gap: 12px; }
  .icon-box {
    width: 44px; height: 44px; border-radius: 11px; background: rgba(255,255,255,0.05);
    border: 1px solid var(--border); display: grid; place-items: center; flex-shrink: 0; overflow: hidden;
  }
  .icon-box img { width: 32px; height: 32px; object-fit: contain; }
  .card-title { font-size: 15px; font-weight: 700; }
  .badge {
    display: inline-block; font-size: 10.5px; color: var(--accent); background: rgba(0,229,255,0.1);
    padding: 1px 7px; border-radius: 999px; margin-top: 2px;
  }
  .card-desc { font-size: 12.5px; color: var(--muted); line-height: 1.45; }
  .actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  button.btn {
    padding: 8px 13px; border-radius: 9px; border: 1px solid var(--border);
    background: var(--surface-2); color: var(--text); font-size: 12.5px; font-weight: 600; cursor: pointer;
  }
  button.btn.primary {
    border: 0; color: #060911; background: linear-gradient(135deg, var(--accent), var(--accent-2));
  }
  button.btn.ok { border-color: rgba(16,245,168,0.45); color: var(--ok); background: rgba(16,245,168,0.1); }
  button.btn.danger:hover:not(:disabled) { border-color: var(--danger); color: var(--danger); background: rgba(248,113,113,0.1); }
  button.btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .upload-card {
    padding: 24px; border-radius: 14px; background: var(--surface); border: 1px dashed rgba(0,229,255,0.35);
    display: flex; flex-direction: column; gap: 12px; align-items: flex-start;
  }
  .toggles { display: flex; gap: 10px; font-size: 12px; color: var(--muted); flex-wrap: wrap; }
  .toggles label { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="title-box">
      <h1>App Store</h1>
      <p>Download &amp; run apps with no code — icons appear on your desktop &amp; bottom dock (hover for names).</p>
    </div>
    <div class="tabs">
      <button class="tab active" data-tab="featured" type="button">Featured</button>
      <button class="tab" data-tab="search" type="button">Search All</button>
      <button class="tab" data-tab="deb" type="button">Upload .deb</button>
      <button class="tab" data-tab="installed" type="button">Installed (<span id="instCount">0</span>)</button>
    </div>
  </header>

  <div class="job-bar" id="jobBar">
    <div class="job-top">
      <span class="job-title" id="jobTitle">Ready</span>
      <span id="jobStatus"></span>
    </div>
    <div class="job-err" id="jobErr"></div>
    <details id="jobDetails" style="display:none;">
      <summary style="font-size:11.5px;color:var(--muted);cursor:pointer;">Show installer log</summary>
      <pre id="jobLog"></pre>
    </details>
  </div>

  <div class="notice">
    Tip: Minimize or close Chrome/windows to see your app icons on the screen. The bottom dock shows icons only — hover any icon to see its name. Only install apps from trusted official sources.
  </div>

  <section class="panel active" id="panel-featured">
    <div class="grid" id="featuredGrid"></div>
  </section>

  <section class="panel" id="panel-search">
    <form class="search-row" id="searchForm">
      <input type="text" id="searchInput" placeholder="Search Linux apps (e.g. blender, kate, tilix, obs-studio)..." autocomplete="off">
      <button class="btn primary" type="submit">Search</button>
    </form>
    <div class="grid" id="searchGrid"></div>
  </section>

  <section class="panel" id="panel-deb">
    <div class="upload-card">
      <div class="card-title">Install a downloaded .deb app</div>
      <div class="card-desc">Download an official Linux <code>.deb</code> installer in Chrome, then pick it below (up to 500 MB). It will install with dependencies and add its icon to your desktop and bottom dock.</div>
      <input type="file" id="debFile" accept=".deb">
      <button class="btn primary" id="debBtn" type="button">Upload &amp; Install .deb</button>
    </div>
  </section>

  <section class="panel" id="panel-installed">
    <div class="grid" id="installedGrid"></div>
  </section>
</div>

<script>
const CSRF = "__CSRF_TOKEN__";
let busy = false;
let state = { featured: [], installed: [], job: {} };

const esc = s => String(s || "").replace(/[&<>"']/g, m => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[m]));
const fallbackIcon = `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#00e5ff" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="4"/><path d="M12 8v8m-4-4h8"/></svg>`;

document.querySelectorAll(".tab").forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
    document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById("panel-" + btn.dataset.tab).classList.add("active");
  };
});

async function postJson(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": CSRF },
    body: JSON.stringify(body)
  });
  return r.json().catch(() => ({ ok: false, error: "Request failed" }));
}

function renderJob(job) {
  const bar = document.getElementById("jobBar");
  if (!job || (!job.running && !job.title)) {
    bar.classList.remove("show");
    return;
  }
  bar.classList.add("show");
  document.getElementById("jobTitle").textContent = job.title || "Working";
  document.getElementById("jobStatus").textContent = job.status || "";
  document.getElementById("jobErr").textContent = job.error || "";
  const det = document.getElementById("jobDetails");
  if (job.log) {
    det.style.display = "block";
    document.getElementById("jobLog").textContent = job.log;
  } else {
    det.style.display = "none";
  }
}

function renderFeatured() {
  const grid = document.getElementById("featuredGrid");
  grid.innerHTML = state.featured.map(a => `
    <div class="card">
      <div>
        <div class="card-head">
          <div class="icon-box">${fallbackIcon}</div>
          <div>
            <div class="card-title">${esc(a.name)}</div>
            <span class="badge">${esc(a.category)}</span>
          </div>
        </div>
        <p class="card-desc">${esc(a.desc)}</p>
      </div>
      <div class="actions">
        ${a.installed
          ? `<button class="btn ok" onclick="launchPkg('${esc(a.package)}')">Open</button>`
          : `<button class="btn primary" ${busy ? "disabled" : ""} onclick="installApp('${esc(a.package)}','${esc(a.name)}')">Download &amp; Install</button>`
        }
      </div>
    </div>
  `).join("");
}

function renderInstalled() {
  const grid = document.getElementById("installedGrid");
  document.getElementById("instCount").textContent = state.installed.length;
  if (!state.installed.length) {
    grid.innerHTML = `<div class="notice">No apps downloaded yet. Pick one from <strong>Featured</strong>, <strong>Search All</strong>, or <strong>Upload .deb</strong>.</div>`;
    return;
  }
  grid.innerHTML = state.installed.map(a => `
    <div class="card">
      <div>
        <div class="card-head">
          <div class="icon-box">
            ${a.icon ? `<img src="/api/icon?name=${encodeURIComponent(a.icon)}" onerror="this.remove()" alt="">` : fallbackIcon}
          </div>
          <div>
            <div class="card-title">${esc(a.name)}</div>
            <span class="badge">${esc(a.package)}</span>
          </div>
        </div>
        <p class="card-desc">${esc(a.comment || "")}</p>
        <div class="toggles">
          <label><input type="checkbox" ${a.on_desktop ? "checked" : ""} onchange="toggleLoc('${esc(a.id)}','desktop',this.checked)"> Desktop icon</label>
          <label><input type="checkbox" ${a.on_dock ? "checked" : ""} onchange="toggleLoc('${esc(a.id)}','dock',this.checked)"> Bottom dock</label>
        </div>
      </div>
      <div class="actions">
        <button class="btn ok" onclick="launchApp('${esc(a.id)}')">Run</button>
        <button class="btn danger" ${busy ? "disabled" : ""} onclick="removeApp('${esc(a.id)}','${esc(a.name)}')">Uninstall</button>
      </div>
    </div>
  `).join("");
}

async function loadState() {
  try {
    const r = await fetch("/api/state");
    state = await r.json();
    busy = !!(state.job && state.job.running);
    renderJob(state.job);
    renderFeatured();
    renderInstalled();
  } catch {}
}

async function installApp(pkg, name) {
  const res = await postJson("/api/install", { package: pkg, name });
  if (!res.ok) alert(res.error || "Could not start install.");
  loadState();
}

async function launchApp(id) {
  const res = await postJson("/api/launch", { id });
  if (!res.ok) alert(res.error || "Could not launch app.");
}

async function launchPkg(pkg) {
  const match = state.installed.find(x => x.package === pkg);
  if (match) return launchApp(match.id);
}

async function toggleLoc(id, target, enabled) {
  await postJson("/api/toggle", { id, target, enabled });
  loadState();
}

async function removeApp(id, name) {
  if (!confirm(`Uninstall ${name} and remove its desktop/dock icons?`)) return;
  const res = await postJson("/api/uninstall", { id });
  if (!res.ok) alert(res.error || "Could not uninstall.");
  loadState();
}

document.getElementById("searchForm").onsubmit = async (e) => {
  e.preventDefault();
  const q = document.getElementById("searchInput").value.trim();
  const grid = document.getElementById("searchGrid");
  if (q.length < 2) return;
  grid.innerHTML = `<div class="notice">Searching packages...</div>`;
  try {
    const r = await fetch("/api/search?q=" + encodeURIComponent(q));
    const data = await r.json();
    if (!data.results || !data.results.length) {
      grid.innerHTML = `<div class="notice">No matching packages found.</div>`;
      return;
    }
    grid.innerHTML = data.results.map(a => `
      <div class="card">
        <div>
          <div class="card-title">${esc(a.package)}</div>
          <p class="card-desc">${esc(a.desc)}</p>
        </div>
        <div class="actions">
          ${a.installed
            ? `<button class="btn ok" onclick="launchPkg('${esc(a.package)}')">Open</button>`
            : `<button class="btn primary" ${busy ? "disabled" : ""} onclick="installApp('${esc(a.package)}','${esc(a.package)}')">Install</button>`
          }
        </div>
      </div>
    `).join("");
  } catch {
    grid.innerHTML = `<div class="notice">Search failed. Try again.</div>`;
  }
};

document.getElementById("debBtn").onclick = async () => {
  const input = document.getElementById("debFile");
  const file = input.files && input.files[0];
  if (!file) { alert("Pick a .deb file first."); return; }
  if (!file.name.toLowerCase().endsWith(".deb")) { alert("Only .deb files are supported."); return; }
  document.getElementById("debBtn").disabled = true;
  try {
    const r = await fetch("/api/upload-deb", {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Filename": encodeURIComponent(file.name),
        "X-CSRF-Token": CSRF
      },
      body: file
    });
    const res = await r.json().catch(() => ({ ok: false, error: "Upload failed." }));
    if (!res.ok) alert(res.error || "Upload failed.");
    else input.value = "";
    loadState();
  } finally {
    document.getElementById("debBtn").disabled = false;
  }
};

loadState();
setInterval(() => { if (busy || document.visibilityState === "visible") loadState(); }, 1500);
</script>
</body>
</html>
""".replace("__CSRF_TOKEN__", CSRF).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        return host in ALLOWED_HOSTS

    def _check_csrf(self) -> bool:
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in ALLOWED_ORIGINS:
            return False
        tok = self.headers.get("X-CSRF-Token") or ""
        return secrets.compare_digest(tok, CSRF_TOKEN)

    def _send_json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict | None:
        try:
            cl = int(self.headers.get("Content-Length", "0"))
            if cl < 0 or cl > 65536:
                return None
            raw = self.rfile.read(cl)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def do_GET(self):
        if not self._check_host():
            self._send_json(403, {"ok": False, "error": "Invalid Host header."})
            return
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(INDEX_HTML)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(INDEX_HTML)
            return

        if path == "/api/state":
            installed = _load_db()
            inst_pkgs = {x.get("package") for x in installed}
            featured = [{**a, "installed": a["package"] in inst_pkgs} for a in FEATURED_APPS]
            self._send_json(200, {"ok": True, "featured": featured, "installed": installed, "job": _get_job()})
            return

        if path == "/api/search":
            q = (parse_qs(parsed.query).get("q") or [""])[0]
            try:
                results = _search_packages(q)
                self._send_json(200, {"ok": True, "results": results})
            except Exception as e:
                self._send_json(500, {"ok": False, "error": str(e), "results": []})
            return

        if path == "/api/icon":
            name = (parse_qs(parsed.query).get("name") or [""])[0]
            icon_path = _find_icon_path(name)
            if not icon_path:
                self.send_response(404)
                self.end_headers()
                return
            mime, _ = mimetypes.guess_type(icon_path)
            if icon_path.endswith(".svg"):
                mime = "image/svg+xml"
            try:
                with open(icon_path, "rb") as f:
                    raw = f.read()
                self.send_response(200)
                self.send_header("Content-Type", mime or "application/octet-stream")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "max-age=3600")
                self.end_headers()
                self.wfile.write(raw)
            except Exception:
                self.send_response(404)
                self.end_headers()
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if not self._check_host() or not self._check_csrf():
            self._send_json(403, {"ok": False, "error": "Blocked cross-origin request."})
            return
        path = urlparse(self.path).path

        if path == "/api/install":
            data = self._read_json()
            if not data:
                self._send_json(400, {"ok": False, "error": "Invalid JSON."})
                return
            pkg = str(data.get("package", "")).strip()
            label = str(data.get("name", pkg)).strip()[:80] or pkg
            if not PKG_RE.match(pkg):
                self._send_json(400, {"ok": False, "error": "Invalid package name."})
                return
            if _get_job().get("running"):
                self._send_json(409, {"ok": False, "error": "Another install or uninstall is already running."})
                return
            _set_job(True, f"Installing {label}", "Starting...")
            threading.Thread(target=_run_apt_install, args=(pkg, label), daemon=True).start()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/upload-deb":
            if _get_job().get("running"):
                self._send_json(409, {"ok": False, "error": "Another install or uninstall is already running."})
                return
            fname = os.path.basename(unquote(self.headers.get("X-Filename") or "app.deb"))
            if not fname.lower().endswith(".deb"):
                self._send_json(400, {"ok": False, "error": "File must end with .deb."})
                return
            try:
                cl = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "Invalid Content-Length."})
                return
            if cl <= 0 or cl > MAX_DEB_BYTES:
                self._send_json(413, {"ok": False, "error": "File must be between 1 byte and 500 MB."})
                return
            tmp = tempfile.NamedTemporaryFile(prefix="sp-", suffix=".deb", delete=False)
            tmp_path = tmp.name
            try:
                remaining = cl
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    tmp.write(chunk)
                    remaining -= len(chunk)
                tmp.close()
                if remaining != 0:
                    os.remove(tmp_path)
                    self._send_json(400, {"ok": False, "error": "Upload interrupted."})
                    return
            except Exception as e:
                tmp.close()
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                self._send_json(500, {"ok": False, "error": str(e)})
                return

            _set_job(True, f"Installing {fname}", "Starting...")
            threading.Thread(target=_run_deb_install, args=(tmp_path, fname), daemon=True).start()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/uninstall":
            data = self._read_json()
            if not data:
                self._send_json(400, {"ok": False, "error": "Invalid JSON."})
                return
            item_id = str(data.get("id", "")).strip()
            if _get_job().get("running"):
                self._send_json(409, {"ok": False, "error": "Another job is already running."})
                return
            _set_job(True, "Uninstalling", "Starting...")
            threading.Thread(target=_run_uninstall, args=(item_id,), daemon=True).start()
            self._send_json(200, {"ok": True})
            return

        if path == "/api/toggle":
            data = self._read_json()
            if not data:
                self._send_json(400, {"ok": False, "error": "Invalid JSON."})
                return
            item_id = str(data.get("id", "")).strip()
            target = str(data.get("target", "")).strip()
            enabled = bool(data.get("enabled"))
            if target not in ("desktop", "dock"):
                self._send_json(400, {"ok": False, "error": "Invalid target."})
                return
            items = _load_db()
            found = None
            for x in items:
                if x["id"] == item_id:
                    x["on_desktop" if target == "desktop" else "on_dock"] = enabled
                    found = x
                    break
            if not found:
                self._send_json(404, {"ok": False, "error": "App not found."})
                return
            _sync_shortcut(found)
            _save_db(items)
            self._send_json(200, {"ok": True})
            return

        if path == "/api/launch":
            data = self._read_json()
            if not data:
                self._send_json(400, {"ok": False, "error": "Invalid JSON."})
                return
            item_id = str(data.get("id", "")).strip()
            items = _load_db()
            target = next((x for x in items if x["id"] == item_id), None)
            if not target:
                self._send_json(404, {"ok": False, "error": "App not found."})
                return
            local_desktop = os.path.join(LOCAL_APPS_DIR, f"{item_id}.desktop")
            src = local_desktop if os.path.isfile(local_desktop) else target.get("source_desktop", "")
            ok, msg = _launch_desktop_file(src)
            self._send_json(200 if ok else 500, {"ok": ok, "error": "" if ok else msg, "message": msg})
            return

        self._send_json(404, {"ok": False, "error": "Not found."})


if __name__ == "__main__":
    _ensure_dirs()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Selkies Proxy App Store listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()
