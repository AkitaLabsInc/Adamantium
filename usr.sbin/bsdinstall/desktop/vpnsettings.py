# SPDX-License-Identifier: BSD-2-Clause
"""Managed client profiles. Never execute commands embedded in an import."""

import base64
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


PROFILES = Path("/usr/local/etc/adamantium/vpn")
RUNTIME = Path("/var/run/adamantium-vpn")
WG = "/usr/local/bin/wg-quick"
OVPN = "/usr/local/sbin/openvpn"
INTERFACE = "adamwg0"
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,39}")
LIMIT = 256 * 1024
RETAIN = "<unchanged>"
TYPES = {"wireguard": ".conf", "openvpn": ".ovpn"}
INLINE_LABELS = {"ca": ("CERTIFICATE",), "cert": ("CERTIFICATE",),
                 "key": ("PRIVATE KEY", "RSA PRIVATE KEY", "EC PRIVATE KEY"),
                 "tls-auth": ("OpenVPN Static key V1",),
                 "tls-crypt": ("OpenVPN Static key V1",)}


def directory(path):
    if path.is_symlink():
        raise ValueError("Refusing a redirected network directory.")
    try:
        path.mkdir(mode=0o755, parents=True)
    except FileExistsError:
        if not path.is_dir():
            raise
    else:
        # Even a root CLI with umask 077 should publish the profile names
        # and connection status. Never widen an existing directory.
        if path in (PROFILES, RUNTIME):
            path.chmod(0o755)


def atomic(path, data, mode=0o600):
    if path.is_symlink():
        raise ValueError("Refusing a redirected network configuration.")
    directory(path.parent)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def port(value):
    return value.isdecimal() and 0 < int(value) <= 65535


def hostname(value):
    try:
        return "%" not in value and bool(ipaddress.ip_address(value))
    except ValueError:
        return len(value) <= 253 and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                                         for label in value.split("."))


def wireguard(text, previous="", *, redacted=False):
    """Accept client networking fields only, with one or more peers."""
    section, rows, seen = "", [], {}
    secrets = dict(re.findall(r"(?m)^(PrivateKey|PresharedKey) = (\S+)$", previous))
    peers = 0
    for line in text.splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        if line == "[Interface]" and not section:
            section = "Interface"
            rows.append(line)
            continue
        if line == "[Peer]" and section:
            required = {"Address", "PrivateKey"} if section == "Interface" else {"PublicKey", "AllowedIPs", "Endpoint"}
            if not required <= seen.keys():
                raise ValueError(f"Missing {', '.join(sorted(required - seen.keys()))}.")
            peers += 1
            section, seen = "Peer", {}
            rows.extend(["", line])
            continue
        key, _, value = (part.strip() for part in line.partition("="))
        allowed = ({"Address", "MTU", "DNS", "PrivateKey", "ListenPort"} if section == "Interface" else
                   {"PublicKey", "AllowedIPs", "Endpoint", "PersistentKeepalive", "PresharedKey"})
        if not section or not value or key not in allowed or key in seen:
            raise ValueError("Unsupported or repeated WireGuard setting. Hooks and scripts are disabled.")
        try:
            if key.endswith("Key"):
                if value == RETAIN and key in secrets and previous.count("[Peer]") == 1:
                    value = secrets[key]
                if redacted and value == RETAIN and secrets.get(key) == RETAIN:
                    valid = True
                else:
                    raw = base64.b64decode(value, validate=True)
                    valid = len(raw) == 32 and any(raw) and base64.b64encode(raw).decode() == value
            elif key in ("Address", "AllowedIPs", "DNS"):
                parser = {"Address": ipaddress.ip_interface, "AllowedIPs": ipaddress.ip_network,
                          "DNS": ipaddress.ip_address}[key]
                values = [item.strip() for item in value.split(",")]
                valid = len(values) <= 64 and "%" not in value and (key == "DNS" or all("/" in v for v in values))
                if valid:
                    value = ", ".join(str(parser(item)) for item in values)
            elif key == "Endpoint":
                host, _, number = value.rpartition(":")
                if host.startswith("[") and host.endswith("]"):
                    valid = "%" not in host and bool(ipaddress.IPv6Address(host[1:-1]))
                else:
                    valid = ":" not in host and hostname(host)
                valid = valid and port(number)
            elif key == "MTU":
                valid = value.isdecimal() and 1280 <= int(value) <= 9000
            else:
                valid = port(value) or (key == "PersistentKeepalive" and value == "0")
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(f"Check the WireGuard {key} value.")
        seen[key] = value
        rows.append(f"{key} = {value}")
    if not peers or not {"PublicKey", "AllowedIPs", "Endpoint"} <= seen.keys():
        raise ValueError("A peer requires PublicKey, Endpoint and AllowedIPs.")
    return "\n".join(rows) + "\n"


