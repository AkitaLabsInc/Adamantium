#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Run Linux applications through the host ABI, named jails, or SSH guests."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace

sys.path.append("/usr/local/libexec/freebsd-desktop")
import linuxbox_apps as apps


CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "linuxbox"
DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
SUDO = "/usr/local/bin/sudo"
JEXEC = "/usr/sbin/jexec"
SSH = "/usr/bin/ssh"
# Both readiness and capability probes must use a fresh transport. An
# existing control socket could already be forwarding the desktop agent.
SSH_PROBE_OPTIONS = ("-T", "-o", "ControlPath=none", "-o", "ForwardAgent=no",
                     "-o", "ClearAllForwardings=yes")
WAYPIPE = "/usr/local/bin/waypipe"
EXCHANGE = Path("/usr/local/libexec/freebsd-desktop/linuxbox_exchange.py")
if Path(__file__).name == "linuxbox.py":
    EXCHANGE = Path(__file__).with_name("linuxbox_exchange.py")
CREATE = "/usr/local/libexec/freebsd-desktop/linuxbox-create"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
USER = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*\Z")
LOCAL_TYPES = (".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz", ".deb", ".rpm")


def valid_name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError(f"Invalid name {value!r}")
    return value


def network_options(vnet=False, bridge=None, address=None, gateway=None):
    import ipaddress

    if bridge is None and address is None and gateway is None:
        return ["-", "-", "-"] if vnet else []
    if not re.fullmatch(r"bridge[0-9]+", bridge or "") or not address:
        raise ValueError("Provide a bridge and a static IPv4 address with prefix")
    local = ipaddress.IPv4Interface(address)
    subnet = local.network
    if not 1 <= subnet.prefixlen <= 30:
        raise ValueError("Use a prefix from 1 to 30")
    router = ipaddress.IPv4Address(gateway) if gateway else None
    for ip in (local.ip, router):
        if ip is not None and (ip not in subnet or ip in (subnet.network_address, subnet.broadcast_address)
                               or ip.is_loopback or ip.is_multicast or ip.is_reserved or ip.packed[0] == 0):
            raise ValueError("Use unicast addresses on the same subnet")
    if router == local.ip:
        raise ValueError("The gateway must differ from the jail address")
    return [bridge, str(local), str(router) if router else "-"]


def profile_path(name):
    return CONFIG / "profiles" / (valid_name(name) + ".json")


def write_file(path, content, mode=0o600, *, exclusive=False):
    import tempfile

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as output:
            output.write(content)
        os.chmod(temporary, mode)
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_profile(profile):
    if not isinstance(profile, dict):
        raise ValueError("Invalid LinuxBox profile")
    if profile["backend"] not in ("jail", "vm"):
        raise ValueError("Invalid LinuxBox backend")
    valid_name(profile["target"])
    if profile["backend"] == "jail" and profile["target"].isdigit():
        raise ValueError("A LinuxBox profile requires a persistent jail name")
    user = profile["user"]
    if not isinstance(user, str) or user == "root" or not USER.fullmatch(user):
        raise ValueError("A normal guest user is required")
    if profile["manager"] not in ("apt", "dnf", "pacman"):
        raise ValueError("Invalid guest package manager")
    if profile.get("display", "none") not in ("none", "x11", "wayland"):
        raise ValueError("Invalid display mode")
    if profile.get("display") == "wayland" and profile["backend"] != "vm":
        raise ValueError("Waypipe requires an SSH guest")
    if profile.get("start_profile"):
        if profile["backend"] != "vm":
            raise ValueError("Automatic VM startup requires a VM backend")
        valid_name(profile["start_profile"])
    if profile.get("start_guest"):
        if profile["backend"] != "vm" or profile.get("start_profile"):
            raise ValueError("Select one automatic VM startup backend")
        valid_name(profile["start_guest"])
    return profile


def read_profile(name):
    if name == "native":
        return {"backend": "native", "target": "/compat/linux", "manager": "pkg"}
    return validate_profile(json.loads(profile_path(name).read_text()))


def save_profile(name, profile):
    if name == "native" or profile_path(name).exists():
        raise ValueError(f"Profile {name!r} already exists")
    validate_profile(profile)
    write_file(profile_path(name), json.dumps(profile, indent=2) + "\n", exclusive=True)


