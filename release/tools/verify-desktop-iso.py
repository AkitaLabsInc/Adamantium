#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Verify a workstation ISO's distsets, package archives and bundled sources."""

import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile


ASSETS = "usr/share/bsdinstall/desktop"
INSTALLER = {"usr/sbin/bsdinstall": "usr.sbin/bsdinstall/bsdinstall"}
INSTALLER["usr/libexec/bsdinstall/startbsdinstall"] = "usr.sbin/bsdinstall/startbsdinstall"
INSTALLER["usr/share/bsdconfig/common.subr"] = "usr.sbin/bsdconfig/share/common.subr"
INSTALLER["boot/lua/adamantium.lua"] = "logos/loader/boot/lua/adamantium.lua"
for filename in ("adamantium.png", "adamantium-hidpi.png"):
    INSTALLER["boot/images/" + filename] = "logos/" + filename
INSTALLER["boot/lua/local.lua"] = "logos/loader/boot/lua/local.lua"
INSTALLER["etc/rc.d/os-release"] = "libexec/rc/rc.d/os-release"
INSTALLER["etc/rc.d/cleanvar"] = "libexec/rc/rc.d/cleanvar"
INSTALLER["usr/share/misc/adamantium-release"] = "share/misc/adamantium-release"
INSTALLER.update({
    "usr/libexec/bsdinstall/" + name: "usr.sbin/bsdinstall/scripts/" + name
    for name in ("auto", "bootconfig", "checksum", "config", "desktop",
                 "fetchmissingdists", "firmware", "mount", "offline-firmware.subr",
                 "script", "umount", "zfsboot", "zfsboot.subr")
})
DESKTOP_FILES = ("setup.sh", "desktop-packages", "plasma-select.sh", "plasma-login.py",
                 "adamantium.py", "beupdate.py", "packageguard.py", "platformfiles.py",
                 "zfsmgr.py", "hostbroker.py", "vmpressure.py",
                 "desktopctl.sh", "desktop-net.sh", "meshtastic.sh", "desktop-admin.py",
                 "browser-action.py", "browser.desktop", "browserpages.py", "falkon-jail.py", "falkon-tor.desktop",
                 "adamantium-falkon.rules",
                 "install-discover.sh", "install-package-policy.sh", "adamantium-packages.rules",
                 "discover.py", "portsapps.py", "releasecheck.py", "org.adamantium.software.policy",
                 "networkpanel.py", "adamantium-vpn.desktop",
                 "networksettings.py", "securedns.py", "vpnsettings.py",
                 "torsettings.py", "mullvadsettings.py", "tailscalesettings.py", "gnupgsettings.py",
                 "devices.py", "systemmonitor.py",
                 "Memory.qml", "MemorySample.js", "monitor-memory.json",
                 "ApplicationGroups.js", "Applications.qml",
                 "monitor-applications.faceproperties", "monitor-applications.json",
                 "systemmonitor.desktop", "adamantium-network.desktop", "adamantium-devices.desktop",
                 "adamantium-workstation.desktop",
                 "hostsettings.py", "desktoptheme.py", "themegallery.py",
                 "adamantium-appearance.desktop", "adamantium.desktop", "host-settings.desktop",
                 "akitalabs.py", "akitaoffline.py", "AKITA-EVALUATION.txt", "akita-labs.menu", "akita-labs.directory",
                 "akita-labs.desktop", "akita-wais.desktop", "akita-t150.desktop",
                 "akita-ospreyvr.desktop", "akita-supermodem.desktop", "akita-decepticon.desktop",
                 "vmagent.py", "vmsleep.py", "monitor.py", "hoststate.py", "wifi-profiles.sh",
                 "leaudio.py", "desktop-sleep.sh", "desktop-pressure.sh", "adamantium-tor.sh",
                 "consolekit-power.sh",
                 "sudo-wheel.conf", "install-plasma-x11.sh", "plasma-x11.sh",
                 "plasma-agent-stop.sh", "README.md", "HELP.md", "PERFORMANCE.md", "TODO.md",
                 "manuals/README.md",
                 *(f"manuals/{app}-{guide}.md"
                   for app in ("wais", "ospreyvr", "supermodem", "decepticon", "t150")
                   for guide in ("setup", "user")),
                 "session.sh", "sddm.conf", "sddm-egl.sh", "sddm-shutdown.sh",
                 "kdeglobals", "gtk-settings.ini",
                 "nvidia.conf", "wifi-loader.conf", "pulse.conf", "org.freebsd.desktop.policy",
                 "desktop-graphics.sh", "vmcenter.desktop", "session.desktop", "disks.desktop",
                 "bluetooth.desktop", "communications.desktop", "gaming.desktop", "plasma-panel.js",
                 "disks.py", "vmcenter.py", "updates.desktop",
                 "vmworkspace.py", "vmquick.py", "quick-launch.desktop", "appimage.desktop",
                 "linuxbox.py", "linuxbox_apps.py", "linuxbox_diagnostics.py",
                 "linuxbox_exchange.py", "linuxbox-create.sh", "linuxbox-net.sh",
                 "rfbclient.py", "sharedframe.py",
                 *("appearance/" + file for file in (
                     "AdamantiumLight.colors", "Akita-Logo.png", "akita-decepticon.svg", "akita-ospreyvr.svg",
                     "akita-supermodem.png", "akita-t150-24.png", "akita-t150-48.png",
                     "akita-t150-128.png", "akita-wais.svg", "themes", "palette.awk", "symbols", "settings-icons",
                     "app-icons", "app-icon-credits", "icon-library", "icon-styles", "icons.awk",
                     "index-light.theme", *(f"preview-{scene}.png" for scene in
                         ("Original", "Ember", "Pearl", "Veil", "Tide", "Aurora", "Dune", "Halo", "Onyx", "Bloom")),
                     *(f"Adamantium{scene}-3840x2160.jpg" for scene in
                         ("Ember", "Pearl", "Aurora", "Dune", "Halo", "Onyx", "Bloom")),
                     "camera-web.svg", "camera-photo.svg", "drive-removable-media-usb.svg",
                     "media-flash-sd.svg", "preferences-system-network.svg", "printer.svg",
                     "user-trash.svg", "user-trash-full.svg",
                     "Adamantium.colors", "Brightness.qml", "ControlPanel.qml", "Controls.qml",
                     "QuickLaunch.qml", "Level.qml", "LockWallpaper.qml", "Main.qml", "Signature.qml", "Sound.qml",
                     "Splash.qml", "Window.qml", "Workspace.qml", "adamantium-app.svg",
                     "adamantium-env.sh", "adamantium-launcher.js", "adamantium-search.svg",
                     "adamantium-vm.svg", "adamantium.svg", "kcminputrc", "capture.svg",
                     "controls.json", "defaults", "desktop-layout.js", "desktoptheme.json", "dock-pins.js",
                     "display.svg", "focus.svg", "index.theme", "install.sh", "kcm-about-distrorc",
                     "FalkonStart.qml", "falkon-start.desktop",
                     "mimeapps.list", "start.html", "start.js", "brave-search.xml", "bing-search.xml",
                     "krunnerrc", "kscreenlockerrc", "ksplashrc", "kwin-framebuffer.sh", "kwinrc", "lock.json",
                     "metadata.desktop", "metadata.json", "network.desktop", "notifications.svg",
                     "opaque.svg",
                     "org.kde.dolphin.svg", "org.kde.kglobalaccel.service", "panel-state.js", "panel.svg",
                     "plasmadiscover.svg", "plasmanotifyrc", "plasmarc", "popup.svg", "tasks.svg",
                     "preferences-system.svg", "quicklaunch.json",
                     "search.desktop", "start-menu.js", "stop-search.sh", "style.conf",
                     "system-software-update.svg", "theme.conf", "topbar-launchers.js", "trash-panel.js",
                     "utilities-system-monitor.svg",
                     "utilities-terminal.svg", "wifi.svg", "window.json", "workspace.json")),
                 *(f"appearance/Adamantium{scene}-{size}.jpg"
                   for scene in ("Veil", "Tide", "Eclipse")
                   for size in ("1920x1080", "2560x1440", "3840x2160", "7680x4320")))
