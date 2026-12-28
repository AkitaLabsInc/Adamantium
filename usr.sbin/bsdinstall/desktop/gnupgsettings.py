#!/usr/local/bin/python3
# SPDX-License-Identifier: BSD-2-Clause
"""Unprivileged GnuPG key management used by Workstation Settings."""

import os
from pathlib import Path
import re
import shutil
import stat
import subprocess


GPG = "/usr/local/bin/gpg"
MAX_IMPORT = 256 * 1024
MAX_PASSPHRASE = 256
FINGERPRINT = re.compile(r"[0-9A-Fa-f]{40}|[0-9A-Fa-f]{64}")
EMAIL = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+")
EXPIRE = re.compile(r"(?:0|[1-9][0-9]{0,3}[dwmy]|[0-9]{4}-[0-9]{2}-[0-9]{2})")
VERSION = re.compile(r"gpg\s*\(GnuPG\)\s*([0-9]+(?:\.[0-9]+)+)")
ALGORITHMS = {
    "1": "RSA", "2": "RSA", "3": "RSA", "16": "ElGamal", "17": "DSA",
    "18": "ECDH", "19": "ECDSA", "22": "EdDSA", "27": "Ed25519", "28": "Cv25519",
}


def homedir():
    value = os.environ.get("GNUPGHOME") or str(Path.home() / ".gnupg")
    return Path(value)


def version_tuple(text):
    match = VERSION.search(text or "")
    if not match:
        return ()
    try:
        return tuple(int(part) for part in match.group(1).split("."))
    except ValueError:
        return ()


def installed():
    return os.path.isfile(GPG) and os.access(GPG, os.X_OK)


