#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Inspect and manage the Tailscale VPN service and client on FreeBSD."""

import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit


TAILSCALE = "/usr/local/bin/tailscale"
DAEMON = "/usr/local/bin/tailscaled"
SERVICE_CMD = "/usr/sbin/service"
SERVICE = "tailscaled"
SYSRC = "/usr/sbin/sysrc"
PKG = "/usr/local/sbin/pkg"
RC_SCRIPT = Path("/usr/local/etc/rc.d/tailscaled")
RCVAR = "tailscaled_enable"
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)+")
STATES = {
    "Running": ("Connected", True, True),
    "Starting": ("Starting", False, True),
    "Stopped": ("Disconnected", False, True),
    "NeedsLogin": ("Login required", False, False),
    "NeedsMachineAuth": ("Machine approval required", False, True),
    "NoState": ("Not initialized", False, False),
}
ACTIVE_STATES = {"Connected", "Connecting", "Starting"}
TRUE_VALUES = {"yes", "true", "on", "1"}


def installed():
    return os.path.isfile(TAILSCALE) and os.access(TAILSCALE, os.X_OK)


def daemon_installed():
    return os.path.isfile(DAEMON) and os.access(DAEMON, os.X_OK)


def service_available():
    return RC_SCRIPT.is_file()


def service_running(read):
    runner = read if callable(read) else getattr(read, "run", None)
    if runner is None:
        return False
    try:
        # Inventory returns None for a failed probe. A successful rc script
        # can produce an empty string. The admin runner raises on failure.
        return runner(SERVICE_CMD, SERVICE, "onestatus", timeout=10) is not None
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return False


def boot_enabled(read):
    runner = read if callable(read) else read.run
    try:
        text = runner(SYSRC, "-in", RCVAR, timeout=10, optional=True) or ""
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return False
    return text.strip().lower() in TRUE_VALUES


def json_objects(text):
    """Decode each top-level JSON object in client output, skipping noise."""
    decoder = json.JSONDecoder()
    found = []
    text = text or ""
    index = 0
    while True:
        start = text.find("{", index)
        if start < 0:
            break
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            index = start + 1
            continue
        if isinstance(value, dict):
            found.append(value)
        index = max(start + 1, end)
    return found


def parse_json_object(text):
    objects = json_objects(text)
    if not objects:
        raise ValueError("Could not read the Tailscale connection status.")
    return objects[0]


def nested(value, *keys):
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def clean(value, limit=160):
    if not isinstance(value, str):
        return ""
    text = "".join(character for character in " ".join(value.split())
                   if character.isprintable())
    return text[:limit]


def parse_status(text):
    data = parse_json_object(text)
    backend = clean(data.get("BackendState"), 60)
    if backend in STATES:
        state, connected, logged_in = STATES[backend]
    elif backend:
        state, connected, logged_in = backend, False, False
    else:
        state, connected, logged_in = "Not initialized", False, False
    hostname = clean(nested(data, "Self", "HostName"), 253)
    dns_name = clean(nested(data, "Self", "DNSName"), 253).rstrip(".")
    tailnet = clean(nested(data, "CurrentTailnet", "Name"), 200)
    addresses = []
    raw_addresses = data.get("TailscaleIPs")
    if isinstance(raw_addresses, list):
        for value in raw_addresses[:16]:
            if not isinstance(value, str):
                continue
            try:
                address = ipaddress.ip_address(value.strip())
            except ValueError:
                continue
            addresses.append(str(address))
    addresses = list(dict.fromkeys(addresses))
    peers = peers_online = 0
    raw_peers = data.get("Peer")
    if isinstance(raw_peers, dict):
        for peer in raw_peers.values():
            if isinstance(peer, dict):
                peers += 1
                if peer.get("Online") is True:
                    peers_online += 1
    return {"state": state, "connected": connected, "logged_in": logged_in,
            "hostname": hostname, "dns_name": dns_name, "tailnet": tailnet,
            "ips": addresses, "peers": peers, "peers_online": peers_online}


def version_tuple(value):
    match = VERSION.search(value or "")
    if not match:
        return ()
    return tuple(int(part) for part in match.group(0).split("."))