HOST_TOOLS = {"usr/share/examples/bhyve/" + name: "share/examples/bhyve/" + name
              for name in ("vmaccept.py", "acceptance.json", "vmprofile.sh", "vmbench.py", "vmwake.c",
                           "vmcache.py", "gaming.profile", "README.profile",
                           "cachyos-guest-setup.sh", "cachyos-game.sh")}
MANAGER_FILES = {"Makefile", "vm", "vm.8", "lib/vm-native", "lib/vm-perf", "rc.d/vm", "rc.d/vm_network",
                 "lib/vm-os", "lib/vm-run",
                 *(f"{directory}/{guest}.conf" for directory in ("os", "sample-templates")
                   for guest in ("alpine", "fedora-silverblue", "nobara", "steamos")),
                 "src/vm-lockfd.c", "src/vm-waitchange.c", "src/vm-bhyve-inventory", "ui/plasma_window.py"}
RELEASE_SOURCES = {
    *HOST_TOOLS.values(),
    "ADAMANTIUM.md",
    "logos/Adamantium-Logo.svg",
    "logos/Adamantium-Logo-Kit.zip",
    "logos/Adamantium-Loader.zip",
    "logos/SHA256SUMS",
    "logos/build.py",
    "stand/images/Makefile",
    "logos/loader/boot/lua/adamantium.lua",
    "logos/loader/boot/lua/local.lua",
    "logos/loader/manage.sh",
    "logos/loader/tests/check.lua",
    "tools/adamantium/identity.json",
    "tools/adamantium/releases.json",
    "tools/adamantium/product_release.py",
    "tools/adamantium/public_name.json",
    "tools/adamantium/public_name.py",
    "tools/adamantium/RELEASING.md",
    "share/misc/Makefile",
    "tools/adamantium/inventory.py",
    "tools/adamantium/ROADMAP.md",
    "tools/adamantium/RELEASE_BASE.md",
    "tools/adamantium/release_inputs.py",
    "tools/adamantium/core-15.2.lock.json",
    "tools/adamantium/backport_plan.py",
    "tools/adamantium/backport-15.2.json",
    "tools/adamantium/backports/0001-vmm-legacy-cpuid.patch",
    "etc/mtree/BSD.usr.dist",
    "release/Makefile",
    "release/amd64/mkisoimages.sh",
    "release/tools/desktop-usb-image.py",
    "release/tools/fetch-desktop-firmware.py",
    "release/tools/stage-desktop-firmware.py",
    "release/tools/verify-desktop-iso.py",
    "release/tools/stage-akita-apps.py",
    "sys/dev/acpica/acpi.c",
    "sys/kern/sys_generic.c",
    "sys/kern/imgact_elf.c",
    "sys/kern/kern_proc.c",
    "sys/sys/user.h",
    "sys/dev/ntsync/ntsync.c",
    "sys/dev/ntsync/ntsyncvar.h",
    "sys/dev/ntsync/linux_ntsync.c",
    "sys/netgraph/bluetooth/drivers/ubt/ng_ubt_intel.c",
    "sys/netpfil/ipfw/ip_fw_table_algo.c",
    "tests/sys/netpfil/ipfw/table.sh",
    "contrib/lib9p/backend/fs.c",
    "usr.sbin/bhyve/pci_virtio_9p.c",
    "usr.sbin/bhyve/pci_xhci.c",
    "usr.sbin/bhyve/rfb.c",
    "usr.sbin/bhyve/uart_backend.c",
    "usr.sbin/bhyve/tests/Makefile",
    "usr.sbin/bhyve/tests/uart_backend_test.c",
    "usr.sbin/bluetooth/iwmbtfw/iwmbt_fw.c",
    "usr.sbin/bluetooth/iwmbtfw/iwmbt_hw.c",
    "usr.sbin/bluetooth/iwmbtfw/main.c",
    "usr.sbin/makefs/zfs/objset.c",
    "usr.sbin/makefs/tests/makefs_zfs_tests.sh",
    "tools/regression/bluetooth/iwmbtfw/Makefile",
    "tools/regression/bluetooth/iwmbtfw/iwmbtfw_test.c",
    "sys/sys/errno.h",
    "tools/regression/bsdinstall/desktop_profile.py",
    "tools/regression/bsdinstall/desktop_launchers.py",
    "tools/regression/bsdinstall/hardware_page.py",
    "tools/regression/bsdinstall/core_profile.py",
    "tools/regression/bsdinstall/release_core.py",
    "tools/regression/bsdinstall/loader_theme.py",
    "tools/regression/bsdinstall/efi_usb_probe.c",
    "tools/regression/bsdinstall/nvidia_module.py",
    "tools/regression/bsdinstall/usb_boot.py",
    "tools/regression/bsdinstall/workstation_iso.py",
    "tools/tools/nvidia-witness/README.md",
    "tools/tools/nvidia-witness/nv_rwclass.h",
    "tools/tools/nvidia-witness/prepare.py",
    "tools/tools/nvidia-witness/package.py",
    "tools/regression/bsdinstall/viewer_latency.py",
    "usr.sbin/bsdinstall/Makefile",
    *("usr.sbin/bsdinstall/desktop/" + file for file in DESKTOP_FILES),
    "usr.sbin/bsdinstall/scripts/Makefile",
    *INSTALLER.values(),
}
KERNEL_FILES = ("boot/kernel/kernel", "boot/kernel/vmm.ko",
                "boot/kernel/ipfw.ko", "boot/kernel/ng_ubt.ko",
                "boot/kernel/linux64.ko", "boot/kernel/linux.ko",
                "boot/kernel/ntsync.ko", "boot/kernel/linux_ntsync.ko")
