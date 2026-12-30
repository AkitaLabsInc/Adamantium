#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Native Akita Labs application discovery, installation and launch support."""

import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import time
import webbrowser

from urllib.parse import urlsplit


sys.path.insert(0, str(Path(__file__).resolve().parent))
import akitaoffline

IS_FREEBSD = sys.platform.startswith("freebsd")

WAIS_ROOT = Path("/usr/local/lib/akita-wais")
WAIS_STATE = Path("/var/db/akita-wais")
WAIS_SETUP = Path("/usr/local/sbin/akita-wais-setup")
WAIS_SERVICE = "akita_wais"
WAIS_HOST = "127.0.0.1"
WAIS_PORT = 5000

T150_MODULE = Path("/boot/modules/ht150.ko")
HT150CTL = Path("/usr/local/sbin/ht150ctl")
T150_DEVD = Path("/usr/local/etc/devd/ht150.conf")
T150_SETTINGS = {
    "range": (270, 1080),
    "gain": (0, 65535),
    "autocenter": (0, 65535),
    "enable_autocenter": (0, 1),
    "spring_level": (0, 100),
    "damper_level": (0, 100),
}
T150_APPLY_ORDER = ("range", "gain", "autocenter", "enable_autocenter",
                    "spring_level", "damper_level")
T150_READ_ONLY = ("firmware_version", "max_range")
T150_PRESETS = ("sim", "arcade", "street", "offroad", "rally", "drift", "truck")

SYSTEM_PREFIX = Path("/usr/local")
SYSTEM_BIN_DIRS = (SYSTEM_PREFIX / "bin", Path("/usr/bin"))
DECEPTICON_SYSTEM_DIR = SYSTEM_PREFIX / "share" / "AreiosDecepticon"
DESKTOP_SETTINGS = Path("/usr/local/bin/desktop-settings")
SUPERMODEM_PORT = 8080
SUPERMODEM_SYSTEM_VENVS = (
    SYSTEM_PREFIX / "share" / "akita-supermodem" / "venv",
    Path("/opt/akita-supermodem/venv"),
)
ROOT_ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
            "LC_ALL": "C"}
SERVICE_ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
               "LC_ALL": "C"}

APP_ORDER = ("wais", "ospreyvr", "supermodem", "decepticon", "t150")
APP_NAMES = {
    "wais": "WAIS Catalog",
    "ospreyvr": "OspreyVR",
    "supermodem": "Akita Supermodem",
    "decepticon": "Akita Decepticon",
    "t150": "T150 Wheel Driver",
}
APP_NOTES = {
    "wais": "Manage the catalog service and local web console in Workstation Settings.",
    "ospreyvr": "Share a Plasma desktop with a compatible headset.",
    "supermodem": "Open the local modem console in its dedicated runtime.",
    "decepticon": "The bundled reader preserves licensing state on removal.",
    "t150": "Restart after adding or removing the T150/TMX wheel driver.",
}


MANUALS = Path(__file__).resolve().with_name("manuals")
if not MANUALS.is_dir():
    MANUALS = Path("/usr/share/bsdinstall/desktop/manuals")
MANUAL_SECTIONS = ("setup", "user")


def read_manual(app_id, section):
    """Read shipped documentation independently of installation or inventory."""
    if app_id not in APP_ORDER or section not in MANUAL_SECTIONS:
        raise ValueError("Unknown Akita Labs manual")
    try:
        text = (MANUALS / f"{app_id}-{section}.md").read_text(encoding="utf-8")
        if text.strip():
            return text
    except (OSError, UnicodeError):
        pass
    raise ValueError(f"The {APP_NAMES[app_id]} {section} guide is unavailable. "
                     "Check the manuals on the Adamantium installation media.")


def _home():
    value = os.environ.get("HOME") or os.path.expanduser("~")
    path = Path(value)
    if not path.is_absolute():
        path = Path("/")
    return path


def _xdg_data_home():
    value = os.environ.get("XDG_DATA_HOME")
    if value and Path(value).is_absolute():
        return Path(value)
    return _home() / ".local" / "share"


def _xdg_config_home():
    value = os.environ.get("XDG_CONFIG_HOME")
    if value and Path(value).is_absolute():
        return Path(value)
    return _home() / ".config"


def _xdg_state_home():
    value = os.environ.get("XDG_STATE_HOME")
    if value and Path(value).is_absolute():
        return Path(value)
    return _home() / ".local" / "state"


def _decepticon_user_dirs():
    return (
        _home() / "Applications" / "AreiosDecepticon",
        _home() / ".local" / "share" / "AreiosDecepticon",
    )