def privileged(argv):
    if os.geteuid() == 0:
        return argv
    # A terminal uses sudo's normal password prompt. A desktop shortcut can
    # use the installed KDE askpass helper, without passing any passwords.
    prefix = [SUDO]
    if not os.isatty(0):
        helper = Path("/usr/local/bin/ksshaskpass")
        if helper.is_file():
            os.environ.setdefault("SUDO_ASKPASS", str(helper))
            prefix.append("-A")
    return [*prefix, "--", *argv]


def ensure_jail(profile):
    name = profile["target"]
    probe = ["/usr/sbin/jls", "-j", name, "jid"]
    result = subprocess.run(probe,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        if (Path("/etc/jail.conf.d") / (name + ".conf")).is_file():
            start = ["/usr/local/sbin/desktopctl", "jail", "start", name]
        else:
            # Legacy profiles can refer to a section in /etc/jail.conf.
            start = ["/usr/sbin/service", "jail", "onestart", name]
        subprocess.run(privileged(start), check=True)
        subprocess.run(probe, stdout=subprocess.DEVNULL, check=True)


def ensure_vm(profile):
    guest = profile.get("start_guest")
    start = guest or profile.get("start_profile")
    if not start:
        return
    destination = profile["user"] + "@" + profile["target"]
    probe = [SSH, "-x", *SSH_PROBE_OPTIONS, "-o", "BatchMode=yes", "-o", "ConnectTimeout=2",
             "-o", "ConnectionAttempts=1", destination, "true"]

    def ready():
        try:
            return subprocess.run(probe, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=5).returncode == 0
        except subprocess.TimeoutExpired:
            return False

    if ready():
        return
    if guest:
        subprocess.run(privileged(["/usr/local/sbin/vm", "desktop", "ensure", guest]), check=True)
    else:
        subprocess.run(privileged(["/usr/local/sbin/desktopctl", "vm-start", start]), check=True)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if ready():
            return
        time.sleep(2)
    log = (f"Inspect vm info {start} and its vm-bhyve.log" if guest else
           f"See /var/log/freebsd-desktop-vms/{start}.log")
    raise ValueError(f"Guest {start} did not become reachable using its SSH key. {log}")


def command(profile, argv, *, root=False, gui=False, tty=False):
    backend = profile["backend"]
    if backend == "jail":
        args = [JEXEC, "-l",
                "-e", "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]
        environment = []
        if gui and profile.get("display") == "x11":
            display = os.environ.get("DISPLAY")
            authority = profile.get("xauthority")
            if not display or not authority:
                raise ValueError("The jail requires a shared X11 socket and an Xauthority path")
            environment += ["DISPLAY=" + display, "XAUTHORITY=" + authority]
        if not root:
            # Linux userlands use their own passwd database. Resolve the account
            # and its supplementary groups inside the jail with Linux runuser.
            argv = ["/usr/sbin/runuser", "-u", profile["user"], "--", "/usr/bin/env",
                    *environment, "/bin/sh", "-c",
                    'test "$(id -u)" -ne 0 && cd "$HOME" && exec "$@"', "linuxbox", *argv]
        return privileged([*args, profile["target"], *argv])
    if backend == "vm":
        import shlex

        if gui and not root and profile.get("display") == "wayland":
            if not os.environ.get("WAYLAND_DISPLAY"):
                raise ValueError("Waypipe requires a local Wayland session")
            # Avoid sharing DRM nodes or silently falling back to a remote
            # desktop when the guest refuses the Unix socket forward.
            return [WAYPIPE, "--no-gpu", "--ssh-bin", SSH, "--title-prefix",
                    f"[{profile['target']}] ", "ssh", "-T", "-x", "-o", "ForwardAgent=no",
                    "-o", "ExitOnForwardFailure=yes", profile["user"] + "@" + profile["target"],
                    shlex.join(["env", "--", "GDK_BACKEND=wayland", "QT_QPA_PLATFORM=wayland", *argv])]
        args = [SSH, "-X" if gui and profile.get("display") == "x11" else "-x"]
        if tty:
            args.append("-t")
        remote = ["sudo", "--", *argv] if root else argv
        return [*args, profile["user"] + "@" + profile["target"], shlex.join(remote)]
    if root:
        return privileged(argv)
    app = Path(argv[0])
    if not app.is_absolute():
        prefix = Path(profile["target"])
        for directory in ("usr/local/bin", "usr/bin", "bin"):
            candidate = prefix / directory / app
            if candidate.is_file() and os.access(candidate, os.X_OK):
                app = candidate
                break
        else:
            raise ValueError(f"Linux executable {argv[0]!r} is unavailable in {prefix}")
    return [str(app), *argv[1:]]


def isolated_command(instance, argv, *, journal=False):
    """Build a transient system service inside a dedicated Linux guest."""
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", instance):
        raise ValueError("Use a lowercase application ID of up to 32 letters, digits and hyphens")
    if not argv or not re.fullmatch(r"/usr/bin/[A-Za-z0-9_+][A-Za-z0-9_.+-]*", argv[0]):
        raise ValueError("Choose an installed executable under /usr/bin")
    state = "linuxbox-" + instance
    home = "/var/lib/" + state
    properties = [
        "DynamicUser=yes", "StateDirectory=" + state, "StateDirectoryMode=0700",
        "WorkingDirectory=" + home, "UMask=0077", "ProtectSystem=strict",
        "ProtectHome=yes", "PrivateTmp=yes", "PrivateDevices=yes",
        "TemporaryFileSystem=/run", "PrivateNetwork=yes", "RestrictAddressFamilies=AF_UNIX",
        "NoNewPrivileges=yes", "RestrictNamespaces=yes", "ProtectProc=invisible",
        "ProtectKernelTunables=yes", "ProtectControlGroups=yes", "CapabilityBoundingSet=",
    ]
    output = ["--property=StandardOutput=journal", "--property=StandardError=journal",
              "--unit=" + state] if journal else ["--pipe"]
    return ["/usr/bin/systemd-run", "--quiet", "--collect", "--wait", *output,
            "--expand-environment=no", "--setenv=HOME=" + home,
            *("--property=" + p for p in properties), "--", *argv]


def run_isolated(name, instance, argv, *, journal=False):
    profile = read_profile(name)
    if profile["backend"] != "vm":
        raise ValueError("Application isolation requires a Linux VM with systemd")
    service = isolated_command(instance, argv, journal=journal)
    ensure_vm(profile)
    # Guest sudo starts the transient service. The application gets a
    # dynamic unprivileged identity and no forwarded GUI or agent socket.
    remote = command(profile, service, root=True, tty=sys.stdin.isatty())
    subprocess.run([SSH, "-o", "ForwardAgent=no", *remote[1:]], check=True)


def diagnose(name, required, as_json):
    profile = read_profile(name)
    if profile["backend"] == "native" and os.geteuid() == 0:
        raise ValueError("Run desktop diagnostics as a normal user")
    if profile["backend"] == "jail":
        ensure_jail(profile)
    elif profile["backend"] == "vm":
        ensure_vm(profile)
    probe = EXCHANGE.with_name("linuxbox_diagnostics.py").read_text(encoding="utf-8")
    cmd = command(profile, ["python3", "-I", "-B", "-c", probe])
    if profile["backend"] == "vm":
        cmd[1:1] = SSH_PROBE_OPTIONS
    output = subprocess.run(cmd, stdout=subprocess.PIPE, timeout=45, check=True)
    result = json.loads(output.stdout)
    if (not isinstance(result, dict) or type(result.get("uid")) is not int or result["uid"] <= 0
            or not isinstance(result.get("kernel"), str) or not isinstance(result.get("checks"), dict)
            or not result["checks"] or not all(re.fullmatch(r"[a-z0-9_]+", k) and isinstance(v, str)
                                               for k, v in result["checks"].items())):
        raise ValueError("Invalid LinuxBox diagnostic result")
    devices = result.get("vulkan_devices", [])
    if (not isinstance(devices, list) or len(devices) > 64 or
            not all(isinstance(device, dict) and isinstance(device.get("name"), str) and
                    len(device["name"]) <= 256 and isinstance(device.get("api"), str) and
                    re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,4}\.[0-9]{1,4}", device["api"]) and
                    device.get("type") in ("integrated", "discrete", "virtual", "cpu", "other") and
                    type(device.get("graphics_queue")) is bool for device in devices)):
        raise ValueError("Invalid LinuxBox Vulkan device report")
    backend = profile["backend"]
    if "vulkan_devices" in result:
        result["backend"] = backend
    if as_json:
        print(json.dumps(result, sort_keys=True))
    else:
        title = {"native": "Linux ABI", "jail": "Linux jail", "vm": "Linux VM"}[backend]
        print(f'{name}  {title}  Kernel {ascii(result["kernel"])}  UID {result["uid"]}')
        for check, status in result["checks"].items():
            print(f"{check:20} {ascii(status) if status != 'ok' else status}")
        for device in devices:
            kind = "CPU software renderer" if device["type"] == "cpu" else device["type"]
            queue = "graphics queue" if device["graphics_queue"] else "no graphics queue"
            print(f'Vulkan {device["api"]}  {ascii(device["name"])}  {kind}, {queue}')
        if devices:
            print("The driver reports these devices. Physical acceleration and game compatibility "
                  "require a rendering test.")
        if backend != "vm" and result["checks"].get("sandbox_namespaces") != "ok":
            print("Linux namespace isolation is unverified. For Flatpak, choose a Linux VM in "
                  "Quick Launch → Add Linux App.")
    failed = [check for check in required if result["checks"].get(check) != "ok"]
    if failed:
        raise ValueError("Missing Linux features " + ", ".join(failed))


def run_application(name, argv, launcher=None, *, image=None, flatpak=None):
    if not argv:
        raise ValueError("Specify an application")
    profile = read_profile(name)
    if profile["backend"] == "native" and os.geteuid() == 0:
        raise ValueError("Run desktop applications as a normal user")
    if image is not None:
        if name != "native" or flatpak is not None or not launcher:
            raise ValueError("An AppImage requires the native Linux ABI")
        from vmworkspace import WorkspaceStore
        return apps.launch_image(DATA, image, launcher, WorkspaceStore())
    if flatpak is not None:
        require_flatpak_vm(profile, graphical=True)
        argv = ["flatpak", "run", apps.flatpak_id(flatpak)]
    if profile["backend"] == "jail":
        ensure_jail(profile)
    elif profile["backend"] == "vm":
        ensure_vm(profile)
    args = command(profile, argv, gui=True, tty=sys.stdin.isatty() and not profile.get("display") == "x11")
    if launcher:
        from vmworkspace import WorkspaceStore
        WorkspaceStore().remember(used="app/" + launcher)
    os.execv(args[0], args)


def exchange(args):
    """Keep file and clipboard access in the unprivileged SSH account."""
    import importlib.util
    import shlex

    profile = read_profile(args.profile)
    if profile["backend"] != "vm" or os.geteuid() == 0:
        raise ValueError("Use an SSH guest profile and your normal desktop account")
    code = EXCHANGE.read_text(encoding="utf-8")
    spec = importlib.util.spec_from_file_location("linuxbox_exchange", EXCHANGE)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    if args.action == "clipboard":
        action = "copy" if args.direction == "to-guest" else "paste"
        value = args.guest_display
        helper.clipboard(action == "copy", value)
    else:
        action = "put" if args.action == "send" else "get"
        value = helper.filename(args.name or args.path.name)
    ensure_vm(profile)
    argv = [SSH, "-x", "-T", "-o", "BatchMode=yes", "-o", "ForwardAgent=no",
            "-o", "ClearAllForwardings=yes", "-o", "ServerAliveInterval=10",
            "-o", "ServerAliveCountMax=3", profile["user"] + "@" + profile["target"],
            shlex.join(["python3", "-I", "-c", code, action, value])]
    if action == "copy":
        subprocess.run(argv, input=helper.paste(), stdout=subprocess.DEVNULL, check=True, timeout=20)
        return
    with subprocess.Popen(argv, stdin=subprocess.PIPE if action == "put" else subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL if action == "put" else subprocess.PIPE) as proc:
        def finish():
            if proc.wait(timeout=30):
                raise ValueError("Guest exchange failed")

        try:
            if action == "put":
                helper.send(args.path, proc.stdin)
                proc.stdin.close()
                finish()
            elif action == "get":
                helper.receive(proc.stdout, args.path, finish)
            else:
                data = helper.text(proc.stdout)
                finish()
                helper.copy(data)
        finally:
            if proc.poll() is None:
                proc.kill()


def package_command(manager, items, local=False):
    if manager == "apt":
        return ["/usr/bin/apt-get", "install", "--", *items]
    if manager == "dnf":
        return ["/usr/bin/dnf", "install", "--", *items]
    if manager == "pacman":
        return ["/usr/bin/pacman", "-U" if local else "-S", "--", *items]
    if manager != "pkg" or local:
        raise ValueError("Unsupported package manager or archive")
    # Validate the entire batch before prompting for host privileges. The
    # managed installer verifies the catalog and dependencies for each item.
    if not items or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9+_.-]{0,254}", item)
                        for item in items):
        raise ValueError("Specify exact package names for native installation")
    return ["/usr/local/bin/adam", "apps", "install", *items]


