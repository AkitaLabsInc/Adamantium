# SPDX-License-Identifier: BSD-2-Clause
"""Per-user VM window state and Plasma launchers. No privileged operations."""

from collections import namedtuple
import fcntl
import json
import os
from pathlib import Path
import re

from vmagent import valid_name


def xdg(name, default):
    path = Path(os.environ.get("XDG_" + name + "_HOME", ""))
    return path if path.is_absolute() else Path.home() / default


def atomic(path, text):
    import tempfile

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8",
                                     delete=False) as tmp:
        try:
            tmp.write(text)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def read_json(path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
            return {}
        result = json.loads(path.read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def guest_id(guest):
    # A repurposed profile must not silently launch a different VM.
    return f"profile/{guest.profile}/{guest.vm}" if guest.profile else f"vm/{guest.vm}"


def valid_id(item):
    if not isinstance(item, str) or len(item) > 520:
        return False
    kind, *names = item.split("/")
    return (len(names) == {"app": 1, "profile": 2, "vm": 1}.get(kind)
            and all(valid_name(name) for name in names))


class WorkspaceStore:
    """Serialize small read-modify-write operations across launcher processes."""

    def __init__(self):
        self.path = xdg("STATE", ".local/state") / "adamantium/workspace.json"

    def read(self):
        data = read_json(self.path)
        history = data.get("recent")
        if not isinstance(history, list):
            history = []
        return {"recent": [key for key in history[:12] if valid_id(key)],
                "windows": self.windows(data.get("windows")),
                "layout": self.windows(data.get("layout")),
                "adaptive": data.get("adaptive") is not False}

    @staticmethod
    def windows(windows):
        result = {}
        if isinstance(windows, dict):
            for key, item in windows.items():
                if not valid_id(key) or not isinstance(item, list) or len(item) != 6:
                    continue
                screen, x, y, w, h, fit = item
                if (isinstance(screen, str) and len(screen) <= 128 and type(fit) is bool
                        and all(type(n) is int and 0 <= n <= 10000 for n in (x, y, w, h))
                        and w and h):
                    result[key] = item
                if len(result) >= 48:
                    break
        return result

    def update(self, **changes):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            # Launchers and the display event loop both write here. A paused
            # writer must never stall input or keep another app from starting.
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise BlockingIOError("The workspace is busy. Try again.") from None
            data = self.read()
            if "used" in changes:
                key = changes.pop("used")
                if not valid_id(key):
                    raise ValueError("Invalid launcher identity")
                recent = [key] + [x for x in data["recent"] if x != key][:11]
                # Repeated launches need no new state file or ZFS write.
                if not changes and recent == data["recent"]:
                    return
                data["recent"] = recent
            if "window" in changes:
                key, value = changes.pop("window")
                data["windows"].pop(key, None)
                data["windows"] = dict(list(data["windows"].items())[-47:] + [(key, value)])
            data.update(changes)
            atomic(self.path, json.dumps(data) + "\n")

    def remember(self, **changes):
        # A read-only or full home directory must never block a launch.
        try:
            self.update(**changes)
        except (OSError, ValueError):
            pass

    @property
    def autostart(self):
        return xdg("CONFIG", ".config") / "autostart/adamantium-displays.desktop"

    def restore_at_login(self, enabled):
        if enabled:
            atomic(self.autostart, "[Desktop Entry]\nType=Application\n"
                   "Name=Restore Adamantium displays\nExec=/usr/local/bin/vmcenter --restore-login\n")
        else:
            self.autostart.unlink(missing_ok=True)


class LinuxApp(namedtuple("LinuxApp", "name title profile kind theme_icon", defaults=("Linux app", ""))):
    __slots__ = ()

    @property
    def icon(self):
        if self.theme_icon:
            return self.theme_icon
        if self.kind == "Linux app":
            return "adamantium"
        path = xdg("DATA", ".local/share") / "linuxbox/icons" / (self.name + ".svg")
        if path.is_file():
            return str(path)
        return "application-x-executable" if self.kind == "AppImage" else "package-x-generic"

    @property
    def key(self):
        return "app/" + self.name

    @property
    def quick_action(self):
        return "Open app"

    def open_cached_image(self, store):
        """Reuse this interpreter for warm launches, with fresh shortcut data."""
        if self.kind != "AppImage" or not valid_id(self.key):
            return
        path = xdg("CONFIG", ".config") / "linuxbox/launchers" / (self.name + ".json")
        item = read_json(path)
        if (item.get("profile") != "native" or not item.get("image")
                or item.get("flatpak") is not None):
            return
        from linuxbox_apps import launch_image
        launch_image(xdg("DATA", ".local/share"), item["image"], self.name, store, cached_only=True)


def applications():
    directory = xdg("CONFIG", ".config") / "linuxbox/launchers"
    for path in sorted(directory.glob("*.json")):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,199}", path.stem):
            continue
        entry = read_json(path)
        profile = entry.get("profile")
        argv = entry.get("argv")
        if (not isinstance(profile, str) or not valid_name(profile)
                or not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv)):
            continue
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            title = path.stem
        kind = "AppImage" if entry.get("image") else "Flatpak" if entry.get("flatpak") else "Linux app"
        icon = entry.get("theme_icon")
        if not isinstance(icon, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", icon):
            icon = ""
        yield LinuxApp(path.stem, " ".join(title.split())[:80], profile, kind, icon)


def flatpak_profiles():
    # Only load local metadata. Listing Quick Launch must never boot a VM.
    directory = xdg("CONFIG", ".config") / "linuxbox/profiles"
    for path in sorted(directory.glob("*.json")):
        entry = read_json(path)
        if (valid_name(path.stem) and entry.get("backend") == "vm"
                and entry.get("display") in ("wayland", "x11")):
            yield path.stem


def dock_entry(item):
    import hashlib

    directory = xdg("DATA", ".local/share") / "applications"
    if isinstance(item, LinuxApp):
        path = directory / f"linuxbox-{item.name}.desktop"
        if not path.is_file():
            raise ValueError("Export this application again with linuxbox export.")
        return path.name
    key = guest_id(item)
    if not valid_id(key):
        raise ValueError("Invalid guest identity")
    name = "adamantium-vm-" + hashlib.sha256(key.encode()).hexdigest()[:24] + ".desktop"
    atomic(directory / name, f"[Desktop Entry]\nType=Application\nName={item.vm}\n"
           f"Exec=/usr/local/bin/vmcenter --open {key}\nIcon=adamantium-vm\n"
           "Categories=System;\nTerminal=false\n")
    return name


def dock_script(filename):
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+\.desktop", filename):
        raise ValueError("Invalid desktop file")
    # Only touch the task manager on the primary dock. Keep custom panels,
    # existing launcher order and activity-specific entries intact.
    return """(function (url) {
        const docks = panels().filter(p => p.widgets("org.kde.plasma.icontasks").length);
        const panel = docks.find(p => p.screen === 0 && p.location === "bottom")
                   || docks.find(p => p.location === "bottom") || docks[0];
        if (!panel) return;
        const task = panel.widgets("org.kde.plasma.icontasks")[0];
        task.currentConfigGroup = ["General"];
        const current = task.readConfig("launchers", "__missing__");
        if (current === "__missing__" || current == null) return;
        const apps = Array.isArray(current) ? current.slice() : String(current).split(",").filter(Boolean);
        if (!apps.includes(url)) {
            apps.push(url);
            // The live task model expects a list. A CSV string persists
            // correctly on disk but replaces the dock with a single icon.
            task.writeConfig("launchers", apps);
        }
        print("pinned");
    })(""" + json.dumps("applications:" + filename) + ");"


def pin(item):
    from PyQt6.QtDBus import QDBusConnection, QDBusMessage
    filename = dock_entry(item)
    call = QDBusMessage.createMethodCall("org.kde.plasmashell", "/PlasmaShell",
                                         "org.kde.PlasmaShell", "evaluateScript")
    call.setArguments([dock_script(filename)])
    reply = QDBusConnection.sessionBus().call(call, timeout=2000)
    if (reply.type() == QDBusMessage.MessageType.ErrorMessage or
            not reply.arguments() or "pinned" not in str(reply.arguments()[0]).split()):
        raise ValueError("Plasma could not update the dock. The shortcut is in Applications. "
                         "Right-click it there to pin it manually.")


CLOUDS = {"Debian 13": "debian-cloud", "Ubuntu 24.04 LTS": "ubuntu-cloud",
          "FreeBSD": "freebsd-cloud"}
HELPER = "/usr/local/libexec/vm-bhyve-plasma-helper"


def clean_command(image, name, key):
    if image not in CLOUDS.values() or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,30}[a-zA-Z0-9]", name):
        raise ValueError("Choose a new guest name using letters, numbers, hyphens or underscores.")
    path = Path(key).expanduser()
    if path.suffix != ".pub" or not path.is_file():
        raise ValueError("Choose an OpenSSH public key (.pub).")
    # The manager validates the key as the invoking user, rejects collisions,
    # verifies the catalog image, creates a fresh seed and starts the guest.
    return ["/usr/local/bin/pkexec", "--disable-internal-agent", HELPER,
            "control", "os", "deploy", "-L", "-k", str(path.absolute()), image, name]