def _decepticon_user_executables():
    return (
        _home() / ".local" / "bin" / "AreiosDecepticon",
    )


def _decepticon_system_executables():
    return tuple(directory / "AreiosDecepticon" for directory in SYSTEM_BIN_DIRS)


def _same_path(first, second):
    return os.path.normpath(str(first)) == os.path.normpath(str(second))


def _is_compat_path(path):
    text = os.path.normpath(str(path))
    return (text == "/compat/linux" or text.startswith("/compat/linux/") or
            text == "/lib/compat" or text.startswith("/lib/compat/"))


def _is_under(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, ValueError):
        return False


def _elf_native(fileobj, size):
    fileobj.seek(0)
    header = fileobj.read(64)
    if len(header) < 52 or header[:4] != b"\x7fELF":
        return False
    elf_class, elf_data, osabi = header[4], header[5], header[7]
    if elf_class not in (1, 2) or elf_data not in (1, 2) or osabi not in (0, 9):
        return False
    endian = "<" if elf_data == 1 else ">"
    is64 = elf_class == 2
    needed = 64 if is64 else 52
    if len(header) < needed:
        return False
    e_type = struct.unpack_from(endian + "H", header, 16)[0]
    if e_type not in (2, 3):
        return False
    if is64:
        phoff = struct.unpack_from(endian + "Q", header, 32)[0]
        phentsize, phnum = struct.unpack_from(endian + "HH", header, 54)
        minimum, entry_size = 56, 56
    else:
        phoff = struct.unpack_from(endian + "I", header, 28)[0]
        phentsize, phnum = struct.unpack_from(endian + "HH", header, 42)
        minimum, entry_size = 32, 32
    if phnum == 0 or phnum > 256 or phentsize < minimum or phentsize > 4096:
        return False
    if phoff < needed or phoff + phnum * phentsize > size:
        return False
    interpreter = None
    for index in range(phnum):
        offset = phoff + index * phentsize
        if offset + entry_size > size:
            return False
        fileobj.seek(offset)
        entry = fileobj.read(entry_size)
        if len(entry) != entry_size:
            return False
        p_type = struct.unpack_from(endian + "I", entry, 0)[0]
        if is64:
            p_offset = struct.unpack_from(endian + "Q", entry, 8)[0]
            p_filesz = struct.unpack_from(endian + "Q", entry, 32)[0]
        else:
            p_offset = struct.unpack_from(endian + "I", entry, 4)[0]
            p_filesz = struct.unpack_from(endian + "I", entry, 16)[0]
        if p_type != 3:
            continue
        if interpreter is not None or p_filesz == 0 or p_filesz > 4096:
            return False
        if p_offset + p_filesz > size:
            return False
        fileobj.seek(p_offset)
        raw = fileobj.read(p_filesz)
        if len(raw) != p_filesz or b"\0" in raw.rstrip(b"\0"):
            return False
        try:
            interpreter = raw.rstrip(b"\0").decode("ascii")
        except UnicodeDecodeError:
            return False
    if interpreter is None:
        return osabi == 9
    if not interpreter.startswith("/") or "ld-linux" in interpreter:
        return False
    if _is_compat_path(interpreter) or "linux" in os.path.basename(interpreter).lower():
        return False
    return interpreter.startswith("/libexec/ld-elf")


def _script_native(head):
    if not head.startswith(b"#!"):
        return False
    line = head[2:].split(b"\n", 1)[0].split(b"\r", 1)[0]
    try:
        text = line.decode("ascii")
        tokens = shlex.split(text)
    except (UnicodeDecodeError, ValueError):
        return False
    if not tokens:
        return False
    interpreter = tokens[0]
    if not interpreter.startswith("/"):
        return False
    base = os.path.basename(interpreter).lower()
    if _is_compat_path(interpreter) or "linux" in base or "ld-linux" in base:
        return False
    if base == "env":
        arguments = tokens[1:]
        if any(token.startswith("-") and "S" in token for token in arguments):
            return False
        for token in arguments:
            lower = token.lower()
            if "linux" in lower or "ld-linux" in lower or "/compat/" in token:
                return False
        if not any(not token.startswith("-") for token in arguments):
            return False
    return True


def native_executable(path):
    """Accept only FreeBSD native executables or scripts with native interpreters."""
    if not path:
        return False
    try:
        candidate = Path(path)
        if not candidate.is_absolute() or _is_compat_path(candidate):
            return False
        resolved = candidate.resolve(strict=True)
        if _is_compat_path(resolved) or not resolved.is_file():
            return False
        if not os.access(resolved, os.X_OK):
            return False
        with resolved.open("rb") as fileobj:
            head = fileobj.read(4)
            if head == b"\x7fELF":
                return _elf_native(fileobj, resolved.stat().st_size)
            if head[:2] == b"#!":
                fileobj.seek(0)
                return _script_native(fileobj.read(4096))
        return False
    except OSError:
        return False