def openvpn(text):
    """Only self-contained, certificate-authenticated TLS client profiles."""
    flags = {"client", "nobind", "persist-key", "persist-tun", "remote-random",
             "auth-nocache", "tls-client", "pull", "route-nopull"}
    specs = {
        "dev": r"tun", "proto": r"(?:tcp(?:4|6)?(?:-client)?|udp[46]?)",
        "remote-cert-tls": "server", "resolv-retry": r"infinite|[0-9]+", "verb": r"[0-4]",
        "key-direction": "[01]", "auth": r"SHA(?:256|384|512)", "tls-version-min": r"1\.[23]",
        "data-ciphers": r"(?:AES-(?:128|192|256)-GCM|CHACHA20-POLY1305)(?::(?:AES-(?:128|192|256)-GCM|CHACHA20-POLY1305))*",
        "cipher": r"AES-(?:128|192|256)-GCM", "explicit-exit-notify": r"[0-9]?",
        "verify-x509-name": r"[a-zA-Z0-9_.-]+ name", "redirect-gateway": "def1",
        "tun-mtu": "[0-9]{3,4}", "mssfix": "[0-9]{3,4}",
    }
    rows, seen, block = [], set(), ""
    begin = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if block:
            if line == "</" + block + ">":
                # The client runs without a terminal. Require complete,
                # self-contained sections and reject passphrase prompts.
                if len(rows) < begin + 3 or not any(
                        rows[begin] == f"-----BEGIN {label}-----" and rows[-1] == f"-----END {label}-----"
                        for label in INLINE_LABELS[block]):
                    raise ValueError(f"Use a complete inline OpenVPN {block} section without a passphrase.")
                block = ""
            elif not re.fullmatch(r"[A-Za-z0-9 /+=-]+", line):
                raise ValueError("Check the inline OpenVPN certificate or key.")
            rows.append(line)
            continue
        fields = line.split()
        key, value = fields[0], " ".join(fields[1:])
        if key in seen and key != "remote":
            raise ValueError("Remove duplicate OpenVPN settings.")
        if key in {"<ca>", "<cert>", "<key>", "<tls-crypt>", "<tls-auth>"} and not value:
            block = key[1:-1]
            begin = len(rows) + 1
        elif key == "remote":
            if (len(fields) not in (3, 4) or not hostname(fields[1]) or not port(fields[2]) or
                    len(fields) == 4 and not re.fullmatch(specs["proto"], fields[3])):
                raise ValueError("Check the OpenVPN server and port.")
        elif not ((key in flags and not value) or (key in specs and re.fullmatch(specs[key], value))):
            raise ValueError("Use an inline certificate OpenVPN client profile without external files, scripts or password prompts.")
        seen.add(key)
        rows.append(" ".join(fields))
    if block or not {"client", "dev", "remote", "remote-cert-tls", "<ca>", "<cert>", "<key>"} <= seen:
        raise ValueError("Include client, dev tun, remote, remote-cert-tls server and inline ca, cert and key.")
    return "\n".join(rows) + "\n"


def profiles():
    if PROFILES.is_symlink():
        return {}
    return {path.stem: kind for kind, suffix in TYPES.items()
            for path in sorted(PROFILES.glob("*" + suffix))
            if NAME.fullmatch(path.stem) and not path.is_symlink() and path.is_file()}


def active():
    try:
        name, kind = (RUNTIME / "active").read_text().split()
        if NAME.fullmatch(name) and kind in TYPES:
            return name, kind
    except (OSError, ValueError):
        pass
    return "", ""


def inventory(read):
    name, kind = active()
    state = "Disconnected"
    if name:
        if kind == "wireguard":
            state = "Interface up" if INTERFACE in (read("/sbin/ifconfig", "-l") or "").split() else "Stopped"
        else:
            state = "Client running" if read("/bin/pgrep", "-F", str(RUNTIME / "openvpn.pid"),
                                             "-x", "openvpn") else "Stopped"
    return {"profiles": profiles(), "active": name, "state": state,
            "available": [kind for kind, binary in (("wireguard", WG), ("openvpn", OVPN))
                          if os.access(binary, os.X_OK)]}


