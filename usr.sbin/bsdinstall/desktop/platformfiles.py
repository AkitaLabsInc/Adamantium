# SPDX-License-Identifier: BSD-2-Clause
"""Check the platform files in an offline, shallow boot environment."""

from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import stat


# Include whole executable trees from the source-built base. Ports can add
# users, groups and ordinary applications, so select the static host settings
# and the actual installed overlays under /usr/local separately.
_PROTECTED = {
    "": "bin boot lib libexec rescue sbin",
    "compat/linux": "dev proc sys",
    "usr": "bin lib lib32 libdata libexec sbin",
    "usr/share": "examples/bhyve keys/pkg misc/adamantium-release zoneinfo",
    "etc": """
        X11 bhyve bluetooth defaults desktop-wifi devd.conf devd fstab hostapd.conf
        jail.conf jail.conf.d login.conf motd.template os-release pam.d pkg rc rc.conf rc.conf.d
        rc.conf.local rc.d rc.subr sysctl.conf sysctl.conf.d ttys
        resolvconf.conf wpa_supplicant.conf zfs
    """,
    "usr/local/bin": """
        adam adamantium adamantium-discover akita-labs-launch desktop-disks
        desktop-leaudio desktop-meshtastic desktop-settings falkon tor linuxbox meshtastic
        vmaccept vmbench vmcenter vm-bhyve-plasma
        krunner ksmserver ksplashqml kwin kwin_wayland kwin_wayland_wrapper kwin_x11
        plasma-discover plasma_session plasmashell sddm sddm-greeter-qt6
        startplasma-wayland startplasma-x11 systemsettings
    """,
    "usr/local/sbin": """
        adamaniumctl adamantiumctl desktop-net desktopctl vm vm-bhyve-inventory vmcache vmprofile
    """,
    "usr/local/etc": """
        adamantium pkg pkg.conf polkit-1/rules.d sddm.conf sddm.conf.d sudoers sudoers.d
        X11/xinit/xinitrc.d/95-freebsd-plasma.sh X11/xorg.conf X11/xorg.conf.d
        gtk-3.0/settings.ini gtk-4.0/settings.ini pulse/client.conf.d/90-desktop.conf
        rc.conf.d/sddm rc.d/desktop_graphics rc.d/desktop_pressure rc.d/desktop_sleep
        rc.d/vm rc.d/vm_network
    """,
    "usr/local/etc/xdg": """
        kcminputrc kdeglobals krunnerrc kscreenlockerrc ksplashrc kwinrc plasmanotifyrc plasmarc
        autostart/adamantium-systemmonitor.desktop
        autostart/freebsd-desktop.desktop autostart/org.kde.discover.notifier.desktop
        autostart/polkit-kde-authentication-agent-1.desktop autostart/vm-bhyve-tray.desktop
        menus/applications-merged/akita-labs.menu
        plasma-workspace/env/adamantium-env.sh plasma-workspace/shutdown/adamantium-search.sh
    """,
    "usr/local/lib": """
        vm-bhyve ConsoleKit/scripts/ck-system-hibernate ConsoleKit/scripts/ck-system-suspend
    """,
    "usr/local/libexec": "dbus-daemon-launch-helper freebsd-desktop vm-bhyve-plasma-helper",
    "usr/local/man/man8": "vm.8.gz vm-bhyve.8.gz",
    "usr/local/share": """
        iwmbt-firmware rtlbt-firmware
        ksysguard/sensorfaces/org.adamantium.applications
        adamantium freebsd-desktop examples/vm-bhyve color-schemes/Adamantium.colors
        color-schemes/AdamantiumVeil.colors color-schemes/AdamantiumTide.colors
        color-schemes/AdamantiumAurora.colors color-schemes/AdamantiumDune.colors
        color-schemes/AdamantiumHalo.colors color-schemes/AdamantiumBloom.colors
        color-schemes/AdamantiumLight.colors icons/AdamantiumLight
        color-schemes/AdamantiumOnyx.colors wallpapers/AdamantiumOnyx
        icons/AdamantiumForma icons/AdamantiumFormaLight icons/AdamantiumPulse icons/AdamantiumPulseLight
        icons/AdamantiumLine icons/AdamantiumLineLight icons/AdamantiumAlloy icons/AdamantiumAlloyLight
        dbus-1/services/org.kde.kglobalaccel.service dbus-1/services/org.vm_bhyve.Plasma.service
        edk2-bhyve uefi-firmware/BHYVE_UEFI.fd uefi-firmware/BHYVE_UEFI_CODE.fd
        uefi-firmware/BHYVE_UEFI_VARS.fd
        icons/Adamantium icons/hicolor/scalable/apps/adamantium.svg
        icons/hicolor/scalable/apps/adamantium-search.svg
        icons/hicolor/scalable/apps/adamantium-vm.svg icons/hicolor/scalable/apps/vm-bhyve.svg
        icons/hicolor/256x256/apps/akita-labs-inc.png
        icons/hicolor/scalable/apps/akita-decepticon.svg icons/hicolor/scalable/apps/akita-ospreyvr.svg
        icons/hicolor/scalable/apps/akita-wais.svg
        icons/hicolor/24x24/apps/akita-t150.png icons/hicolor/48x48/apps/akita-t150.png
        icons/hicolor/128x128/apps/akita-t150.png icons/hicolor/256x256/apps/akita-supermodem.png
        kglobalaccel/org.adamantium.search.desktop kwin/decorations/org.adamantium.window
        polkit-1/actions/org.adamantium.software.policy polkit-1/actions/org.freebsd.desktop.policy
        polkit-1/rules.d/50-adamantium-falkon.rules falkon/plugins/adamantiumstart
        polkit-1/actions/org.vm-bhyve.plasma.policy polkit-1/rules.d/50-vm-bhyve-plasma.rules
        sddm/themes/adamantium wallpapers/AdamantiumEclipse wallpapers/AdamantiumTide
        wallpapers/AdamantiumEmber wallpapers/AdamantiumPearl
        wallpapers/AdamantiumAurora wallpapers/AdamantiumDune
        wallpapers/AdamantiumHalo wallpapers/AdamantiumBloom
        wallpapers/AdamantiumVeil wayland-sessions/plasma.desktop wayland-sessions/plasmawayland.desktop
        xsessions/plasma.desktop xsessions/plasmax11.desktop
    """,
    "usr/local/share/applications": """
        freebsd-adamanium.desktop freebsd-adamantium.desktop freebsd-appimage.desktop
        freebsd-akita-decepticon.desktop freebsd-akita-labs.desktop
        freebsd-akita-ospreyvr.desktop freebsd-akita-supermodem.desktop
        freebsd-akita-t150.desktop freebsd-akita-wais.desktop
        freebsd-bluetooth.desktop freebsd-communications.desktop freebsd-disks.desktop
        freebsd-gaming.desktop freebsd-host-settings.desktop freebsd-quick-launch.desktop
        freebsd-updates.desktop freebsd-vmcenter.desktop org.adamantium.network.desktop org.adamantium.appearance.desktop
        org.adamantium.search.desktop org.kde.discover.desktop org.kde.discover.urlhandler.desktop
        org.kde.falkon.desktop freebsd-browser.desktop freebsd-falkon-tor.desktop
        vm-bhyve.desktop
    """,
    "usr/local/share/desktop-directories": "akita-labs.directory",
    "usr/local/share/plasma/systemsettings/externalmodules": """
        adamantium-appearance.desktop
        adamantium-devices.desktop adamantium-network.desktop adamantium-vpn.desktop adamantium-workstation.desktop
    """,
    "usr/local/share/plasma": """
        look-and-feel/org.adamantium.desktop.original
        look-and-feel/org.adamantium.desktop.veil look-and-feel/org.adamantium.desktop.tide
        look-and-feel/org.adamantium.desktop.aurora look-and-feel/org.adamantium.desktop.dune
        look-and-feel/org.adamantium.desktop.halo look-and-feel/org.adamantium.desktop.bloom
        look-and-feel/org.adamantium.desktop.light look-and-feel/org.adamantium.desktop.onyx
        desktoptheme/adamantium look-and-feel/org.adamantium.desktop plasmoids/org.adamantium.controls
        plasmoids/org.adamantium.quicklaunch plasmoids/org.adamantium.workspace plasmoids/org.freebsd.vmbhyve
        shells/org.kde.plasma.desktop/contents/updates wallpapers/org.adamantium.eclipse
    """,
}