def run_command(argv, timeout=5, env=None):
    try:
        result = subprocess.run(list(argv), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=timeout, env=env, check=False)
        return result.returncode, result.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError, ValueError):
        return 1, ""


def detached_launch(argv, cwd=None):
    return subprocess.Popen(list(argv), cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, close_fds=True)


def loopback_url(host, port, path="/"):
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Only loopback addresses are allowed")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Invalid loopback port")
    if (not isinstance(path, str) or not path.startswith("/") or len(path) > 512 or
            "//" in path or "\\" in path or
            not re.fullmatch(r"/[A-Za-z0-9._~/-]*", path)):
        raise ValueError("Invalid loopback path")
    if any(part in (".", "..") for part in path.split("/") if part):
        raise ValueError("Invalid loopback path")
    url = f"http://127.0.0.1:{port}{path}"
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
        raise ValueError("Invalid loopback URL")
    return url


def open_browser(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or
            parsed.username or parsed.password):
        raise ValueError("Only loopback HTTP URLs can be opened")
    if parsed.port in (WAIS_PORT, SUPERMODEM_PORT) and IS_FREEBSD:
        app = "wais" if parsed.port == WAIS_PORT else "supermodem"
        detached_launch([sys.executable, "-I", str(Path(__file__).resolve()), "console", app])
        return True
    return bool(webbrowser.open(url, new=2))


def console(app):
    # Workstation includes Qt WebEngine even when no web browser is installed.
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMainWindow
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView

    port = WAIS_PORT if app == "wais" else SUPERMODEM_PORT
    url = QUrl(loopback_url("127.0.0.1", port))
    if not wait_for_port("127.0.0.1", port, 15):
        return 1, f"{APP_NAMES[app]} is not listening on port {port}"

    class LocalPage(QWebEnginePage):
        def acceptNavigationRequest(self, target, kind, main):
            return (target.scheme() == "http" and target.host() == "127.0.0.1"
                    and target.port() == port and not target.userInfo())

    application = QApplication([APP_NAMES[app]])
    window = QMainWindow()
    window.setWindowTitle(APP_NAMES[app])
    window.setWindowIcon(QIcon.fromTheme("akita-" + app))
    view = QWebEngineView(window)
    view.setPage(LocalPage(QWebEngineProfile.defaultProfile(), view))
    window.setCentralWidget(view)
    window.resize(1080, 760)
    view.load(url)
    window.show()
    return application.exec(), ""


def _path_dirs():
    directories = [_home() / ".local" / "bin"]
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and Path(entry).is_absolute():
            directories.append(Path(entry))
    directories.extend(SYSTEM_BIN_DIRS)
    result = []
    seen = set()
    for directory in directories:
        if _is_compat_path(directory):
            continue
        text = os.path.normpath(str(directory))
        if text not in seen:
            seen.add(text)
            result.append(Path(text))
    return result


def _find_native(directories, names):
    for name in names:
        for directory in directories:
            candidate = directory / name
            if native_executable(candidate):
                return candidate
    return None


def _discover_ospreyvr():
    launcher = _find_native(_path_dirs(), ("ospreyvr-desktop",))
    if launcher is not None and _ospreyvr_host(launcher):
        return launcher
    return None


def _ospreyvr_host(launcher):
    sibling = launcher.parent / "ospreyvr"
    if native_executable(sibling):
        return True
    try:
        raw = launcher.read_bytes()[:4096].decode("utf-8", "replace")
    except OSError:
        return False
    for line in raw.splitlines():
        match = re.match(r"^\s*(?:export\s+)?OSPREYVR_HOST=(.+?)\s*$", line)
        if not match:
            continue
        try:
            tokens = shlex.split(match.group(1))
        except ValueError:
            return False
        if len(tokens) != 1:
            return False
        host = Path(tokens[0])
        return host.is_absolute() and native_executable(host)
    return False


def _supermodem_candidates():
    candidates = [_xdg_data_home() / "akita-supermodem" / "venv" / "bin" /
                  "akita-supermodem"]
    found = _find_native(_path_dirs(), ("akita-supermodem",))
    if found is not None:
        candidates.append(found)
    for venv in SUPERMODEM_SYSTEM_VENVS:
        candidates.append(Path(venv) / "bin" / "akita-supermodem")
    seen = set()
    for candidate in candidates:
        if not native_executable(candidate):
            continue
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        yield candidate


def _discover_supermodem():
    return next(_supermodem_candidates(), None)