def newer(candidate, current):
    left, right = version_tuple(candidate), version_tuple(current)
    return bool(left and right and left > right)


def command_version(read):
    try:
        text = read(TAILSCALE, "--version", timeout=10) or ""
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return ""
    match = VERSION.search(text)
    return match.group(0) if match else ""


def repository_version(read):
    try:
        text = read(PKG, "rquery", "-U", "%v", "tailscale", timeout=10) or ""
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return ""
    match = VERSION.search(text)
    return match.group(0) if match else ""


def inventory(read):
    present = installed()
    daemon = daemon_installed()
    service = service_available()
    running = service_running(read) if service or daemon else False
    result = {
        "installed": present,
        "daemon": daemon,
        "service": service,
        "running": running,
        "state": "Not installed" if not present else ("Daemon offline" if not running else "Unknown"),
        "connected": False,
        "logged_in": None,
        "hostname": "",
        "dns_name": "",
        "tailnet": "",
        "ips": [],
        "peers": 0,
        "peers_online": 0,
        "version": "",
        "repository": "",
        "update_available": False,
        "error": "",
    }
    if present:
        result["version"] = command_version(read)
        if running:
            try:
                result.update(parse_status(read(TAILSCALE, "status", "--json", timeout=10) or ""))
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                result["state"] = "Status unavailable"
                result["error"] = str(error)
    result["repository"] = repository_version(read)
    result["update_available"] = newer(result["repository"], result["version"])
    return result


def valid_auth_url(value):
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if not 1 <= len(url) <= 2048 or not url.isascii():
        return ""
    if any(character.isspace() or ord(character) < 32 or ord(character) == 127
           for character in url) or "\\" in url:
        return ""
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return ""
    if (parts.scheme != "https" or not parts.netloc or not hostname or "@" in parts.netloc
            or parts.username is not None or parts.password is not None or port not in (None, 443)):
        return ""
    return url


def auth_url(value):
    for item in json_objects(value):
        url = valid_auth_url(item.get("AuthURL"))
        if url:
            return url
    return ""


def capture(net, *args, timeout=10):
    runner = getattr(net, "capture", None)
    if callable(runner):
        return runner(*args, timeout=timeout)
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, errors="replace", timeout=timeout)
    return result.returncode, result.stdout or "", result.stderr or ""


