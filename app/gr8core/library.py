"""Finds cards/camcorders, remembers what was already imported, names exports, keeps settings."""
import datetime
import glob
import hashlib
import json
import os
import string
import sys


if os.name == 'nt':
    APPDIR = os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'GR8DVR')
elif sys.platform == 'darwin':
    APPDIR = os.path.expanduser('~/Library/Application Support/GR8DVR')
else:
    APPDIR = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'), 'GR8DVR')
SETTINGS = os.path.join(APPDIR, 'settings.json')
LEDGER = os.path.join(APPDIR, 'imported.json')

KINDS = {
    'avchd': ('Camcorder (AVCHD)', ['PRIVATE/AVCHD/BDMV/STREAM/*.MTS', 'PRIVATE/AVCHD/BDMV/STREAM/*.mts',
                                    'AVCHD/BDMV/STREAM/*.MTS', 'AVCHD/BDMV/STREAM/*.mts']),
    'dvr': ('Mini DVR card', ['*.AVI', '*.avi', 'DCIM/*/PICT*.AVI', 'DCIM/*/PICT*.avi']),
    'camera': ('Camera card', ['DCIM/*/*.MP4', 'DCIM/*/*.MOV', 'DCIM/*/*.mp4', 'DCIM/*/*.mov', 'DCIM/*/*.AVI',
                               'DCIM/*/*.MTS', 'PRIVATE/M4ROOT/CLIP/*.MP4', 'MP_ROOT/*/*.MP4', 'MP_ROOT/*/*.MOD']),
}


# ------------------------------------------------------------ settings
def load_settings():
    try:
        with open(SETTINGS, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(**kw):
    s = load_settings()
    s.update(kw)
    os.makedirs(APPDIR, exist_ok=True)
    with open(SETTINGS, 'w', encoding='utf-8') as f:
        json.dump(s, f, indent=1)


# ------------------------------------------------------------ drives
def drives():
    """[(root, removable)] - removable cards first."""
    if os.name != 'nt':
        roots = [p for p in glob.glob('/media/*/*') + glob.glob('/run/media/*/*') + glob.glob('/Volumes/*')
                 if os.path.isdir(p) and os.path.realpath(p) != '/']      # macOS: skip the startup disk alias
        return [(r, True) for r in roots]
    import ctypes
    out = []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for i, d in enumerate(string.ascii_uppercase):
        if mask >> i & 1 and d not in 'AB':
            root = f'{d}:\\'
            t = ctypes.windll.kernel32.GetDriveTypeW(root)
            if t in (2, 3):                      # 2 removable, 3 fixed (USB card readers sometimes say fixed)
                out.append((root, t == 2))
    return sorted(out, key=lambda r: not r[1])


def scan(kinds=('avchd', 'camera'), extra=()):
    """Find sources: [{'kind','label','root','clips'}]. Only removable drives + remembered/extra folders."""
    found = []
    roots = [r for r, rem in drives() if rem] + [p for p in extra if p and os.path.isdir(p)]
    seen = set()
    for root in roots:
        for k in kinds:
            label, pats = KINDS[k]
            clips = []
            for p in pats:
                clips += glob.glob(os.path.join(root, p))
            if k == 'dvr':
                clips = [c for c in clips if os.path.basename(c).upper().startswith('PICT')]
            clips = sorted({os.path.normcase(os.path.abspath(c)): c for c in clips if _real_clip(c)}.values())
            if clips:
                key = (k, os.path.normcase(os.path.abspath(root)))
                if key not in seen:
                    seen.add(key)
                    found.append({'kind': k, 'label': f'{label} on {root.rstrip(chr(92))}', 'root': root,
                                  'clips': clips})
    return found


SKIP_DIRS = {'system volume information', '$recycle.bin', '.trashes', '.spotlight-v100', '.fseventsd'}


def _real_clip(path):
    """Skip macOS '._' shadow files, hidden files and stubs too small to hold video."""
    n = os.path.basename(path)
    try:
        return not n.startswith('.') and os.path.getsize(path) > 64 * 1024
    except OSError:
        return False


def folder_clips(folder, exts):
    out = []
    for a, ds, ns in os.walk(folder):
        ds[:] = sorted(d for d in ds if not d.startswith('.') and d.lower() not in SKIP_DIRS)
        out += [os.path.join(a, n) for n in sorted(ns) if n.lower().endswith(exts) and _real_clip(os.path.join(a, n))]
    return out


def log(msg):
    """Append a line to GR8DVR.log in the settings folder (for bug reports). Never raises."""
    try:
        os.makedirs(APPDIR, exist_ok=True)
        with open(os.path.join(APPDIR, 'GR8DVR.log'), 'a', encoding='utf-8') as f:
            f.write(f'{datetime.datetime.now().isoformat(timespec="seconds")}  {msg}\n')
    except OSError:
        pass


# ------------------------------------------------------------ already imported?
def fingerprint(path):
    """Content id (size + first/last MiB): survives renames and the camera reusing 00000.MTS on a new card."""
    h = hashlib.sha1()
    size = os.path.getsize(path)
    h.update(str(size).encode())
    with open(path, 'rb') as f:
        h.update(f.read(1 << 20))
        if size > 2 << 20:
            f.seek(-(1 << 20), 2)
            h.update(f.read())
    return h.hexdigest()[:20]


class Ledger:
    def __init__(self, path=LEDGER):
        self.path = path
        try:
            with open(path, encoding='utf-8') as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def lookup(self, fp):
        """Earlier export for this clip if its file still exists, else None."""
        e = self.data.get(fp)
        if e and any(os.path.exists(o) for o in e.get('outputs', [])):
            return e
        return None

    def add(self, fp, src, outputs):
        self.data[fp] = {'source': os.path.basename(src), 'outputs': list(outputs),
                         'when': datetime.datetime.now().isoformat(timespec='seconds')}
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)