# The EFI partition and Linux runtime mounts are absent from the clone.
# Reject package files there without walking the live device or process
# trees during a trial. Skip one-boot state, caches and debug symbols.
_SKIP = {
    "/compat/linux/dev", "/compat/linux/proc", "/compat/linux/sys",
    "/boot/efi", "/boot/entropy", "/boot/nextboot.conf", "/boot/zfs/zpool.cache",
    "/usr/lib/debug", "/usr/lib32/debug",
}


def _selection():
    """Build a directory tree. A None value selects the whole subtree."""
    tree = {}
    for prefix, names in _PROTECTED.items():
        for name in names.split():
            parts = (Path(prefix) / name).parts
            node = tree
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = None
    return tree


_TREE = _selection()


def protected(path: str) -> bool:
    """Block a package file in a reserved tree, including absent files and
    runtime caches. A noncanonical archive path cannot be approved.
    """
    if not path.startswith("/") or "\0" in path:
        return True
    parts = path[1:].split("/")
    if any(part in ("", ".", "..") for part in parts):
        return True
    node = _TREE
    for part in parts:
        if part not in node:
            return False
        node = node[part]
        if node is None:
            return True
    return False


@contextmanager
def _directory(parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _content(parent, name, info, links):
    # /rescue and the toolchain contain many hard links to large binaries.
    # Reuse hashes only within this pass. Inodes and times are not receipts.
    key = (info.st_dev, info.st_ino)
    if key not in links:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened):
                raise ValueError(f"File changed while inspecting {name!r}")
            checksum = hashlib.sha256()
            while block := stream.read(1024 * 1024):
                checksum.update(block)
        if info.st_nlink == 1:
            return checksum.hexdigest()
        links[key] = checksum.hexdigest()
    return links[key]


