#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Inspect and manage the Mullvad VPN daemon and command-line client."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


MULLVAD = "/usr/local/bin/mullvad"
DAEMON = "/usr/local/sbin/mullvad-daemon"
SERVICE_CMD = "/usr/sbin/service"
SERVICE = "mullvad_daemon"
PKG = "/usr/local/sbin/pkg"
RC_SCRIPT = Path("/usr/local/etc/rc.d/mullvad_daemon")
ACCOUNT = re.compile(r"[0-9]{16}")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)+")
ACTIVE_STATES = {"connected", "connecting", "disconnecting"}
TRUE_VALUES = {"on", "true", "yes", "enabled", "1"}
MAX_SECRET = 64


def installed():
    return os.path.isfile(MULLVAD) and os.access(MULLVAD, os.X_OK)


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


def parse_json_object(text):
    """Find a JSON object even when the client prepends warning text."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text or ""):
        try:
            value, _ = decoder.raw_decode(text[match.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("Could not read the Mullvad connection status.")


def nested(value, *keys):
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def parse_status(text):
    data = parse_json_object(text)
    connection = data.get("connection_state")
    tunnel = data.get("tunnel_state")
    if not isinstance(connection, str):
        if isinstance(tunnel, dict):
            connection = tunnel.get("state")
        elif isinstance(tunnel, str):
            connection = tunnel
    if not isinstance(connection, str) or not connection.strip():
        connection = "Disconnected"
    state = connection.strip()
    lowered = state.lower()
    connected = lowered == "connected"
    if lowered == "connected":
        state = "Connected"
    elif lowered == "connecting":
        state = "Connecting"
    elif lowered == "disconnecting":
        state = "Disconnecting"
    elif lowered == "disconnected":
        state = "Disconnected"
    elif lowered in ("error", "failed"):
        state = "Error"
    device = data.get("device_state")
    if isinstance(device, dict):
        device = device.get("state")
    if not isinstance(device, str):
        device = data.get("account_state")
    device = device.strip().lower() if isinstance(device, str) else ""
    account = data.get("account_data")
    has_account = bool(nested(account, "account_number")) if isinstance(account, dict) else False
    logged_in = None
    if device in ("loggedin", "logged_in"):
        logged_in = True
    elif device in ("loggedout", "logged_out"):
        logged_in = False
    elif has_account:
        logged_in = True
    if state == "Disconnected" and logged_in is False:
        state = "Logged out"

    location = data.get("location")
    if not isinstance(location, str) or not location.strip():
        location = nested(tunnel, "details", "location")
    if isinstance(location, dict):
        location = location.get("city") or location.get("country") or location.get("hostname")
    if not isinstance(location, str):
        location = ""

    endpoint = data.get("endpoint")
    if not isinstance(endpoint, (str, dict)):
        endpoint = nested(tunnel, "details", "endpoint")
    if isinstance(endpoint, dict):
        host = endpoint.get("host") or endpoint.get("ip") or endpoint.get("address") or ""
        port = endpoint.get("port")
        endpoint = f"{host}:{port}" if host and port else str(host or "")
    if not isinstance(endpoint, str):
        endpoint = ""
    error = data.get("error") or data.get("error_state")
    if isinstance(error, dict):
        error = error.get("message") or error.get("reason") or ""
    if not isinstance(error, str):
        error = ""
    return {"state": state, "connected": connected, "logged_in": logged_in,
            "location": " ".join(location.split())[:120],
            "endpoint": " ".join(endpoint.split())[:160],
            "error": " ".join(error.split())[:200]}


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
        text = read(MULLVAD, "--version", timeout=10) or ""
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return ""
    match = VERSION.search(text)
    return match.group(0) if match else ""


def repository_version(read):
    for name in ("mullvad-vpn", "mullvad"):
        try:
            text = read(PKG, "rquery", "-U", "%v", name, timeout=10) or ""
        except (ValueError, OSError, subprocess.TimeoutExpired):
            continue
        match = VERSION.search(text)
        if match:
            return match.group(0)
    return ""


def parse_switch(value):
    text = (value or "").strip().lower()
    if text in TRUE_VALUES:
        return True
    if text in ("off", "false", "no", "disabled", "0"):
        return False
    return None


def setting_state(read, command):
    try:
        text = read(MULLVAD, command, "get", timeout=10) or ""
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None
    return parse_switch(text)


def inventory(read):
    present = installed()
    daemon = daemon_installed()
    running = service_running(read) if service_available() or daemon else False
    result = {
        "installed": present,
        "daemon": daemon,
        "service": service_available(),
        "running": running,
        "logged_in": None,
        "state": "Not installed" if not present else ("Daemon offline" if not running else "Unknown"),
        "connected": False,
        "location": "",
        "endpoint": "",
        "error": "",
        "lockdown": None,
        "auto_connect": None,
        "version": "",
        "repository": "",
        "update_available": False,
    }
    if present:
        result["version"] = command_version(read)
        if running:
            try:
                result.update(parse_status(read(MULLVAD, "status", "--json", timeout=10) or ""))
            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                result["state"] = "Daemon offline"
                result["error"] = str(error)
            result["lockdown"] = setting_state(read, "lockdown-mode")
            result["auto_connect"] = setting_state(read, "auto-connect")
        else:
            try:
                result["logged_in"] = None
            except ValueError:
                pass
    try:
        result["repository"] = repository_version(read)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        result["repository"] = ""
    result["update_available"] = newer(result["repository"], result["version"])
    return result


def status_result(net):
    status = parse_status(net.run(MULLVAD, "status", "--json", timeout=10) or "")
    return status


def blocking(read):
    """Return True when Mullvad's tunnel or firewall would conflict with Tor."""
    if not installed():
        return False
    connected = False
    try:
        status = parse_status(read(MULLVAD, "status", "--json", timeout=10) or "")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        pass
    else:
        connected = bool(status["connected"] or status["state"].lower() in ACTIVE_STATES)
    return (connected or setting_state(read, "lockdown-mode") is True
            or setting_state(read, "auto-connect") is True)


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