BASE_PROGRAMS = ("usr/sbin/bhyve", "usr/sbin/iwmbtfw", "usr/sbin/makefs")
LIVE_BINARIES = (*BASE_PROGRAMS, *KERNEL_FILES)
EXPECTED = {
    "base.txz": ("usr/bin/cc", "usr/bin/clang", "usr/bin/ld.lld",
                 "libexec/ld-elf32.so.1",
                 *BASE_PROGRAMS, "usr/lib/libprivate9p.so.1", *INSTALLER, *HOST_TOOLS,
                 *(ASSETS + "/" + file for file in DESKTOP_FILES),
                 ASSETS + "/vm-bhyve-source.tar.gz"),
    "kernel.txz": KERNEL_FILES,
    "lib32.txz": ("usr/lib32/libc.so.7",
                  "usr/lib32/libc++.so.1", "usr/lib32/libprivate9p.so.1"),
    "src.txz": ("usr/src/Makefile", "usr/src/sys/conf/newvers.sh",
                *("usr/src/" + path for path in sorted(RELEASE_SOURCES))),
    "tests.txz": ("usr/tests/usr.sbin/bhyve/virtio_pci_test",
                  "usr/tests/usr.sbin/bhyve/uart_backend_test",
                  "usr/tests/sys/netpfil/ipfw/table",
                  "usr/tests/usr.sbin/makefs/makefs_zfs_tests"),
}