def _discover_decepticon():
    found = _find_native(_path_dirs(), ("AreiosDecepticon", "decepticon"))
    candidates = [found] if found is not None else []
    explicit = [
        _home() / ".local" / "bin" / "AreiosDecepticon",
        _home() / "Applications" / "AreiosDecepticon" / "AreiosDecepticon",
        _home() / ".local" / "share" / "AreiosDecepticon" / "AreiosDecepticon",
        DECEPTICON_SYSTEM_DIR / "AreiosDecepticon",
    ]
    for directory in SYSTEM_BIN_DIRS:
        explicit.append(directory / "AreiosDecepticon")
    seen = set()
    for candidate in candidates + explicit:
        text = str(candidate)
        if text in seen:
            continue
        seen.add(text)
        if native_executable(candidate):
            return candidate
    return None


def _discover_wais():
    if native_executable(WAIS_SETUP):
        return WAIS_SETUP
    if WAIS_ROOT.is_dir():
        return WAIS_ROOT
    return None


def _discover_t150():
    if T150_MODULE.is_file() and native_executable(HT150CTL):
        return HT150CTL
    return None


def _discover_launchable(app_id):
    if app_id == "ospreyvr":
        return _discover_ospreyvr()
    if app_id == "supermodem":
        return _discover_supermodem()
    if app_id == "decepticon":
        return _discover_decepticon()
    return None


def _supermodem_prefix(path):
    candidate = Path(path)
    try:
        candidate = candidate.resolve(strict=True)
    except OSError:
        return None
    if candidate.name != "akita-supermodem" or candidate.parent.name != "bin":
        return None
    prefix = candidate.parent.parent
    if not (prefix / "pyvenv.cfg").is_file():
        return None
    libraries = list(prefix.glob("lib/python*/site-packages/akita_supermodem"))
    return prefix if libraries else None


def _uninstall_plan(app_id, path):
    if path is None:
        return False, False
    if app_id == "wais":
        return (path == WAIS_SETUP and native_executable(WAIS_SETUP), True)
    if app_id == "t150":
        return (path == HT150CTL and T150_MODULE.is_file() and
                native_executable(HT150CTL), True)
    if app_id == "ospreyvr":
        prefix = Path(path).parent.parent
        if Path(path).parent.name != "bin":
            return False, False
        if _is_under(prefix, _home()):
            return True, False
        if Path(os.path.normpath(str(prefix))) == SYSTEM_PREFIX:
            return True, True
        return False, False
    if app_id == "supermodem":
        prefix = _supermodem_prefix(path)
        if prefix is None:
            return False, False
        if _is_under(prefix, _home()):
            return True, False
        if any(Path(os.path.normpath(str(prefix))) == venv
               for venv in SUPERMODEM_SYSTEM_VENVS):
            return True, True
        return False, False
    if app_id == "decepticon":
        if any(_same_path(path.parent, directory)
               for directory in _decepticon_user_dirs()):
            if not _is_under(path.parent, _home()):
                return False, False
            return True, False
        if any(_same_path(path, executable)
               for executable in _decepticon_user_executables()):
            return True, False
        if (Path(os.path.normpath(str(path.parent))) == DECEPTICON_SYSTEM_DIR or
                any(_same_path(path, executable)
                    for executable in _decepticon_system_executables())):
            return True, True
        return False, False
    return False, False


def _wais_action(argv, runner):
    if not IS_FREEBSD:
        return 1, ""
    return runner(argv, timeout=8, env=SERVICE_ENV)


def wais_status(runner=None):
    runner = runner or run_command
    installed = _discover_wais() is not None
    status = {
        "id": "wais",
        "supported": bool(IS_FREEBSD),
        "installed": installed,
        "enabled": False,
        "running": False,
        # WAIS keeps this directory private, including after uninstall.
        "row": os.path.isfile(WAIS_STATE / "config.json"),
        "url": loopback_url(WAIS_HOST, WAIS_PORT),
    }
    if not IS_FREEBSD or not installed:
        return status
    code, output = _wais_action(["/usr/sbin/sysrc", "-n", "akita_wais_enable"], runner)
    if code == 0:
        status["enabled"] = output.strip() == "YES"
    code, _ = _wais_action(["/usr/sbin/service", WAIS_SERVICE, "onestatus"], runner)
    status["running"] = code == 0
    status["web_managed"] = akitaoffline.managed("wais")
    status["web_running"] = _port_open(WAIS_HOST, WAIS_PORT)
    return status


def parse_t150_units(output):
    units = set()
    for line in output.splitlines():
        match = re.match(r"^\s*dev\.ht150\.([0-9])\.[^:]+:", line)
        if match:
            units.add(match.group(1))
    return sorted(units, key=int)