# ------------------------------------------------------------ names
def recorded(path, info=None):
    """When the clip was filmed: container tag, else file time if plausible, else None.
    (The mini DVR has no clock, so its file dates are meaningless.)"""
    tag = (info or {}).get('creation_time')
    if tag:
        try:
            return datetime.datetime.fromisoformat(tag.replace('Z', '+00:00')).astimezone().replace(tzinfo=None)
        except ValueError:
            pass
    t = datetime.datetime.fromtimestamp(os.path.getmtime(path))
    if 2005 <= t.year and t <= datetime.datetime.now() + datetime.timedelta(days=1):
        return t
    return None


def export_name(src, when, suffix=''):
    """2026-11-11_14-32-05_00425.mp4  /  undated: 00425.mp4"""
    base = os.path.splitext(os.path.basename(src))[0]
    stamp = when.strftime('%Y-%m-%d_%H-%M-%S_') if when else ''
    return f'{stamp}{base}{suffix}'


def unique(path):
    if not os.path.exists(path):
        return path
    a, b = os.path.splitext(path)
    n = 2
    while os.path.exists(f'{a} ({n}){b}'):
        n += 1
    return f'{a} ({n}){b}'


def dated_dir(base):
    return os.path.join(base, datetime.date.today().isoformat())


def default_base(sub):
    v = os.path.join(os.path.expanduser('~'), 'Movies' if sys.platform == 'darwin' else 'Videos')
    return os.path.join(v if os.path.isdir(v) else os.path.expanduser('~'), 'GR8DVR', sub)


def human_size(n):
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or u == 'GB':
            return f'{n:.0f} {u}' if u in ('B', 'KB') else f'{n:.1f} {u}'
        n /= 1024





# ------------------------------------------------------------ recently copied clips
def user_dir(name):
    """A personal folder: 'DOWNLOAD', 'DESKTOP', 'VIDEOS', 'DOCUMENTS', 'PICTURES' (Linux: XDG user-dirs,
    which may be translated, e.g. ~/Téléchargements). Falls back to ~/<English name>."""
    home = os.path.expanduser('~')
    eng = {'DOWNLOAD': 'Downloads', 'DESKTOP': 'Desktop', 'VIDEOS': 'Movies' if sys.platform == 'darwin' else 'Videos',
           'DOCUMENTS': 'Documents', 'PICTURES': 'Pictures'}[name]
    if os.name != 'nt' and sys.platform != 'darwin':
        cfg = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.join(home, '.config'), 'user-dirs.dirs')
        try:
            with open(cfg, encoding='utf-8') as f:
                for line in f:
                    if line.startswith(f'XDG_{name}_DIR='):
                        p = line.split('=', 1)[1].strip().strip('"').replace('$HOME', home)
                        return os.path.normpath(p)
        except OSError:
            pass
    return os.path.join(home, eng)


def arrived(st, now=None):
    """When a file arrived on this computer: the later of its modification time and its creation time
    (a copied clip often keeps the card's modification time, but its creation / inode-change time is the copy).
    A date in the future is ignored: the Mini DVR has no clock and often stamps its files 2027 or later."""
    import time
    now = (now or time.time()) + 120
    b = getattr(st, 'st_birthtime', None)
    if b is None:
        b = st.st_ctime                  # Windows: creation time; Linux: last inode change (= the copy)
    ok = [t for t in (st.st_mtime, b) if t <= now]
    return max(ok) if ok else min(st.st_mtime, b)