def snapshot(root: Path):
    """Fingerprint content, link text, ownership, permissions and file flags.

    Open one component at a time relative to a pinned directory. Never resolve
    an absolute or relative link in a staged system against the running host.
    """
    root = Path(root)
    if root.anchor != "/" or ".." in root.parts:
        raise ValueError("Expected an absolute boot environment path")
    files = {}
    links = {}

    def walk(directory, prefix, selected):
        for name in os.listdir(directory) if selected is None else selected:
            path = f"{prefix}/{name}"
            if path in _SKIP or name == "__pycache__":
                continue
            try:
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                if selected is not None:  # Optional component or profile.
                    continue
                raise
            mode = info.st_mode
            if stat.S_ISDIR(mode):
                children = None if selected is None else selected[name]
                with _directory(directory, name) as child:
                    walk(child, path, children)
                if children is not None:  # Shared parent, e.g. /usr/local/bin.
                    continue
                content = None
            elif stat.S_ISLNK(mode):
                content = os.readlink(name, dir_fd=directory)
            elif stat.S_ISREG(mode):
                content = _content(directory, name, info, links)
            else:
                raise ValueError(f"Unexpected file type in protected path {path!r}")
            files[path] = (mode, info.st_uid, info.st_gid, getattr(info, "st_flags", 0), content)

    with ExitStack() as stack:
        fd = None
        for part in root.parts:
            fd = stack.enter_context(_directory(fd, part))
        walk(fd, "", _TREE)
    return files


def verify(before, after):
    """Reject additions, removals and modifications without logging contents."""
    if before != after:
        changed = sorted(path for path in before.keys() | after.keys()
                         if before.get(path) != after.get(path))
        sample = ", ".join(repr(path) for path in changed[:5])
        raise ValueError(f"Protected platform files changed ({len(changed)}): {sample}")


def digest(snapshot):
    """Produce a stable receipt independent of the mount point and walk order."""
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()