def digest(path, algorithm="sha256"):
    with path.open("rb") as file:
        return hashlib.file_digest(file, algorithm).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_manager(data, manager):
    """Check for both install targets even without a comparison checkout."""
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as bundle:
        for item in bundle:
            path = PurePosixPath(item.name)
            require(not path.is_absolute() and ".." not in path.parts, "Invalid manager path")
            require(not any(key.startswith(("LIBARCHIVE.xattr.", "SCHILY.xattr."))
                            for key in item.pax_headers),
                    f"Manager archive includes host extended attributes: {path}")
            if item.isdir():
                continue
            require(item.isfile() and str(path) not in seen, f"Invalid manager file: {path}")
            seen.add(str(path))
            source = bundle.extractfile(item).read()
            if str(path) == "Makefile":
                for target in ("install-core", "install-ui"):
                    require(re.search(rf"^{target}:", source.decode(), re.M), f"Manager lacks {target}")
            if manager:
                require(source == (manager / path).read_bytes(), f"Manager source mismatch: {path}")
    require(MANAGER_FILES <= seen, f"Missing manager files: {sorted(MANAGER_FILES - seen)}")


def desktop_components(root, records, names=("xdg-desktop-portal", "nvidia-kmod")):
    """Identify the actual frontend and kernel module on full install media."""
    components = {}
    for name in names:
        entries = [entry for entry in records if entry.get("name") == name]
        require(len(entries) == 1, f"Expected one {name} archive")
        entry = entries[0]
        path = root / entry["file"]
        manifest = json.loads(subprocess.check_output(
            ["bsdtar", "-xOf", path, "+COMPACT_MANIFEST"]))
        require(manifest["name"] == name and manifest["version"] == entry["version"],
                f"Incorrect package identity for {name}")
        components[name] = manifest["version"]
        if name == "nvidia-kmod":
            with subprocess.Popen(["bsdtar", "-xOf", path, "/boot/modules/nvidia.ko"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
                checksum = hashlib.file_digest(proc.stdout, "sha256").hexdigest()
                require(proc.wait() == 0 and checksum != hashlib.sha256().hexdigest(),
                        "Cannot read nvidia.ko from the driver package")
                components["nvidia.ko_sha256"] = checksum
    return components


def known_issues(components):
    problems = []
    version = components["xdg-desktop-portal"]
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:_\d+)?(?:,\d+)?", version)
    if not match or tuple(map(int, match.groups())) < (1, 22, 2):
        problems.append(f"xdg-desktop-portal {version} lacks a verified 1.22.2 crash fix")
    # Check the exact failing module. A local rebuild can have the same pkg version.
    if components["nvidia.ko_sha256"] == (
            "ca9fc60f7a144ed83e7c07f0c1fac70d7a6d8475703f0fa63ed32ee9e640d9b2"):
        problems.append("R11 nvidia.ko triggers a WITNESS warning and leaks memory on unload")
    return problems


def verify_bundle(root):
    manifest = json.loads((root / "bundle.json").read_text())
    require(manifest["version"] == 1, "Unknown desktop bundle format")
    names = set()
    for entry in manifest["files"]:
        relative = PurePosixPath(entry["file"])
        require(not relative.is_absolute() and ".." not in relative.parts and
                relative not in names, f"Invalid bundle filename {relative}")
        path = root / relative
        require(path.is_file() and not path.is_symlink() and
                digest(path) == entry["sha256"], f"Desktop archive changed: {relative}")
        names.add(relative)
    for name in ("meta.conf", "data.pkg", "packagesite.pkg"):
        require(PurePosixPath(name) in names, f"Missing catalogue {name}")
    return manifest


PRIVATE_NVIDIA = "4d8ee3fbd969af22e6e547633bbc7f456b65bb82b0267907ec9d2439506d26a0"
PRIVATE_MODULE = "de275d5f59d35ef0fa3b77d58891e0b86ec64790860f5e831654710672e9a9e2"


def verify_packages(root):
    manifest = verify_bundle(root)
    components = desktop_components(root, manifest["files"])
    count = len(manifest["files"]) - 3
    waypipe = root / "waypipe"
    require(waypipe.exists() == (manifest.get("waypipe") == "separate"),
            "Unexpected or missing Waypipe supplement")
    if waypipe.exists():
        supplement = verify_bundle(waypipe)
        versions = {e["name"]: e["version"] for e in manifest["files"] if "name" in e}
        require(supplement.get("profile") == "waypipe" and "waypipe" not in versions
                and supplement["abi"] == manifest["abi"] and len(supplement["files"]) == 4
                and supplement["repository"] == manifest["repository"],
                "Invalid Waypipe repository")
        components.update(desktop_components(waypipe, supplement["files"], ("waypipe",)))
        entry = next(e for e in supplement["files"] if e.get("name") == "waypipe")
        metadata = json.loads(subprocess.check_output(
            ["bsdtar", "-xOf", waypipe / entry["file"], "+COMPACT_MANIFEST"]))
        require(metadata["abi"] == manifest["abi"] and metadata["origin"] == "net/waypipe"
                and metadata.get("deps") and all(versions.get(name) == dep["version"]
                                                  for name, dep in metadata["deps"].items()),
                "Incompatible Waypipe dependencies")
        count += 1
    update = root / "portal-update"
    if update.exists():
        supplement = verify_bundle(update)
        require(supplement.get("profile") == "portal-update"
                and supplement["abi"] == manifest["abi"] and len(supplement["files"]) == 4,
                "Invalid portal update repository")
        portal = "xdg-desktop-portal"
        components["original_portal"] = components[portal]
        components.update(desktop_components(update, supplement["files"], (portal,)))
        count += 1
    driver = root / "private-nvidia.pkg"
    if driver.exists() or driver.is_symlink():
        base = [e["sha256"] for e in manifest["files"] if e.get("name") == "nvidia-kmod"]
        require(manifest["abi"] == "FreeBSD:16:amd64" and
                base == ["17d2563ceef66b3bdd149b45bfb748365c0ac6826c57be2ab157976bd0e90ee7"] and
                components["nvidia.ko_sha256"] ==
                "ca9fc60f7a144ed83e7c07f0c1fac70d7a6d8475703f0fa63ed32ee9e640d9b2",
                "Incompatible base for private NVIDIA package")
        require(driver.is_file() and not driver.is_symlink() and digest(driver) == PRIVATE_NVIDIA,
                "Unverified private NVIDIA package")
        record = dict(name="nvidia-kmod", version="620.85.02.1600033_1", file=driver.name)
        replacement = desktop_components(root, [record], ("nvidia-kmod",))
        require(replacement["nvidia.ko_sha256"] == PRIVATE_MODULE, "Unexpected NVIDIA module")
        components["original_nvidia"] = components["nvidia-kmod"]
        components["private_nvidia_sha256"] = PRIVATE_NVIDIA
        components.update(replacement)
        count += 1
    return count, components


def verify_live(live, key, data, executable=False):
    path = live / key
    require(path.is_file() and not path.is_symlink() and path.read_bytes() == data,
            f"Live installer mismatch: {key}")
    if executable:
        require(path.stat().st_mode & 0o111, f"Live installer is not executable: {key}")


UPSTREAM_UPDATERS = {"usr/sbin/freebsd-update", "usr/libexec/phttpget",
                     "usr/local/etc/rc.d/firstboot_freebsd_update",
                     "usr/local/etc/rc.d/firstboot_pkg_upgrade"}


def verify_update_commands(iso):
    paths = subprocess.check_output(
        ["xorriso", "-indev", iso, "-find", "/", "-name", "freebsd-update",
         "-or", "-name", "phttpget", "-or", "-name", "firstboot_freebsd_update",
         "-or", "-name", "firstboot_pkg_upgrade", "-exec", "echo", "--"],
        text=True, stderr=subprocess.DEVNULL)
    for line in paths.splitlines():
        path = line.strip("'").lstrip("/")
        require(path not in UPSTREAM_UPDATERS, f"Upstream system updater on live media: {path}")


def verify_distsets(root, source=None, manager=None, full=True, live=None):
    seen_distsets = {}
    for entry in (root / "MANIFEST").read_text().splitlines():
        name, sha, count = entry.split()[:3]
        require(Path(name).name == name and name not in seen_distsets,
                "Invalid distribution name")
        path = root / name
        require(digest(path) == sha, f"Distribution digest failed for {name}")
        expected = set(EXPECTED.get(name, ())) if full else set()
        seen = set()
        total = 0
        with tarfile.open(path, "r|xz") as archive:
            for member in archive:
                total += 1
                key = member.name.removeprefix("./").rstrip("/")
                require(key not in UPSTREAM_UPDATERS, f"Upstream system updater in {name}: {key}")
                if key in expected:
                    require(key not in seen, f"Duplicate archive entry: {key}")
                    seen.add(key)
                    if key in INSTALLER:
                        executable = not key.endswith((".subr", ".lua", ".png", "/adamantium-release"))
                        require(member.isfile() and (not executable or member.mode & 0o111),
                                f"{key} is not an executable installer command or regular library")
                        data = archive.extractfile(member).read()
                        if source:
                            require(data == (source / INSTALLER[key]).read_bytes(),
                                    f"Installer source mismatch: {key}")
                        if live:
                            verify_live(live, key, data, executable)
                    elif key in LIVE_BINARIES:
                        require(member.isfile() and member.size > 0, f"Expected a binary: {key}")
                        executable = key in BASE_PROGRAMS
                        if executable:
                            require(member.mode & 0o111, f"Installed binary is not executable: {key}")
                        if live:
                            binary = live / key
                            require(binary.is_file() and not binary.is_symlink()
                                    and binary.stat().st_size == member.size
                                    and digest(binary) == hashlib.file_digest(
                                        archive.extractfile(member), "sha256").hexdigest(),
                                    f"Live and installed binaries differ: {key}")
                            if executable:
                                require(binary.stat().st_mode & 0o111, f"Live binary is not executable: {key}")
                    elif name == "tests.txz":
                        require(member.isfile() and member.size and member.mode & 0o111,
                                f"Expected an executable regression test: {key}")
                    elif key in HOST_TOOLS:
                        require(member.isfile(), f"Expected a host tool: {key}")
                        data = archive.extractfile(member).read()
                        if source:
                            require(data == (source / HOST_TOOLS[key]).read_bytes(),
                                    f"Host tool mismatch: {key}")
                        if live:
                            verify_live(live, key, data)
                    elif name == "src.txz" or key.startswith(ASSETS + "/"):
                        require(member.isfile(), f"Expected a regular file: {key}")
                if name == "src.txz":
                    require(not any(key.startswith("usr/src/" + folder + "/") or
                                    key == "usr/src/" + folder
                                    for folder in (".desktop-release", ".codex", ".agents", ".aws", ".git")),
                            f"Private workspace data in source archive: {key}")
                    if source and member.isfile() and key.startswith("usr/src/"):
                        relative = key.removeprefix("usr/src/")
                        if relative in RELEASE_SOURCES or relative.startswith("usr.sbin/bsdinstall/desktop/"):
                            require(archive.extractfile(member).read() ==
                                    (source / relative).read_bytes(),
                                    f"Release source mismatch: {relative}")
                if name == "base.txz" and key.startswith(ASSETS + "/") and member.isfile():
                    filename = key.removeprefix(ASSETS + "/")
                    data = archive.extractfile(member).read()
                    if live:
                        verify_live(live, key, data)
                    if filename == "vm-bhyve-source.tar.gz":
                        verify_manager(data, manager)
                    elif source:
                        expected_file = source / "usr.sbin/bsdinstall/desktop" / filename
                        require(data == expected_file.read_bytes(),
                                f"Desktop source mismatch: {filename}")
        require(total == int(count), f"Wrong archive entry count for {name}")
        require(expected <= seen, f"{name} is missing {sorted(expected - seen)}")
        seen_distsets[name] = {"sha256": sha, "entries": total}
    if full:
        require(set(EXPECTED) <= seen_distsets.keys(), "Incomplete workstation distsets")
    return seen_distsets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--manager", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--firmware-only", action="store_true",
                      help="verify a smaller engineering ISO without full desktop packages")
    mode.add_argument("--qualification", action="store_true",
                      help="also reject known desktop and kernel module regressions")
    parser.add_argument("--require-akita", action="store_true",
                        help="require and verify all five optional native application payloads")
    args = parser.parse_args()
    iso = args.iso.absolute()
    boot = subprocess.check_output(
        ["xorriso", "-indev", iso, "-report_el_torito", "plain",
         "-report_system_area", "plain"], text=True, stderr=subprocess.DEVNULL)
    require("BIOS" in boot and "UEFI" in boot and "GPT" in boot,
            "ISO lacks expected BIOS, UEFI or hybrid boot metadata")
    if not args.firmware_only:
        require("GPT backup problems:" not in boot, "Invalid hybrid backup GPT")
        verify_update_commands(iso)
    with tempfile.TemporaryDirectory(prefix="verify-desktop-") as folder:
        root = Path(folder)
        sections = ["freebsd-dist", "freebsd-firmware"]
        live = None
        if not args.firmware_only:
            sections.append("freebsd-desktop")
            live = root / "live"
            extract = ["xorriso", "-osirrox", "on", "-indev", iso]
            for key in (*LIVE_BINARIES, "usr/sbin/bsdinstall", "usr/libexec/bsdinstall", ASSETS,
                        "usr/share/bsdconfig/common.subr", "boot/lua", "boot/images", "etc/rc.d/os-release",
                        "etc/rc.d/cleanvar", "usr/share/examples/bhyve", "usr/share/misc/adamantium-release"):
                (live / key).parent.mkdir(parents=True, exist_ok=True)
                extract.extend(["-extract", "/" + key, live / key])
            subprocess.run(extract, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for section in sections:
            subprocess.run(["xorriso", "-osirrox", "on", "-indev", iso,
                            "-extract", "/usr/" + section, root / section],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        akita = {}
        if args.require_akita:
            sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "usr.sbin/bsdinstall/desktop"))
            import akitaoffline
            cache = root / "freebsd-akita"
            subprocess.run(["xorriso", "-osirrox", "on", "-indev", iso,
                            "-extract", "/usr/freebsd-akita", cache], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            apps = akitaoffline.verify(cache)
            akitaoffline.verify_publisher(cache)
            akita = {"manifest_sha256": digest(cache / "manifest.json"),
                     "files": {app: len(files) for app, files in apps.items()}}
        firmware_root = root / "freebsd-firmware"
        firmware = (firmware_root / "MANIFEST").read_text().splitlines()
        for line in firmware:
            _, name, sha = line.split()
            require(Path(name).name == name and digest(firmware_root / name) == sha,
                    f"Firmware archive changed: {name}")
        count, components = (0, {}) if args.firmware_only else verify_packages(root / "freebsd-desktop")
        issues = known_issues(components) if components else []
        if args.qualification and not args.source:
            parser.error("--qualification requires --source to check the product release map")
        report = {
            "iso": str(iso),
            "bytes": iso.stat().st_size,
            "sha256": digest(iso),
            "sha512": digest(iso, "sha512"),
            "distsets": verify_distsets(root / "freebsd-dist", args.source, args.manager,
                                        full=not args.firmware_only, live=live),
            "live_installer_verified": live is not None,
            "firmware_archives": len(firmware),
            "desktop_archives": count,
            "desktop_components": components,
            "akita_labs": akita,
            "known_issues": issues,
            "bios_uefi_hybrid": True,
        }
        if args.source and not args.firmware_only:
            # Use the verifier's own code, never import from the image or --source.
            sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/adamantium"))
            import product_release
            release, _ = product_release.catalogue(args.source)
            product_release.check_tree(args.source, release)
            plan = product_release.package_plan(args.source, root / "freebsd-desktop", release)
            report["product"] = release
            report["profile_packages"] = {key: len(value) for key, value in plan["profiles"].items()}
        print(json.dumps(report, indent=2))
        if args.qualification and issues:
            raise SystemExit("Desktop qualification failed: " + ", ".join(issues))


if __name__ == "__main__":
    main()