def local_type(path):
    return next((kind for kind in LOCAL_TYPES if str(path).endswith(kind)), None)


def install(name, packages):
    profile = read_profile(name)
    manager = profile["manager"]
    repository, local = [], []
    for package in packages:
        kind = local_type(package)
        if kind:
            path = Path(package).expanduser()
            if not path.is_file():
                raise ValueError(f"Local package {path} does not exist")
            local.append((path, kind))
        else:
            repository.append(package)
    if local and manager == "pkg":
        raise ValueError("Install Linux distribution packages in a jail or VM profile")
    if local and any({"apt": ".deb", "dnf": ".rpm"}.get(manager, kind) != kind
                     or (manager == "pacman" and not kind.startswith(".pkg.tar."))
                     for _, kind in local):
        raise ValueError("Package format does not match the guest package manager")

    if profile["backend"] == "jail":
        ensure_jail(profile)
    elif profile["backend"] == "vm":
        ensure_vm(profile)

    if repository:
        subprocess.run(command(profile, package_command(manager, repository),
                               root=True, tty=sys.stdin.isatty()), check=True)
    if not local:
        return

    # Transfer local archives using the guest user's private temporary directory.
    # The remote command is constructed from separately quoted arguments.
    temp = subprocess.check_output(command(profile, ["mktemp", "-d", "/tmp/linuxbox.XXXXXXXX"]),
                                   text=True).strip()
    if not re.fullmatch(r"/tmp/linuxbox\.[A-Za-z0-9]+", temp):
        raise ValueError("The guest returned an unexpected temporary directory")
    try:
        files = []
        for index, (path, kind) in enumerate(local):
            destination = f"{temp}/package-{index}{kind}"
            with path.open("rb") as source:
                subprocess.run(command(profile, ["/bin/sh", "-c", 'umask 077; cat > "$1"',
                                                  "linuxbox-copy", destination]), stdin=source, check=True)
            files.append(destination)
        subprocess.run(command(profile, package_command(manager, files, local=True),
                               root=True, tty=sys.stdin.isatty()), check=True)
    finally:
        subprocess.run(command(profile, ["/bin/rm", "-rf", "--", temp]), check=False)


