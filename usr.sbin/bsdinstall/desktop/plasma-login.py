#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Select a real installed Plasma session for a new SDDM login."""

import configparser
import io
import os
from pathlib import Path
import pwd
import secrets
import stat
import sys


def session_path(root, requested="auto"):
    root = Path(root)
    sessions = {
        "wayland": ("wayland-sessions/plasma.desktop", "wayland-sessions/plasmawayland.desktop"),
        "x11": ("xsessions/plasmax11.desktop", "xsessions/plasma.desktop"),
    }
    if requested not in ("auto", *sessions):
        raise ValueError("Unknown Plasma session type")
    types = sessions if requested == "auto" else {requested: sessions[requested]}
    for kind, names in types.items():
        executable = root / "usr/local/bin" / ("startplasma-wayland" if kind == "wayland" else "startplasma-x11")
        if not os.access(executable, os.X_OK):
            continue
        for name in names:
            path = Path("/usr/local/share") / name
            if (root / path.relative_to("/")).is_file():
                return str(path)
    raise ValueError(f"No installed Plasma {requested} session is available")


def replace_session(directory, uid, gid, session):
    fd = os.open("state.conf", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "r", encoding="utf-8") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, uid) or info.st_mode & 0o022:
            raise ValueError("SDDM state file has unexpected ownership or permissions")
        content = file.read(65537)
    if len(content) > 65536:
        raise ValueError("SDDM state file is too large")
    state = configparser.ConfigParser(interpolation=None)
    state.optionxform = str
    state.read_string(content)
    if not state.has_section("Last"):
        state.add_section("Last")
    if state.get("Last", "Session", fallback="") == session:
        return False
    state.set("Last", "Session", session)
    data = io.StringIO()
    state.write(data, space_around_delimiters=False)
    temporary = f".state-{secrets.token_hex(12)}"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            os.fchown(file.fileno(), uid, gid)
            file.write(data.getvalue())
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, "state.conf", src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass
    return True


def seed(home, uid, gid, session, replace=False):
    # SDDM owns this directory. Automatic session selection preserves its
    # remembered state; an explicit selection updates the session field.
    # Some package versions create the service home only on first login.
    # Create the canonical service directory if it is absent.
    if not os.path.lexists(home):
        os.makedirs(Path(home).parent, mode=0o755, exist_ok=True)
        os.mkdir(home, 0o700)
        os.chown(home, uid, gid, follow_symlinks=False)
    directory = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(directory).st_uid != uid:
            raise ValueError("SDDM state directory has an unexpected owner")
        try:
            fd = os.open("state.conf", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
        except FileExistsError:
            return replace_session(directory, uid, gid, session) if replace else False
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                os.fchown(file.fileno(), uid, gid)
                file.write(f"[Last]\nSession={session}\n")
                file.flush()
                os.fsync(file.fileno())
        except Exception:
            os.unlink("state.conf", dir_fd=directory)
            raise
        os.fsync(directory)
        return True
    finally:
        os.close(directory)


def main():
    if len(sys.argv) != 2 or os.geteuid() != 0:
        return 64
    try:
        session = session_path("/", sys.argv[1])
        user = pwd.getpwnam("sddm")
        seed(user.pw_dir, user.pw_uid, user.pw_gid, session, replace=sys.argv[1] != "auto")
        print(f"Plasma login session: {session}")
    except (OSError, ValueError, KeyError, configparser.Error) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