def run(*args, input_data=None, timeout=30, include_stderr=False):
    command = [str(arg) for arg in args]
    if isinstance(input_data, str):
        input_data = input_data.encode("utf-8")
    try:
        result = subprocess.run(command, input=input_data, text=False,
                                stdin=subprocess.DEVNULL if input_data is None else None,
                                capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Could not run GnuPG.") from error
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        message = " ".join(message.split())[:240]
        raise ValueError(message or "GnuPG request failed.")
    if include_stderr:
        output = result.stdout + result.stderr
    else:
        output = result.stdout
    return output.decode("utf-8", "replace")


def _text_result(result):
    if isinstance(result, subprocess.CompletedProcess):
        if result.returncode != 0:
            return None
        result = result.stdout
    if isinstance(result, bytes):
        result = result.decode("utf-8", "replace")
    return result if isinstance(result, str) else None


def read_text(reader, *args):
    try:
        return _text_result(reader(*args))
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None


def gpg_args(home, *args):
    return [GPG, "--homedir", str(home), *args]


def _permissions_ok(path):
    try:
        info = path.lstat()
    except OSError:
        return False
    return (stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
            and not (stat.S_IMODE(info.st_mode) & 0o077))


def prepare_homedir():
    home = homedir()
    if home.is_symlink():
        raise ValueError("Refusing a redirected GnuPG home directory.")
    if home.exists():
        if not home.is_dir():
            raise ValueError("The GnuPG home path is not a directory.")
    else:
        home.mkdir(mode=0o700, parents=True)
    info = home.stat()
    if info.st_uid != os.geteuid():
        raise ValueError("The GnuPG home directory is not owned by this user.")
    if not (stat.S_IMODE(info.st_mode) & 0o077) == 0:
        home.chmod(0o700)
    return home


class _PrivateUmask:
    def __enter__(self):
        self.old = os.umask(0o077)
        return self

    def __exit__(self, *exc):
        os.umask(self.old)


def algorithm_name(value):
    return ALGORITHMS.get(str(value), f"Algorithm {value}" if value else "Unknown")


def date_value(value):
    if not value or value in ("0", "-"):
        return ""
    try:
        stamp = int(value)
    except ValueError:
        return ""
    from datetime import datetime, timezone
    try:
        return datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def unescape(value):
    def replace(match):
        try:
            return chr(int(match.group(1), 16))
        except ValueError:
            return match.group(0)
    return re.sub(r"\\x([0-9a-fA-F]{2})", replace, value)


def parse_keyring(text, secret=False):
    keys = []
    current = None
    active = None
    for line in (text or "").splitlines():
        fields = line.split(":")
        kind = fields[0]
        if kind in ("pub", "sec"):
            keyid = fields[4] if len(fields) > 4 else ""
            key = {
                "id": keyid,
                "fingerprint": "",
                "uid": "",
                "algorithm": algorithm_name(fields[3] if len(fields) > 3 else ""),
                "bits": int(fields[2]) if len(fields) > 2 and fields[2].isdigit() else 0,
                "created": date_value(fields[5] if len(fields) > 5 else ""),
                "expires": date_value(fields[6] if len(fields) > 6 else ""),
                "validity": fields[1] if len(fields) > 1 else "",
                "capabilities": fields[11] if len(fields) > 11 else "",
                "secret": bool(secret or kind == "sec"),
                "subkeys": [],
            }
            keys.append(key)
            current = active = key
        elif kind in ("sub", "ssb") and current is not None:
            subkey = {
                "id": fields[4] if len(fields) > 4 else "",
                "fingerprint": "",
                "algorithm": algorithm_name(fields[3] if len(fields) > 3 else ""),
                "bits": int(fields[2]) if len(fields) > 2 and fields[2].isdigit() else 0,
                "created": date_value(fields[5] if len(fields) > 5 else ""),
                "expires": date_value(fields[6] if len(fields) > 6 else ""),
                "capabilities": fields[11] if len(fields) > 11 else "",
                "secret": bool(secret or kind == "ssb"),
            }
            current["subkeys"].append(subkey)
            active = subkey
        elif kind == "fpr" and active is not None:
            fingerprint = fields[9] if len(fields) > 9 else ""
            if fingerprint and not active["fingerprint"]:
                active["fingerprint"] = fingerprint.upper()
        elif kind == "uid" and current is not None:
            uid = unescape(fields[9]) if len(fields) > 9 else ""
            if uid and not current["uid"]:
                current["uid"] = uid
    for key in keys:
        if not key["fingerprint"] and key["id"]:
            key["fingerprint"] = key["id"].upper()
    return keys


def merge_keys(public_keys, secret_keys):
    merged = []
    index = {}
    for key in public_keys:
        copy = dict(key)
        copy["subkeys"] = [dict(subkey) for subkey in key["subkeys"]]
        merged.append(copy)
        index[copy["fingerprint"]] = copy
    for key in secret_keys:
        existing = index.get(key["fingerprint"])
        if existing is None:
            copy = dict(key)
            copy["secret"] = True
            copy["subkeys"] = [dict(subkey, secret=True) for subkey in key["subkeys"]]
            merged.append(copy)
            index[copy["fingerprint"]] = copy
            continue
        existing["secret"] = True
        if not existing["uid"] and key["uid"]:
            existing["uid"] = key["uid"]
        secret_subkeys = {subkey["fingerprint"] or subkey["id"] for subkey in key["subkeys"]}
        for subkey in existing["subkeys"]:
            if (subkey["fingerprint"] or subkey["id"]) in secret_subkeys:
                subkey["secret"] = True
        for subkey in key["subkeys"]:
            if not any((old["fingerprint"] or old["id"]) == (subkey["fingerprint"] or subkey["id"])
                       for old in existing["subkeys"]):
                existing["subkeys"].append(dict(subkey, secret=True))
    merged.sort(key=lambda item: (not bool(item["secret"]), item["uid"].casefold(),
                                  item["fingerprint"]))
    return merged


def inventory(read=None):
    home = homedir()
    result = {
        "installed": False,
        "version": "",
        "modern": False,
        "homedir_exists": home.is_dir() and not home.is_symlink(),
        "permissions_ok": _permissions_ok(home),
        "keys": [],
        "secret_keys": 0,
        "error": "",
    }
    if read is None:
        if not installed():
            result["error"] = "GnuPG is not installed."
            return result
        read = run
    version_text = read_text(read, GPG, "--version")
    if version_text is None:
        result["error"] = "Could not read the GnuPG version."
        return result
    match = VERSION.search(version_text)
    if not match:
        result["error"] = "GnuPG is not available."
        return result
    result["installed"] = True
    result["version"] = match.group(1)
    result["modern"] = version_tuple(version_text) >= (2, 1)
    if not result["homedir_exists"]:
        return result
    public_text = read_text(read, *gpg_args(home, "--batch", "--no-tty", "--with-colons", "--list-keys"))
    secret_text = read_text(read, *gpg_args(home, "--batch", "--no-tty", "--with-colons",
                                            "--list-secret-keys"))
    if public_text is None or secret_text is None:
        result["error"] = "Could not read the GnuPG keyring."
        return result
    keys = merge_keys(parse_keyring(public_text, False), parse_keyring(secret_text, True))
    result["keys"] = keys[:256]
    result["secret_keys"] = sum(1 for key in keys if key["secret"])
    return result


def validate_name(value):
    if (not isinstance(value, str) or not value or len(value) > 128 or
            value != value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("Enter a valid key name.")
    return value


def validate_email(value):
    if not isinstance(value, str) or len(value) > 254 or not EMAIL.fullmatch(value):
        raise ValueError("Enter a valid email address for the key.")
    return value


def validate_expire(value):
    if not isinstance(value, str) or not EXPIRE.fullmatch(value):
        raise ValueError("Enter an expiration such as 1y, 6m or 0 for no expiration.")
    return value


def validate_passphrase(value):
    if value is None or value == "":
        return None
    if (not isinstance(value, str) or len(value) > MAX_PASSPHRASE or
            any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("The passphrase contains unsupported characters.")
    return value


def validate_fingerprint(value):
    if not isinstance(value, str) or not FINGERPRINT.fullmatch(value):
        raise ValueError("Select a valid key fingerprint.")
    return value.upper()


def batch_parameters(name, email, expire, passphrase):
    lines = [
        "Key-Type: eddsa",
        "Key-Curve: Ed25519",
        "Key-Usage: sign,cert",
        "Subkey-Type: ecdh",
        "Subkey-Curve: Cv25519",
        "Subkey-Usage: encrypt",
        f"Name-Real: {validate_name(name)}",
        f"Name-Email: {validate_email(email)}",
        f"Expire-Date: {validate_expire(expire)}",
    ]
    secret = validate_passphrase(passphrase)
    if secret is None:
        lines.append("%no-protection")
    else:
        lines.append(f"Passphrase: {secret}")
    lines.append("%commit")
    return "\n".join(lines) + "\n"


def generate_key(name, email, expire="0", passphrase=None):
    home = prepare_homedir()
    batch = batch_parameters(name, email, expire, passphrase)
    with _PrivateUmask():
        run(*gpg_args(home, "--batch", "--no-tty", "--pinentry-mode", "loopback",
                      "--generate-key"), input_data=batch)
    listed = run(*gpg_args(home, "--batch", "--no-tty", "--with-colons", "--list-secret-keys"))
    keys = merge_keys(parse_keyring(listed, True), [])
    for key in keys:
        if email.casefold() in key["uid"].casefold() and key["fingerprint"]:
            return key["fingerprint"]
    return keys[0]["fingerprint"] if keys else ""


def import_key(data):
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError("The public key must be ASCII-armored text.") from error
    elif isinstance(data, str):
        text = data
    else:
        raise ValueError("The public key must be ASCII-armored text.")
    encoded = text.encode("utf-8")
    if not encoded or len(encoded) > MAX_IMPORT:
        raise ValueError("The public key file is too large or empty.")
    if "PRIVATE KEY" in text or "-----BEGIN PGP PUBLIC KEY BLOCK-----" not in text:
        raise ValueError("Import an ASCII-armored public key, not private key material.")
    home = prepare_homedir()
    with _PrivateUmask():
        output = run(*gpg_args(home, "--batch", "--no-tty", "--import"),
                     input_data=text, include_stderr=True)
    return one_line(output)


def export_key(fingerprint):
    fingerprint = validate_fingerprint(fingerprint)
    home = prepare_homedir()
    output = run(*gpg_args(home, "--batch", "--no-tty", "--armor", "--export", fingerprint))
    if "-----BEGIN PGP PUBLIC KEY BLOCK-----" not in output:
        raise ValueError("No public key was found for that fingerprint.")
    return output


def delete_key(fingerprint, secret=False, confirm=False):
    fingerprint = validate_fingerprint(fingerprint)
    if confirm is not True:
        raise ValueError("Confirm key deletion before removing it.")
    home = prepare_homedir()
    command = "--delete-secret-and-public-key" if secret else "--delete-key"
    with _PrivateUmask():
        output = run(*gpg_args(home, "--batch", "--yes", "--no-tty", command, fingerprint),
                     include_stderr=True)
    return one_line(output)


def one_line(text):
    lines = [" ".join(line.split()) for line in (text or "").splitlines() if line.strip()]
    return lines[0][:300] if lines else ""


def main(args):
    args = list(args)
    if args in ([], ["status"]):
        print(__import__("json").dumps(inventory(), sort_keys=True))
        return 0
    if args and args[0] == "import":
        if len(args) != 1:
            raise ValueError("Read a public key from stdin.")
        print(import_key(__import__("sys").stdin.read(MAX_IMPORT + 1)))
        return 0
    if len(args) == 2 and args[0] == "export":
        print(export_key(args[1]), end="")
        return 0
    raise ValueError("Supported actions: status, import, export.")


if __name__ == "__main__":
    import sys
    try:
        sys.exit(main(sys.argv[1:]))
    except ValueError as error:
        sys.exit(str(error))