def desktop_string(value):
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r")


def export_application(args, **metadata):
    read_profile(args.profile)
    valid_name(args.launcher)
    if not args.command:
        raise ValueError("Specify an application")
    launch = CONFIG / "launchers" / (args.launcher + ".json")
    entry = DATA / "applications" / ("linuxbox-" + args.launcher + ".desktop")
    name = desktop_string(args.title)
    if "image" in metadata:
        icon = apps.themed_icon(args.path.stem, appimage=True)
    else:
        icon = apps.themed_icon(metadata.get("flatpak") or Path(args.command[0]).name)
    shortcut = {"profile": args.profile, "argv": args.command, "title": args.title, **metadata}
    if icon:
        shortcut["theme_icon"] = icon
    elif metadata:
        path = DATA / "linuxbox/icons" / (args.launcher + ".svg")
        write_file(path, apps.launcher_icon(args.title, "flatpak" in metadata))
        icon = desktop_string(str(path))
    else:
        icon = "adamantium"
    write_file(launch, json.dumps(shortcut, indent=2) + "\n")
    desktop = "--desktop " if metadata else ""
    write_file(entry, f"[Desktop Entry]\nType=Application\nName={name}\n"
                      f"Exec=/usr/local/bin/linuxbox launch {desktop}{args.launcher}\n"
                      f"Icon={icon}\nCategories=Utility;\nTerminal=false\n", 0o644)
    print(entry)