def status_result(net):
    try:
        code, output, _error = capture(net, TAILSCALE, "status", "--json", timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not read the Tailscale connection status.") from error
    if code and not (output or "").strip():
        raise ValueError("Could not read the Tailscale connection status.")
    return parse_status(output or "")


def tor_active():
    try:
        import torsettings
    except ImportError:
        return False
    try:
        state = torsettings.load_state()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return True
    return bool(state["system"] or state["vms"])


def require_no_tor(message):
    if tor_active():
        raise ValueError(message)


def blocking(read):
    """Return True when Tailscale is active or connecting and would conflict with Tor."""
    if not installed() or not service_running(read):
        return False
    try:
        status = parse_status(read(TAILSCALE, "status", "--json", timeout=10) or "")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return True
    return bool(status["connected"] or status["state"] in ACTIVE_STATES)


def require_client():
    if not installed():
        raise ValueError("Install the Tailscale package to manage it here.")


def require_daemon(read):
    if not daemon_installed() and not service_available():
        raise ValueError("The Tailscale daemon is not installed.")
    if not service_running(read):
        raise ValueError("Start the Tailscale daemon first.")


def run_client(net, *args, timeout=30):
    require_client()
    try:
        return net.run(TAILSCALE, *args, timeout=timeout)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("The Tailscale client could not complete the request. "
                         "Check the daemon and try again.") from error


def manage_daemon(net, value):
    if value not in ("on", "off"):
        raise ValueError("Choose on or off.")
    if not daemon_installed():
        raise ValueError("The Tailscale daemon is not installed.")
    if not service_available():
        raise ValueError("The Tailscale service script is missing.")
    running = service_running(net)
    enabled = boot_enabled(net)
    if value == "on":
        if running and enabled:
            return
        if not enabled:
            try:
                net.run(SYSRC, RCVAR + "=YES", timeout=10)
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                raise ValueError("Could not enable the Tailscale daemon at boot.") from error
        if running:
            return
        try:
            net.run(SERVICE_CMD, SERVICE, "onestart", timeout=30)
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            if not enabled:
                try:
                    net.run(SYSRC, "-ix", RCVAR, timeout=10, optional=True)
                except (ValueError, OSError, subprocess.TimeoutExpired):
                    pass
            raise ValueError("Could not start the Tailscale daemon.") from error
    else:
        if running:
            try:
                net.run(SERVICE_CMD, SERVICE, "onestop", timeout=30)
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                raise ValueError("Could not stop the Tailscale daemon.") from error
        try:
            net.run(SYSRC, "-ix", RCVAR, timeout=10, optional=True)
        except (ValueError, OSError, subprocess.TimeoutExpired) as error:
            raise ValueError("Could not disable the Tailscale daemon at boot.") from error


def login(net):
    require_client()
    require_no_tor("Disable transparent Tor routing before signing in to Tailscale.")
    require_daemon(net)
    try:
        code, output, _error = capture(net, TAILSCALE, "up", "--json",
                                       "--timeout=2s", timeout=15)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not start Tailscale sign-in. Ensure the daemon is running "
                         "and try again.") from error
    objects = json_objects(output)
    url = auth_url(output)
    if url:
        print("Open this link to sign in to Tailscale:")
        print(url)
        return
    states = [clean(item.get("BackendState"), 60) for item in objects
              if isinstance(item.get("BackendState"), str)]
    if "Running" in states:
        print("Tailscale is connected.")
        return
    if "NeedsMachineAuth" in states:
        print("Approve this device in the Tailscale admin console, then refresh.")
        return
    if code == 0:
        if not states:
            print("Tailscale is connected.")
            return
        if any(state in ("Starting", "Stopped") for state in states):
            print("Tailscale is connecting.")
            return
    raise ValueError("Could not start Tailscale sign-in. Ensure the daemon is running "
                     "and try again.")


def connect(net):
    require_daemon(net)
    require_no_tor("Disable transparent Tor routing before connecting Tailscale VPN.")
    status = status_result(net)
    if status["connected"]:
        return
    if status["state"] == "Machine approval required":
        raise ValueError("Approve this device in the Tailscale admin console before connecting.")
    if not status["logged_in"]:
        raise ValueError("Log in to Tailscale first.")
    run_client(net, "up", "--timeout=10s")


def disconnect(net):
    require_daemon(net)
    run_client(net, "down")


def logout(net):
    require_daemon(net)
    run_client(net, "logout")


def install():
    import portsapps
    try:
        portsapps.main(["install", "tailscale"])
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"Could not install Tailscale: {error}") from error
    if not installed():
        raise ValueError("Tailscale installation did not complete.")


def main(args, values=None, net=None, acquire=True):
    args = list(args)
    if not args:
        raise ValueError("Choose a Tailscale action.")
    if net is None:
        import networksettings as net_module
        net = net_module
    action = args[0]
    if action == "status" and len(args) == 1:
        def reader(*command, **options):
            try:
                return net.run(*command, **options)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                return None
        print(json.dumps(inventory(reader), sort_keys=True))
        return
    if os.geteuid() != 0 or os.uname().sysname != "FreeBSD":
        raise ValueError("Run with sudo or use System Settings.")
    import networksettings
    if acquire:
        with networksettings.lock():
            return main(args, values=values, net=net, acquire=False)
    if action == "install" and len(args) == 1:
        install()
    elif action == "daemon" and len(args) == 2:
        manage_daemon(net, args[1])
    elif action == "login" and len(args) == 1:
        login(net)
    elif action == "logout" and len(args) == 1:
        logout(net)
    elif action == "connect" and len(args) == 1:
        connect(net)
    elif action == "disconnect" and len(args) == 1:
        disconnect(net)
    else:
        raise ValueError("Invalid Tailscale VPN request.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
