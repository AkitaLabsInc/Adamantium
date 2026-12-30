# SPDX-License-Identifier: BSD-2-Clause
"""Per-user LinuxBox application storage and Flatpak identities."""

import fcntl
import os
from pathlib import Path
import re
import stat

ICON_CATALOG = Path("/usr/local/share/adamantium/app-icons")


def normal_user():
    if os.geteuid() == 0:
        raise ValueError("Add or launch Linux apps as your desktop user")


def private_dir(path):
    if not path.is_absolute():
        raise ValueError("Use an absolute XDG directory")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077):
        raise ValueError(f"{path} must be a private directory owned by you")
    return path


def image_path(data, digest):
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid AppImage identity")
    return private_dir(data / "linuxbox/images") / (digest + ".AppImage")


def themed_icon(identity, *, appimage=False):
    """Match a command, Flatpak ID or local AppImage stem to bundled artwork."""
    if appimage:
        # Common filenames include a version and architecture after the name.
        identity = re.split(r"[-_][vV]?\d", identity, maxsplit=1)[0].casefold()
    try:
        for row in ICON_CATALOG.read_text(encoding="utf-8").splitlines():
            names, title, _ = row.split("|")
            aliases = names.split()
            if appimage:
                matches = identity in (text.casefold() for text in [title, *aliases])
            else:
                matches = identity in aliases
            if matches and aliases and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", aliases[0]):
                return aliases[0]
    except (OSError, ValueError):
        pass
    return ""


def launcher_icon(title, flatpak):
    """Draw a local monogram without executing an image or importing guest artwork."""
    initial = next((c.upper() for c in title if c.isascii() and c.isalnum()), None)
    letter = initial or ("F" if flatpak else "A")
    light, dark = ("#49baff", "#1642ae") if flatpak else ("#ffad62", "#ac330e")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">
  <defs>
    <linearGradient id="face" x1=".25" y1="0" x2=".65" y2="1">
      <stop stop-color="{light}"/><stop offset="1" stop-color="{dark}"/>
    </linearGradient>
  </defs>
  <rect x="3" y="4" width="58" height="58" rx="15" fill="#080b10" fill-opacity=".45"/>
  <rect x="3" y="3" width="58" height="58" rx="15" fill="url(#face)"/>
  <rect x="3.6" y="3.6" width="56.8" height="56.8" rx="14.5" fill="none" stroke="#fff" stroke-opacity=".35"/>
  <text x="32" y="45" text-anchor="middle" font-family="sans-serif" font-size="36"
        font-weight="bold" fill="white">{letter}</text>