def parse_t150_output(output):
    values = {}
    preset = None
    for line in output.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key == "preset":
            if value and re.fullmatch(r"[a-z]+", value):
                preset = value
            continue
        if key in T150_SETTINGS or key in T150_READ_ONLY:
            if re.fullmatch(r"[0-9]+", value):
                values[key] = int(value)
    result = {"preset": preset}
    result.update(values)
    return result


def _t150_read_unit(unit, runner):
    code, output = runner([str(HT150CTL), unit], timeout=3, env=SERVICE_ENV)
    if code != 0:
        return None
    parsed = parse_t150_output(output)
    if not any(value is not None for key, value in parsed.items() if key != "preset"):
        return None
    return parsed


def t150_status(runner=None):
    runner = runner or run_command
    installed = _discover_t150() is not None
    status = {
        "id": "t150",
        "supported": bool(IS_FREEBSD),
        "installed": installed,
        "units": [],
        "values": {},
        "wheel": False,
    }
    if not IS_FREEBSD or not installed:
        return status
    code, output = runner(["/usr/sbin/sysctl", "dev.ht150"], timeout=3, env=SERVICE_ENV)
    units = parse_t150_units(output) if code == 0 else []
    if not units:
        parsed = _t150_read_unit("0", runner)
        if parsed is not None:
            units = ["0"]
    values = {}
    for unit in units:
        parsed = _t150_read_unit(unit, runner)
        if parsed is not None:
            values[unit] = parsed
    status["units"] = [unit for unit in units if unit in values]
    status["values"] = values
    status["wheel"] = bool(status["units"])
    return status


def validate_t150_unit(unit):
    if not isinstance(unit, str) or not re.fullmatch(r"[0-9]", unit):
        raise ValueError("Invalid T150 unit")
    return unit


def validate_t150_value(name, value):
    if name not in T150_SETTINGS:
        raise ValueError("Unsupported T150 setting")
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]*", value):
        raise ValueError("Invalid T150 setting value")
    number = int(value)
    low, high = T150_SETTINGS[name]
    if not low <= number <= high:
        raise ValueError("T150 setting out of range")
    return value


def validate_t150_preset(preset):
    if not isinstance(preset, str) or preset not in T150_PRESETS:
        raise ValueError("Invalid T150 preset")
    return preset


def validate_t150_test(state):
    if state not in ("on", "off"):
        raise ValueError("Invalid T150 force feedback state")
    return state


def t150_apply_arguments(unit, values):
    unit = validate_t150_unit(unit)
    if not isinstance(values, dict):
        raise ValueError("Invalid T150 settings")
    result = [unit]
    for name in T150_APPLY_ORDER:
        if name not in values:
            raise ValueError("Missing T150 setting")
        result.append(validate_t150_value(name, values[name]))
    return result


def inventory():
    apps = {}
    wais = wais_status()
    t150 = t150_status()
    offline = akitaoffline.available()
    for app_id in APP_ORDER:
        if app_id == "wais":
            path = _discover_wais()
            installed = wais["installed"]
            detail = (str(WAIS_ROOT) if installed else "Not installed")
            launchable = False
        elif app_id == "t150":
            path = _discover_t150()
            installed = t150["installed"]
            detail = (str(T150_MODULE) if installed else "Not installed")
            launchable = False
        else:
            path = _discover_launchable(app_id)
            installed = path is not None
            detail = str(path) if path else "Not installed"
            launchable = installed
        uninstallable, uninstall_admin = _uninstall_plan(app_id, path)
        apps[app_id] = {
            "id": app_id,
            "name": APP_NAMES[app_id],
            "note": APP_NOTES[app_id],
            "installed": bool(installed),
            "available": app_id in offline,
            "launchable": bool(launchable),
            "path": str(path) if path else "",
            "detail": detail,
            "uninstallable": bool(uninstallable),
            "uninstall_admin": bool(uninstall_admin),
        }
    return {
        "version": 1,
        "apps": apps,
        "wais": wais,
        "t150": t150,
    }