def require_flatpak_vm(profile, *, graphical):
    apps.normal_user()
    if profile["backend"] != "vm":
        raise ValueError("Flatpak needs Linux namespaces. Choose a Linux VM in Quick Launch → Add Linux App.")
    if graphical and profile.get("display") not in ("x11", "wayland"):
        raise ValueError("Choose a Linux VM profile with X11 forwarding or Wayland via Waypipe.")


def flatpak_profile(name, *, graphical=False):
    profile = read_profile(name)
    require_flatpak_vm(profile, graphical=graphical)
    ensure_vm(profile)
    return profile


def flatpak_probe(profile, argv):
    cmd = command(profile, argv)
    cmd[1:1] = [*SSH_PROBE_OPTIONS, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=30, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise ValueError("The Linux VM took too long. Check the VM and try again.") from None
    if result.returncode == 255:
        raise ValueError("Check the VM’s SSH host key and sign in with your SSH key first.")
    if result.returncode == 127:
        raise ValueError("Install Flatpak in the Linux VM and try again.")
    return result


# One noninteractive SSH connection for the selected VM. Pass the validated
# ID as a positional argument, never as shell source. Leave stdout for the
# app list so runtime output cannot become the name of a desktop shortcut.
FLATPAK_CHECK = r"""
command -v flatpak >/dev/null || exit 127
if ! flatpak run --sandbox --command=/usr/bin/test "$1" -r /.flatpak-info >&2; then
    flatpak info --show-ref "$1" >/dev/null 2>&1 || exit 10
    exit 11
fi
flatpak run --command=/bin/sh "$1" -c "$2" >&2
case $? in
    0) ;;
    14) exit 14 ;;
    15) exit 15 ;;
    *) exit 12 ;;
esac
if [ "$3" = add ]; then
    flatpak list --app --columns=application,name || exit 13
fi
"""

# The session-bus socket alone cannot establish whether a portal responds.
# A property read exercises the app's own filtered D-Bus connection without
# opening a URI, forwarding the desktop or granting new permissions.
FLATPAK_BUS = 'test -S "$XDG_RUNTIME_DIR/bus" || exit 1'
FLATPAK_PORTAL = FLATPAK_BUS + r"""
if [ -x /usr/bin/gdbus ]; then
    /usr/bin/gdbus call --session --timeout 5 --dest org.freedesktop.portal.Desktop \
        --object-path /org/freedesktop/portal/desktop --method org.freedesktop.DBus.Properties.Get \
        org.freedesktop.portal.OpenURI version >/dev/null || exit 14
elif [ -x /usr/bin/dbus-send ]; then
    /usr/bin/dbus-send --session --print-reply --reply-timeout=5000 \
        --dest=org.freedesktop.portal.Desktop /org/freedesktop/portal/desktop \
        org.freedesktop.DBus.Properties.Get string:org.freedesktop.portal.OpenURI string:version \
        >/dev/null || exit 14
else
    exit 15
fi
"""


def check_flatpak(name, app_id, require_portal=False):
    identity = apps.flatpak_id(app_id)
    profile = flatpak_profile(name)
    result = check_flatpak_profile(profile, identity)
    warning = {
        14: "OpenURI portal unavailable. Check the VM’s desktop session and xdg-desktop-portal service.",
        15: "Portal unverified. The app runtime needs gdbus or dbus-send for this check.",
    }.get(result.returncode)
    if require_portal and warning:
        raise ValueError(warning)
    print(f"Sandbox opened for {identity} in {name}.", warning or "The OpenURI portal responded.")


def check_flatpak_profile(profile, identity, *, add=False):
    # Only an explicit check should contact the desktop portal. Adding an
    # app still requires sandbox metadata and the VM's session-bus socket.
    result = flatpak_probe(profile, ["/bin/sh", "-c", FLATPAK_CHECK, "linuxbox", identity,
                                     FLATPAK_BUS if add else FLATPAK_PORTAL, "add" if add else "check"])
    if result.returncode == 10:
        raise ValueError(f"{identity} is not installed. Check the app ID and the selected VM.")
    if result.returncode == 12:
        raise ValueError("Could not verify the Flatpak session bus. Check the VM's "
                         "desktop session and the app's runtime.")
    if result.returncode == 13:
        raise ValueError("Could not list installed Flatpaks in the VM.")
    if result.returncode and (add or result.returncode not in (14, 15)):
        raise ValueError("Could not verify the sandbox. Check that the app and its runtime "
                         "are installed, the runtime has /usr/bin/test and the VM allows "
                         "Bubblewrap to create namespaces.")
    return result


def installed_flatpaks(profile):
    result = flatpak_probe(profile, ["flatpak", "list", "--app", "--columns=application,name"])
    if result.returncode:
        raise ValueError("Could not list Flatpaks. Check guest SSH access and install Flatpak in the VM.")
    return apps.flatpak_rows(result.stdout)


def add_application(args):
    if args.launcher:
        valid_name(args.launcher)
    if args.action == "appimage":
        digest = apps.import_image(DATA, args.path)
        args.profile = "native"
        args.launcher = args.launcher or "appimage-" + digest[:24]
        args.title = args.title or args.path.stem
        args.command = [str(apps.image_path(DATA, digest))]
        export_application(args, image=digest)
    else:
        app_id = apps.flatpak_id(args.app_id)
        if args.install_from:
            valid_name(args.install_from)
        profile = flatpak_profile(args.profile, graphical=True)
        if args.install_from:
            install = ["flatpak", "install", "--user", args.install_from, app_id]
            subprocess.run(command(profile, install, tty=sys.stdin.isatty()), check=True)
        installed = apps.flatpak_rows(check_flatpak_profile(profile, app_id, add=True).stdout)
        if app_id not in installed:
            raise ValueError(f"{app_id} is not installed in {args.profile}. "
                             "Install it in the VM or select an existing remote with --install-from.")
        import hashlib
        digest = hashlib.sha256(f"{args.profile}/{app_id}".encode()).hexdigest()
        args.launcher = args.launcher or "flatpak-" + digest[:24]
        args.title = args.title or installed[app_id]
        args.command = ["flatpak", "run", app_id]
        export_application(args, flatpak=app_id)


def launch_application(args):
    path = CONFIG / "launchers" / (valid_name(args.launcher) + ".json")
    saved = json.loads(path.read_text())
    if (not isinstance(saved, dict) or not isinstance(saved.get("argv"), list)
            or not all(isinstance(arg, str) for arg in saved["argv"])):
        raise ValueError("Invalid application shortcut")
    run_application(saved["profile"], saved["argv"], args.launcher,
                    image=saved.get("image"), flatpak=saved.get("flatpak"))


def launch_shortcut(args):
    try:
        launch_application(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        if args.desktop:
            from PyQt6.QtWidgets import QApplication, QMessageBox
            qt = QApplication([])
            dialog = QMessageBox(QMessageBox.Icon.Warning, "Linux app", "Could not open this app.")
            dialog.setInformativeText(str(exc))
            dialog.exec()
        raise


def main():
    # Menu and dock shortcuts have two fixed forms. Avoid building the
    # entire CLI on every click. All other forms still go through argparse.
    if (sys.argv[1:-1] in (["launch"], ["launch", "--desktop"]) and
            NAME.fullmatch(sys.argv[-1])):
        return launch_shortcut(SimpleNamespace(launcher=sys.argv[-1], desktop=len(sys.argv) == 4))

    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    doctor = commands.add_parser("doctor", help="check Linux application capabilities in the target")
    doctor.add_argument("profile")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--require", action="append", default=[], metavar="CHECK",
                        help="fail if missing or unavailable. vulkan_device accepts CPU renderers. "
                             "vulkan_gpu requires a GPU advertising a graphics queue, including virtual GPUs")
    add = commands.add_parser("add", help="register a prepared jail or SSH guest")
    add.add_argument("name")
    add.add_argument("backend", choices=["jail", "vm"])
    add.add_argument("target", help="jail name or SSH host alias")
    add.add_argument("--user", required=True)
    add.add_argument("--manager", choices=["apt", "dnf", "pacman"], required=True)
    add.add_argument("--display", choices=["none", "x11", "wayland"], default="none")
    add.add_argument("--xauthority", help="Xauthority file inside a jail with a shared X11 socket")
    startup = add.add_mutually_exclusive_group()
    startup.add_argument("--start-profile", type=valid_name, help="start a prepared bhyve profile on demand")
    startup.add_argument("--start-guest", type=valid_name, help="start a vm-bhyve guest on demand")
    create = commands.add_parser("create", help="bootstrap a Debian Linux jail")
    create.add_argument("name")
    create.add_argument("--suite", default="stable")
    create.add_argument("--vnet", action="store_true", help="private network stack, loopback only by default")
    create.add_argument("--bridge", help="attach VNET to an existing bridgeN")
    create.add_argument("--address", help="static jail IPv4 address/prefix")
    create.add_argument("--gateway", help="optional gateway on the same subnet")
    isolated = commands.add_parser("isolated", help="run an offline CLI in a private guest service")
    isolated.add_argument("--journal", action="store_true",
                          help="batch job with output recorded in the guest journal instead of SSH")
    isolated.add_argument("profile")
    isolated.add_argument("instance", help="persistent per-application storage ID in this VM")
    isolated.add_argument("command", nargs=argparse.REMAINDER)
    for action in ("run", "install"):
        sub = commands.add_parser(action)
        sub.add_argument("profile")
        sub.add_argument("command", nargs=argparse.REMAINDER)
    send = commands.add_parser("send", help="upload a regular file into the guest's private ~/LinuxBox")
    send.add_argument("profile")
    send.add_argument("path", type=Path)
    send.add_argument("--name", help="guest filename, defaults to the local filename")
    receive = commands.add_parser("receive", help="download a guest ~/LinuxBox file without overwriting")
    receive.add_argument("profile")
    receive.add_argument("name")
    receive.add_argument("path", type=Path)
    clip = commands.add_parser("clipboard", help="copy plain text once, in the chosen direction")
    clip.add_argument("profile")
    clip.add_argument("direction", choices=["to-guest", "from-guest"])
    clip.add_argument("--guest-display", default="wayland-0", help="guest session, e.g. wayland-0 or :0")
    export = commands.add_parser("export", help="add an application menu shortcut")
    export.add_argument("profile")
    export.add_argument("launcher")
    export.add_argument("title")
    export.add_argument("command", nargs=argparse.REMAINDER)
    image = commands.add_parser("appimage", help="add a trusted Type 2 AppImage to Quick Launch")
    image.add_argument("path", type=Path)
    flatpaks = commands.add_parser("flatpaks", help="list Flatpaks installed in a Linux VM")
    flatpaks.add_argument("profile")
    flatpaks.add_argument("--json", action="store_true")
    check = commands.add_parser("flatpak-check", help="test a Flatpak sandbox in a Linux VM")
    check.add_argument("profile")
    check.add_argument("app_id")
    check.add_argument("--require-portal", action="store_true",
                       help="require the OpenURI desktop portal to respond inside the sandbox")
    flatpak = commands.add_parser("flatpak", help="add a Linux VM Flatpak to Quick Launch")
    flatpak.add_argument("profile")
    flatpak.add_argument("app_id")
    flatpak.add_argument("--install-from", metavar="REMOTE",
                         help="install for the guest user from this configured remote first")
    for sub in (image, flatpak):
        sub.add_argument("--title", help="display name")
        sub.add_argument("--launcher", help="stable shortcut ID, replaces a shortcut with the same ID")
    launch = commands.add_parser("launch")
    launch.add_argument("--desktop", action="store_true", help="show launch failures in Plasma")
    launch.add_argument("launcher")
    commands.add_parser("list")
    args = parser.parse_args()

    if args.action == "doctor":
        diagnose(args.profile, args.require, args.json)
    elif args.action == "add":
        if (args.start_profile or args.start_guest) and args.backend != "vm":
            raise ValueError("Automatic VM startup requires a VM backend")
        save_profile(args.name, {key: getattr(args, key) for key in
                                ("backend", "target", "user", "manager", "display", "xauthority", "start_profile", "start_guest")})
    elif args.action == "create":
        valid_name(args.name)
        if len(args.name) > 63 or "." in args.name or args.name.isdigit():
            raise ValueError("A new jail name may contain letters, digits, underscores or hyphens and must contain a non-digit")
        if args.name == "native" or profile_path(args.name).exists():
            raise ValueError("Profile already exists")
        import pwd
        user = pwd.getpwuid(os.getuid())
        net = network_options(args.vnet, args.bridge, args.address, args.gateway)
        subprocess.run(privileged([CREATE, args.name, user.pw_name, str(user.pw_uid), args.suite, *net]), check=True)
        profile = {"backend": "jail", "target": args.name, "user": user.pw_name,
                   "manager": "apt", "display": "none"}
        save_profile(args.name, profile)
        ensure_jail(profile)
    elif args.action in ("send", "receive", "clipboard"):
        exchange(args)
    elif args.action == "isolated":
        run_isolated(args.profile, args.instance, args.command, journal=args.journal)
    elif args.action == "run":
        run_application(args.profile, args.command)
    elif args.action == "install":
        if not args.command:
            raise ValueError("Specify at least one package")
        install(args.profile, args.command)
    elif args.action == "export":
        export_application(args)
    elif args.action in ("appimage", "flatpak"):
        if args.action == "appimage" and __name__ == "__main__":
            # QProcess.terminate() must unwind an interrupted temporary copy.
            import signal
            signal.signal(signal.SIGTERM, signal.default_int_handler)
        add_application(args)
    elif args.action == "flatpak-check":
        check_flatpak(args.profile, args.app_id, args.require_portal)
    elif args.action == "flatpaks":
        installed = installed_flatpaks(flatpak_profile(args.profile))
        print(json.dumps(installed) if args.json else
              "\n".join(f"{key}\t{title}" for key, title in installed.items()))
    elif args.action == "launch":
        launch_shortcut(args)
    elif args.action == "list":
        print("native\tLinux ABI")
        for path in sorted((CONFIG / "profiles").glob("*.json")):
            profile = read_profile(path.stem)
            print(f"{path.stem}\t{profile['backend']}\t{profile['target']}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except subprocess.TimeoutExpired:
        sys.exit("linuxbox: operation timed out")
    except subprocess.CalledProcessError as error:
        sys.exit(f"linuxbox: command failed with status {error.returncode}")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"linuxbox: {error}", file=sys.stderr)
        sys.exit(1)