def client(*args):
    # No user-supplied configuration paths, working directories or environment.
    try:
        result = subprocess.run(args, cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=35, check=False,
                                env={"PATH": "/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin",
                                     "HOME": "/root", "LC_ALL": "C"})
        return result.returncode == 0
    except subprocess.TimeoutExpired as exc:
        raise ValueError("The VPN client timed out. Check its status before retrying.") from exc


def manage(action, name, kind="", data=b""):
    if not NAME.fullmatch(name):
        raise ValueError("Use a short profile name with letters, digits, dashes or underscores.")
    saved = profiles().get(name)
    current, running = active()
    if action in ("save", "replace"):
        if kind not in TYPES or not data or len(data) > LIMIT or not data.isascii() or b"\x00" in data:
            raise ValueError("Choose a VPN client profile of at most 256 KiB.")
        if current == name or (saved and (action != "replace" or saved != kind)) or (not saved and action == "replace"):
            raise ValueError("Disconnect first. Replace only an existing profile of the same type.")
        path = PROFILES / (name + TYPES[kind])
        source = data.decode()
        content = (wireguard(source, path.read_text() if saved else "") if kind == "wireguard" else openvpn(source))
        atomic(path, content)
        return f"Saved {name}."
    if not saved:
        raise ValueError("Select an existing VPN profile.")
    path = PROFILES / (name + TYPES[saved])
    if action == "edit" and saved == "wireguard":
        content = path.read_text()
        if content.count("[Peer]") != 1:
            raise ValueError("Use Replace to import an updated multi-peer configuration.")
        return re.sub(r"(?m)^((?:PrivateKey|PresharedKey) = ).+$", r"\1" + RETAIN, content)
    if action == "remove" and name != current:
        path.unlink()
        return f"Removed {name}."
    marker = RUNTIME / "active"
    config, pid = RUNTIME / (INTERFACE + ".conf"), RUNTIME / "openvpn.pid"
    if action == "connect" and not current:
        directory(RUNTIME)
        if saved == "wireguard":
            if client("/sbin/ifconfig", INTERFACE):
                raise ValueError("The managed WireGuard interface name is already in use.")
            content = wireguard(path.read_text())
            if "\nDNS = " in content and Path("/etc/rc.conf.d/blocky").exists():
                raise ValueError("Remove the VPN DNS override or turn off encrypted DNS before connecting.")
            atomic(config, content)
            try:
                ok = client(WG, "up", str(config))
            except Exception:
                if not client("/sbin/ifconfig", INTERFACE):
                    config.unlink(missing_ok=True)
                else:
                    atomic(marker, f"{name} {saved}\n", 0o644)
                raise
            if not ok:
                config.unlink(missing_ok=True)
        else:
            openvpn(path.read_text())
            ok = client(OVPN, "--config", str(path), "--daemon", "adamantium-vpn", "--writepid", str(pid),
                        "--script-security", "1", "--auth-nocache")
        if not ok:
            raise ValueError("Could not start the VPN client. Check the profile and network.")
        atomic(marker, f"{name} {saved}\n", 0o644)
        return f"Started {name}. Check peer connectivity before relying on this tunnel."
    if action == "disconnect" and name == current and saved == running:
        if saved == "wireguard":
            if client("/sbin/ifconfig", INTERFACE) and not client(WG, "down", str(config)):
                raise ValueError("Could not stop the WireGuard interface.")
            config.unlink(missing_ok=True)
        else:
            identify = ("-F", str(pid), "-x", "openvpn")
            if client("/bin/pgrep", *identify):
                if not client("/bin/pkill", "-TERM", *identify):
                    raise ValueError("Could not stop OpenVPN.")
                for _ in range(30):
                    if not client("/bin/pgrep", *identify):
                        break
                    time.sleep(0.1)
                else:
                    raise ValueError("OpenVPN is still stopping.")
            pid.unlink(missing_ok=True)
        marker.unlink()
        return f"Disconnected {name}."
    raise ValueError("Disconnect the active VPN before changing it or connecting another profile.")