def wait_for_port(host, port, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def _port_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def launch_app(app_id, browser=None):
    if app_id not in APP_ORDER:
        return False, "Unknown Akita Labs application"
    browser = browser or open_browser
    if app_id == "wais":
        return False, "WAIS runs as a system service. Manage it in Workstation Settings."
    if app_id == "t150":
        return False, "T150 is a kernel driver. Configure it in Workstation Settings."
    if app_id == "ospreyvr":
        path = _discover_ospreyvr()
        if path is None:
            return False, "OspreyVR is not installed as a native FreeBSD application."
        try:
            detached_launch([str(path)], cwd=path.parent)
        except OSError as error:
            return False, f"Could not start OspreyVR: {error}"
        return True, "Started OspreyVR"
    if app_id == "decepticon":
        path = _discover_decepticon()
        if path is None:
            return False, "Akita Decepticon is not installed as a native FreeBSD application."
        try:
            detached_launch([str(path)], cwd=path.parent)
        except OSError as error:
            return False, f"Could not start Akita Decepticon: {error}"
        return True, "Started Akita Decepticon"
    path = _discover_supermodem()
    if path is None:
        return False, "Akita Supermodem is not installed as a native FreeBSD application."
    url = loopback_url("127.0.0.1", SUPERMODEM_PORT)
    if _port_open("127.0.0.1", SUPERMODEM_PORT):
        browser(url)
        return True, "Opened running Supermodem UI"
    try:
        process = detached_launch([str(path), "ui", "--host", "127.0.0.1",
                                   "--port", str(SUPERMODEM_PORT)])
    except OSError as error:
        return False, f"Could not start Akita Supermodem: {error}"
    if not wait_for_port("127.0.0.1", SUPERMODEM_PORT, 8.0):
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        return False, "Supermodem did not start listening on loopback port 8080."
    browser(url)
    return True, "Started Akita Supermodem"


def _remove_file(path, root=None):
    target = Path(path)
    if root is not None and not _is_under(target.parent, root):
        raise ValueError("Refusing to remove a path outside the application prefix")
    if target.is_symlink() or target.is_file():
        target.unlink(missing_ok=True)
        return True
    if target.exists():
        raise ValueError(f"Refusing to remove non-file path {target}")
    return False


def _remove_empty_dir(path):
    try:
        Path(path).rmdir()
        return True
    except OSError:
        return False


def _ospreyvr_files(prefix):
    prefix = Path(prefix)
    files = [
        prefix / "bin" / "ospreyvr",
        prefix / "bin" / "ospreyvr-desktop",
        prefix / "bin" / "vrlinux",
        prefix / "bin" / "vrlinux-desktop",
        prefix / "share" / "applications" / "ospreyvr.desktop",
        prefix / "share" / "applications" / "vrlinux.desktop",
        prefix / "share" / "icons" / "hicolor" / "scalable" / "apps" / "ospreyvr.svg",
        prefix / "share" / "icons" / "hicolor" / "scalable" / "apps" / "vrlinux.svg",
        prefix / "share" / "ospreyvr" / "ospreyvr-app.py",
        prefix / "share" / "ospreyvr" / "ospreyvr_app.abi3.so",
        prefix / "share" / "vrlinux" / "vrlinux-app.py",
    ]
    directories = [prefix / "share" / "ospreyvr", prefix / "share" / "vrlinux"]
    return files, directories


def _uninstall_ospreyvr_local(path):
    prefix = Path(path).parent.parent
    if Path(path).parent.name != "bin" or not _is_under(prefix, _home()):
        raise ValueError("OspreyVR is outside the user installation prefix")
    prefix = prefix.resolve()
    files, directories = _ospreyvr_files(prefix)
    removed = 0
    for item in files:
        removed += int(_remove_file(item, prefix))
    autostart = _xdg_config_home() / "autostart" / "ospreyvr.desktop"
    try:
        if autostart.is_file() and autostart.stat().st_size < 8192:
            if "ospreyvr-installer" in autostart.read_text("utf-8", "replace"):
                removed += int(_remove_file(autostart))
    except OSError:
        pass
    for directory in directories:
        _remove_empty_dir(directory)
    if not removed:
        raise ValueError("No OspreyVR installation files were found to remove")
    return "Removed OspreyVR from " + str(prefix)


def _uninstall_supermodem_local(path):
    prefix = _supermodem_prefix(path)
    if prefix is None:
        raise ValueError("Supermodem installation is not a dedicated virtual environment")
    if not _is_under(prefix, _home()) or prefix.is_symlink():
        raise ValueError("Supermodem is outside the user installation prefix")
    prefix = prefix.resolve()
    shutil.rmtree(prefix)
    return "Removed Supermodem virtual environment " + str(prefix)


def _decepticon_state_note():
    state = _xdg_state_home() / "AreiosDecepticon"
    if state.is_dir():
        return " Licensing state in " + str(state) + " is preserved."
    return " Licensing state is preserved."


def _uninstall_decepticon_local(path):
    target = Path(path)
    if not native_executable(target):
        raise ValueError("Decepticon executable is not a native FreeBSD program")
    directory = target.parent
    dedicated = next((candidate for candidate in _decepticon_user_dirs()
                      if _same_path(directory, candidate)), None)
    if dedicated is not None:
        if (dedicated.is_symlink() or not dedicated.is_dir() or
                not _is_under(dedicated, _home())):
            raise ValueError("Decepticon installation is not a safe user directory")
        removed_path = dedicated.resolve()
        shutil.rmtree(removed_path)
        return "Removed Decepticon from " + str(removed_path) + "." + _decepticon_state_note()
    if any(_same_path(target, candidate)
           for candidate in _decepticon_user_executables()):
        if directory.is_symlink() or not _is_under(directory, _home()):
            raise ValueError("Decepticon executable is outside the user installation prefix")
        resolved = target.resolve(strict=True)
        linked = next((candidate for candidate in _decepticon_user_dirs()
                       if (not candidate.is_symlink() and candidate.is_dir() and
                           _is_under(candidate, _home()) and
                           _same_path(resolved.parent, candidate.resolve()))), None)
        _remove_file(target, directory)
        if linked is not None:
            removed_path = linked.resolve()
            shutil.rmtree(removed_path)
            return ("Removed Decepticon from " + str(removed_path) + "." +
                    _decepticon_state_note())
        return "Removed Decepticon executable " + str(target) + "." + _decepticon_state_note()
    raise ValueError("Decepticon is not installed in a known user location")


def _require_root_freebsd():
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        raise PermissionError("Root privileges on FreeBSD are required")


def _uninstall_wais_system():
    _require_root_freebsd()
    if not native_executable(WAIS_SETUP):
        raise ValueError("WAIS setup utility is not installed")
    code, output = run_command([str(WAIS_SETUP), "uninstall"], timeout=30, env=ROOT_ENV)
    if code != 0:
        raise ValueError((output.strip() or "WAIS uninstall failed")[:300])
    return output.strip() or "WAIS uninstalled; configuration under /var/db/akita-wais was preserved"


def _uninstall_t150_system():
    _require_root_freebsd()
    run_command(["/sbin/kldunload", "ht150"], timeout=10, env=ROOT_ENV)
    removed = 0
    devd_removed = False
    for item in (T150_MODULE, HT150CTL, T150_DEVD):
        if _remove_file(item):
            removed += 1
            if item == T150_DEVD:
                devd_removed = True
    if not removed:
        raise ValueError("No T150 installation files were found to remove")
    run_command(["/usr/sbin/sysrc", "kld_list-=ht150"], timeout=10, env=ROOT_ENV)
    if devd_removed:
        run_command(["/usr/sbin/service", "devd", "restart"], timeout=10, env=ROOT_ENV)
        return "Removed T150 driver files, reloaded devd and updated loader entry"
    return "Removed T150 driver files and updated loader entry"


def _uninstall_ospreyvr_system():
    _require_root_freebsd()
    files, directories = _ospreyvr_files(SYSTEM_PREFIX)
    removed = 0
    for item in files:
        removed += int(_remove_file(item, SYSTEM_PREFIX))
    for directory in directories:
        _remove_empty_dir(directory)
    if not removed:
        raise ValueError("No system-wide OspreyVR installation files were found")
    return "Removed system-wide OspreyVR from " + str(SYSTEM_PREFIX)


def _verified_venv(prefix):
    prefix = Path(prefix)
    if not prefix.is_dir() or prefix.is_symlink():
        return False
    if not (prefix / "pyvenv.cfg").is_file():
        return False
    return bool(list(prefix.glob("lib/python*/site-packages/akita_supermodem")))


def _uninstall_supermodem_system():
    _require_root_freebsd()
    removed = []
    for prefix in SUPERMODEM_SYSTEM_VENVS:
        if _verified_venv(prefix):
            shutil.rmtree(prefix)
            removed.append(str(prefix))
    if not removed:
        raise ValueError("No system-wide Supermodem virtual environment was found")
    return "Removed Supermodem virtual environment " + ", ".join(removed)


def _uninstall_decepticon_system():
    _require_root_freebsd()
    removed = []
    for item in _decepticon_system_executables():
        if native_executable(item):
            _remove_file(item, item.parent)
            removed.append(str(item))
    directory = DECEPTICON_SYSTEM_DIR
    if (directory.is_dir() and not directory.is_symlink() and
            native_executable(directory / "AreiosDecepticon")):
        shutil.rmtree(directory)
        removed.append(str(directory))
    if not removed:
        raise ValueError("No system-wide Decepticon installation was found")
    return "Removed Decepticon from " + ", ".join(removed) + "." + _decepticon_state_note()


def uninstall_app(app_id, system=False):
    if app_id not in APP_ORDER:
        raise ValueError("Unknown Akita Labs application")
    if system:
        if app_id == "wais":
            return _uninstall_wais_system()
        if app_id == "t150":
            return _uninstall_t150_system()
        if app_id == "ospreyvr":
            return _uninstall_ospreyvr_system()
        if app_id == "supermodem":
            return _uninstall_supermodem_system()
        return _uninstall_decepticon_system()
    if app_id in ("wais", "t150"):
        raise ValueError("Administrator privileges are required to uninstall this application")
    path = _discover_launchable(app_id)
    if path is None:
        raise ValueError("Application is not installed")
    if app_id == "ospreyvr":
        return _uninstall_ospreyvr_local(path)
    if app_id == "supermodem":
        return _uninstall_supermodem_local(path)
    return _uninstall_decepticon_local(path)


def _root_t150_apply(arguments):
    if len(arguments) != 1 + len(T150_APPLY_ORDER):
        return 64, "Invalid T150 apply arguments"
    unit = validate_t150_unit(arguments[0])
    values = dict(zip(T150_APPLY_ORDER, arguments[1:]))
    canonical = t150_apply_arguments(unit, values)
    _require_root_freebsd()
    for name, value in zip(T150_APPLY_ORDER, canonical[1:]):
        code, output = run_command(
            [str(HT150CTL), unit, name, value], timeout=5, env=ROOT_ENV)
        if code != 0:
            return 1, (output.strip() or f"ht150ctl failed setting {name}")[:300]
    return 0, "Applied T150 wheel settings"


def _root_uninstall(app_id):
    if app_id not in APP_ORDER:
        return 64, "Unsupported uninstall target"
    try:
        _require_root_freebsd()
        if akitaoffline.managed(app_id):
            akitaoffline.change(app_id, False)
            message = "Removed " + APP_NAMES[app_id]
            if app_id == "t150":
                message += ". Restart to finish unloading the driver."
        else:
            message = uninstall_app(app_id, system=True)
    except (OSError, ValueError, PermissionError) as error:
        return 1, str(error)[:300]
    return 0, message


def _main(argv):
    if argv == ["list"]:
        rows = inventory()["apps"]
        return 0, "\n".join(
            key + "\t" + ("installed" if row["installed"] else
                          "available offline" if row["available"] else "unavailable")
            for key, row in rows.items())
    if len(argv) == 2 and argv[0] == "console" and argv[1] in ("wais", "supermodem"):
        return console(argv[1])
    if len(argv) == 2 and argv[0] == "install":
        return _main(["--root-helper", *argv])
    if argv[:1] == ["--root-helper"]:
        if len(argv) >= 2 and argv[1] == "t150-apply":
            try:
                return _root_t150_apply(argv[2:])
            except (ValueError, PermissionError) as error:
                return 64, str(error)
        if len(argv) == 3 and argv[1] == "install" and argv[2] in APP_ORDER:
            try:
                _require_root_freebsd()
                akitaoffline.change(argv[2], True)
            except (OSError, ValueError) as error:
                return 1, str(error)
            restart = ". Restart to activate the wheel driver." if argv[2] == "t150" else ""
            return 0, "Installed " + APP_NAMES[argv[2]] + restart
        if len(argv) == 3 and argv[1] == "uninstall":
            return _root_uninstall(argv[2])
        return 64, "Unsupported root helper operation"
    if len(argv) == 2 and argv[0] == "uninstall":
        app_id = argv[1]
        if app_id not in APP_ORDER:
            return 2, "Unknown Akita Labs application"
        if os.geteuid() == 0 and akitaoffline.managed(app_id):
            return _root_uninstall(app_id)
        try:
            return 0, uninstall_app(app_id, system=False)
        except (OSError, ValueError, PermissionError) as error:
            return 1, str(error)
    if len(argv) == 2 and argv[0] == "launch":
        app_id = argv[1]
        if app_id not in APP_ORDER:
            return 2, "Unknown Akita Labs application"
        try:
            ok, message = launch_app(app_id)
        except (OSError, ValueError) as error:
            ok, message = False, str(error)
        if ok:
            return 0, message
        if native_executable(DESKTOP_SETTINGS):
            try:
                detached_launch([str(DESKTOP_SETTINGS), "--page", "akita"])
            except OSError:
                return 1, message
            if app_id in ("wais", "t150") or not _discover_launchable(app_id):
                return 0, "Opened Akita Labs in Workstation Settings"
        return 1, message
    return 2, "Usage: akita-labs-launch list | install <app> | launch <app> | uninstall <app>"


if __name__ == "__main__":
    code, message = _main(sys.argv[1:])
    if message:
        print(message, file=sys.stderr if code else sys.stdout)
    raise SystemExit(code)