</svg>
"""


def _has_size(directory, size):
    # Only pay for a separate hashing pass if a duplicate is possible.
    with os.scandir(directory) as files:
        for item in files:
            if not item.name.endswith(".AppImage"):
                continue
            try:
                if item.stat(follow_symlinks=False).st_size == size:
                    return True
            except FileNotFoundError:
                continue
    return False


def _check_unchanged(stream, before):
    after = os.fstat(stream.fileno())
    # Publishing a concurrent import removes the staging link. That
    # changes ctime without modifying any of the image's bytes.
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        raise ValueError("The AppImage changed while reading it. Wait for the file to finish saving and try again.")


def _verify_image(path, digest):
    import hashlib

    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Unexpected AppImage library entry at {path}")
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stored:
        before = os.fstat(stored.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"Unexpected AppImage library entry at {path}")
        if hashlib.file_digest(stored, "sha256").hexdigest() != digest:
            raise ValueError(f"Damaged AppImage library entry at {path}. Restore it from a trusted copy.")
        _check_unchanged(stored, before)


def import_image(data, source):
    """Import trusted bytes without running code or rewriting an existing image."""
    import hashlib
    import struct
    import tempfile

    normal_user()
    directory = private_dir(data / "linuxbox/images")
    digest = hashlib.sha256()
    with open(os.open(source, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Choose a regular AppImage file")
        header = stream.read(64)
        if (len(header) != 64 or header[:7] != b"\x7fELF\x02\x01\x01"
                or header[8:11] != b"AI\x02" or struct.unpack_from("<H", header, 18)[0] != 62):
            raise ValueError("Choose a Type 2 AppImage for x86-64")
        if _has_size(directory, before.st_size):
            stream.seek(0)
            identity = hashlib.file_digest(stream, "sha256").hexdigest()
            _check_unchanged(stream, before)
            try:
                _verify_image(image_path(data, identity), identity)
            except FileNotFoundError:
                # Another image has the same size. Copy and hash the
                # exact bytes that will be published, as on first import.
                stream.seek(len(header))
            else:
                return identity
        with tempfile.TemporaryDirectory(dir=directory) as stage:
            temporary = Path(stage) / "image"
            with temporary.open("xb") as tmp:
                block = header
                while block:
                    digest.update(block)
                    tmp.write(block)
                    block = stream.read(1024 * 1024)
                _check_unchanged(stream, before)
                os.fchmod(tmp.fileno(), 0o500)
            path = image_path(data, digest.hexdigest())
            try:
                # Close the writer before publication. A concurrent cold
                # launch must never see an executable still open for write.
                os.link(temporary, path)
            except FileExistsError:
                # Another import may have published the same payload.
                _verify_image(path, digest.hexdigest())
    return digest.hexdigest()


def apprun(directory):
    entry = directory / "AppRun"
    if (directory.is_symlink() or not entry.is_file() or not os.access(entry, os.X_OK)
            or not entry.resolve().is_relative_to(directory.resolve())):
        raise ValueError("AppImage has no executable AppRun inside its application directory")
    return entry


def image_command(entry):
    # FreeBSD would otherwise look up a script interpreter in the host
    # filesystem. Resolve simple shell wrappers in the Linux userland.
    with open(entry, "rb") as executable:
        header = executable.readline(128).strip()
    for shell in ("bash", "sh"):
        if header in (f"#!/bin/{shell}".encode(), f"#!/usr/bin/env {shell}".encode(),
                      f"#!/usr/bin/{shell}".encode()):
            return ["/compat/linux/bin/" + shell, entry]
    return [entry]


def prepare_image(data, digest, *, cached_only=False):
    """Extract once without FUSE. Publish only a complete, usable AppDir."""
    normal_user()
    image = image_path(data, digest)
    if image.is_symlink() or not image.is_file() or not os.access(image, os.X_OK):
        raise ValueError("AppImage is missing or not executable. Add it again from Quick Launch.")
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    directory = private_dir(cache / "linuxbox/appimages")
    dest = directory / digest
    # Serialize just this image, including across independent dock launches.
    entry = dest / "AppRun"
    if not entry.exists():
        if cached_only:
            return None
        with (directory / (digest + ".lock")).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not entry.exists():
                # A cache cleaner can leave an empty directory. rename(2)
                # can replace it atomically. Never remove other contents.
                if dest.is_symlink() or (dest.exists() and
                                         (not dest.is_dir() or any(dest.iterdir()))):
                    raise ValueError(f"Incomplete AppImage cache. Close the app and move {dest} aside.")
                # Extraction executes the stored runtime. Recheck its bytes
                # once per extraction, including after a backup restore.
                import subprocess
                import tempfile

                _verify_image(image, digest)
                with tempfile.TemporaryDirectory(dir=directory) as tmp:
                    result = subprocess.run([str(image), "--appimage-extract"], cwd=tmp,
                                            stdout=subprocess.DEVNULL, timeout=300)
                    if result.returncode:
                        raise ValueError("AppImage extraction failed. Check free space and the Linux ABI.")
                    unpacked = Path(tmp) / "squashfs-root"
                    apprun(unpacked)
                    unpacked.rename(dest)
    entry = apprun(dest)
    env = dict(os.environ, APPIMAGE=str(image), APPDIR=str(dest),
               ARGV0=str(image), OWD=os.getcwd())
    return str(entry), env


def launch_image(data, digest, launcher, store, *, cached_only=False):
    result = prepare_image(data, digest, cached_only=cached_only)
    if result is None:
        return
    entry, env = result
    argv = image_command(entry)
    store.remember(used="app/" + launcher)
    os.execve(argv[0], argv, env)


def flatpak_id(value):
    if (not isinstance(value, str) or len(value) > 255 or not re.fullmatch(
            r"(?:[a-zA-Z_][a-zA-Z0-9_]*\.){2,}[a-zA-Z_-][a-zA-Z0-9_-]*", value)):
        raise ValueError("Choose a Flatpak application ID such as org.gnome.Calculator")
    return value


def flatpak_rows(output):
    """Read the non-terminal tab-separated application and name columns."""
    apps = {}
    for line in output.splitlines():
        identity, _, title = line.partition("\t")
        try:
            flatpak_id(identity)
        except ValueError:
            continue
        apps[identity] = " ".join(title.split())[:100] or identity
    return apps