def require_client():
    if not installed():
        raise ValueError("Install the Mullvad VPN package to manage it here.")


def require_daemon(read):
    if not daemon_installed() and not service_available():
        raise ValueError("The Mullvad VPN daemon is not installed.")
    if not service_running(read):
        raise ValueError("Start the Mullvad VPN daemon first.")


def run_client(net, *args, input_data=None, timeout=30):
    require_client()
    options = {"timeout": timeout}
    if input_data is not None:
        options["input_data"] = input_data
    try:
        return net.run(MULLVAD, *args, **options)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("The Mullvad client could not complete the request. Check the daemon and try again.") from error


def valid_account(value):
    return isinstance(value, str) and ACCOUNT.fullmatch(value) is not None


def read_secret(stream):
    if stream is None:
        raise ValueError("Enter a 16-digit Mullvad account number.")
    data = stream.read(MAX_SECRET + 1)
    if isinstance(data, str):
        data = data.encode("ascii", "strict")
    if len(data) > MAX_SECRET:
        raise ValueError("Enter a 16-digit Mullvad account number.")
    try:
        text = data.decode("ascii").strip()
    except UnicodeDecodeError as error:
        raise ValueError("Enter a 16-digit Mullvad account number.") from error
    if any(character in text for character in ("\r", "\n", "\0")):
        raise ValueError("Enter a 16-digit Mullvad account number.")
    return text


def change_switch(net, name, value):
    if value not in ("on", "off"):
        raise ValueError("Choose on or off.")
    require_daemon(net)
    command = "lockdown-mode" if name == "lockdown" else name
    run_client(net, command, "set", value)


def manage_daemon(net, value):
    if value not in ("on", "off"):
        raise ValueError("Choose on or off.")
    if not daemon_installed():
        raise ValueError("The Mullvad VPN daemon is not installed.")
    if not service_available():
        raise ValueError("The Mullvad daemon service script is missing.")
    running = service_running(net)
    if value == "on":
        if running:
            return
        action = "onestart"
    else:
        if not running:
            return
        action = "onestop"
    try:
        net.run(SERVICE_CMD, SERVICE, action, timeout=30)
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not change the Mullvad VPN daemon state.") from error


def login(net, secret):
    require_daemon(net)
    if not valid_account(secret):
        raise ValueError("Enter a 16-digit Mullvad account number.")
    # The account number is sent on standard input, never as an argument.
    run_client(net, "account", "login", input_data=secret + "\n")


def main(args, values=None, net=None, secret=None, stream=None, acquire=True):
    args = list(args)
    if not args:
        raise ValueError("Choose a Mullvad action.")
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
            return main(args, values=values, net=net, secret=secret,
                        stream=stream, acquire=False)
    if action == "login" and len(args) == 1:
        if secret is None and values:
            secret = values[0]
        if secret is None:
            secret = read_secret(stream if stream is not None else sys.stdin.buffer)
        login(net, secret)
    elif action == "logout" and len(args) == 1:
        require_daemon(net)
        run_client(net, "account", "logout")
    elif action in ("connect", "disconnect", "reconnect") and len(args) == 1:
        if action != "disconnect":
            require_no_tor("Disable transparent Tor routing before connecting Mullvad VPN.")
        require_daemon(net)
        run_client(net, action)
    elif action in ("lockdown", "auto-connect") and len(args) == 2:
        if args[1] == "on":
            require_no_tor("Disable transparent Tor routing before changing Mullvad VPN firewall settings.")
        change_switch(net, action, args[1])
    elif action == "daemon" and len(args) == 2:
        manage_daemon(net, args[1])
    else:
        raise ValueError("Invalid Mullvad VPN request.")


if __name__ == "__main__":
    try:
        # Refuse secrets in argv; login reads its account number from stdin.
        if len(sys.argv) > 1 and sys.argv[1] == "login":
            raise ValueError("Supply the account number on standard input.")
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