def recent_roots(extra=()):
    """[(folder, depth)] searched for recently copied clips: personal folders, picked folders, cards.
    The home folder itself only one level deep (on many Linux desktops it is also the Desktop)."""
    home = os.path.normpath(os.path.expanduser('~'))
    out = [(home, 0)]
    for n in ('DOWNLOAD', 'DESKTOP', 'VIDEOS', 'DOCUMENTS', 'PICTURES'):
        out.append((user_dir(n), 4))
    out += [(p, 6) for p in extra]
    try:
        out += [(r, 3) for r, rem in drives() if rem]
    except Exception:                                        # noqa: BLE001
        pass
    seen, res = set(), []
    for p, d in out:
        k = os.path.normcase(os.path.normpath(p))
        if k not in seen and os.path.isdir(p) and (k != os.path.normcase(home) or d == 0):
            seen.add(k)
            res.append((p, d))
    return res


def recent_files(roots, exts=('.avi',), since=3600, limit_dirs=20000):
    """[(path, arrival time, size)] of clips with these extensions that arrived in the last `since` seconds,
    newest first. Read-only: only file names and dates are looked at."""
    import time
    cut = time.time() - since
    found, seen, dirs = {}, set(), 0
    for root, depth in roots:
        stack = [(root, 0)]
        while stack and dirs < limit_dirs:
            d, lvl = stack.pop()
            dirs += 1
            try:
                with os.scandir(d) as it:
                    entries = list(it)
            except OSError:
                continue
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if lvl < depth and not e.name.startswith('.') and e.name.lower() not in SKIP_DIRS:
                            k = os.path.normcase(e.path)
                            if k not in seen:
                                seen.add(k)
                                stack.append((e.path, lvl + 1))
                    elif e.name.lower().endswith(exts) and not e.name.startswith('.'):
                        st = e.stat()
                        t = arrived(st)
                        if cut <= t <= cut + since + 120 and st.st_size > 64 * 1024:
                            found[os.path.normcase(os.path.abspath(e.path))] = (e.path, t, st.st_size)
                except OSError:
                    continue
    return sorted(found.values(), key=lambda f: -f[1])


def open_folder(path):
    """Show a folder (or a file's folder) in Explorer / Finder / the Linux file manager."""
    import subprocess
    if os.path.isfile(path):
        if os.name == 'nt':
            subprocess.Popen(['explorer', '/select,', os.path.normpath(path)])
            return
        if sys.platform == 'darwin':
            subprocess.Popen(['open', '-R', path])
            return
        path = os.path.dirname(path)
    while path and not os.path.isdir(path):              # a dated folder not made yet: its parent
        path = os.path.dirname(path)
    path = path or os.path.expanduser('~')
    if os.name == 'nt':
        os.startfile(path)                               # noqa: S606
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', path])
    else:
        subprocess.Popen(['xdg-open', path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ------------------------------------------------------------ light or dark?
def system_dark():
    """True when the computer is set to a dark appearance (Windows apps mode, macOS Dark, Linux desktop
    color-scheme through the XDG portal or GNOME settings). False when unknown."""
    import subprocess
    nowin = {'creationflags': 0x08000000} if os.name == 'nt' else {}

    def run(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=2, **nowin).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ''
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k:
                return winreg.QueryValueEx(k, 'AppsUseLightTheme')[0] == 0
        except OSError:
            return False
    if sys.platform == 'darwin':
        return run(['defaults', 'read', '-g', 'AppleInterfaceStyle']).lower() == 'dark'
    out = run(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.portal.Desktop', '--object-path',
               '/org/freedesktop/portal/desktop', '--method', 'org.freedesktop.portal.Settings.Read',
               'org.freedesktop.appearance', 'color-scheme'])
    if 'uint32 1' in out:                       # 1 = prefer dark, 2 = prefer light, 0 = no preference
        return True
    if 'uint32 2' in out:
        return False
    scheme = run(['gsettings', 'get', 'org.gnome.desktop.interface', 'color-scheme'])
    if 'dark' in scheme:
        return True
    return 'dark' in run(['gsettings', 'get', 'org.gnome.desktop.interface', 'gtk-theme']).lower()


THEMES = {'auto': 'Same as the computer', 'light': 'Light', 'dark': 'Dark'}


def theme(settings=None):
    """'light' or 'dark' from the saved choice (auto: follow the computer)."""
    want = (settings if settings is not None else load_settings()).get('theme', 'auto')
    if want == 'auto':
        return 'dark' if system_dark() else 'light'
    return want if want in ('light', 'dark') else 'light'
