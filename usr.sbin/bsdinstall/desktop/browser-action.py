#!/usr/local/bin/python3 -I
# SPDX-License-Identifier: BSD-2-Clause
"""Handle confirmed Adamantium Start actions without accepting command arguments."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browserpages import PROGRAMS

TOR = "/usr/local/bin/tor"
HELPER = "/usr/local/libexec/freebsd-desktop/falkon-jail"
ACTIONS = {
    binary: (title, ("/usr/local/bin/" + binary,) + (("--manager",) if binary == "vmcenter" else ()))
    for binary, title, _, _ in PROGRAMS
}
ACTIONS.update({
    "tor": ("Falkon over Tor", ()),
    "discover": ("Adamantium Discover", ("/usr/local/bin/adamantium-discover",)),
    "akita": ("Akita Labs", ("/usr/local/bin/desktop-settings", "--page", "akita")),
})


def action(args):
    # The application menu invokes this with no URL. Other programs can
    # request an action, but every request requires local confirmation.
    if not args:
        return "tor"
    for name in ACTIONS:
        if args in ([f"adamantium-browser://{name}/"], [f"adamantium-browser://{name}"]):
            return name
    raise ValueError("Unrecognized Adamantium browser shortcut.")


def tor_command(home, state):
    config = str(home / "torrc")
    return [TOR, "--defaults-torrc", config, "-f", config, "--ClientOnly", "1",
            "--DataDirectory", str(state), "--SocksPort", "unix:" + str(home / "socks"),
            "--SafeSocks", "1", "--AvoidDiskWrites", "1", "--Log", "notice stdout",
            "--__OwningControllerProcess", str(os.getpid())]


def run_window(app, progress):
    from PySide6.QtCore import QProcess
    from PySide6.QtWidgets import QMessageBox
    if not all(os.access(p, os.X_OK) for p in (TOR, HELPER, "/usr/local/bin/falkon",
                "/usr/local/bin/dbus-run-session", "/usr/local/bin/socat", "/usr/local/bin/pkexec")):
        raise ValueError("Install the matching Adamantium Workstation browser packages first.")
    if Path("/usr/local/etc/adamantium/tor/torrc").exists():
        raise ValueError("Turn off transparent Tor routing in VPN & DNS before using this window.")
    display = os.environ.get("DISPLAY", "")
    auth = os.environ.get("XAUTHORITY") or str(Path.home() / ".Xauthority")
    if not re.fullmatch(r":[0-9]{1,5}(?:\.[0-9]{1,2})?", display) or not os.access(auth, os.R_OK):
        raise ValueError("Sign in to a local X11 or XWayland session and try again.")

    # Keep normal Tor guard state between sessions. Each browser profile and
    # Unix listener is new. Tor itself holds the data-directory lock.
    state = Path.home() / ".local/state/adamantium/falkon-tor"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.is_symlink() or state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        raise ValueError("The Tor state folder must be private to your account.")
    with tempfile.TemporaryDirectory(prefix="adamantium-falkon-", dir="/tmp") as tmp:
        home = Path(tmp)
        (home / "torrc").write_text("# Dedicated Adamantium browser client\n")
        tor = QProcess()
        tor.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        cmd = tor_command(home, state)
        tor.start(cmd[0], cmd[1:])
        progress.setMinimumDuration(0)
        progress.show()
        try:
            deadline = time.monotonic() + 120
            buffer = b""
            while True:
                app.processEvents()
                if progress.wasCanceled():
                    return
                tor.waitForReadyRead(100)
                buffer = (buffer + bytes(tor.readAllStandardOutput()))[-8192:]
                if tor.state() == QProcess.ProcessState.NotRunning:
                    raise ValueError("Tor could not start. Close any other Falkon over Tor window and retry.")
                if time.monotonic() > deadline:
                    raise ValueError("Tor could not connect in two minutes. Check your connection and retry.")
                steps = re.findall(rb"Bootstrapped (\d+)%", buffer)
                if steps:
                    progress.setValue(int(steps[-1]))
                    if steps[-1] == b"100" and (home / "socks").is_socket():
                        break
            progress.close()
            with subprocess.Popen(["/usr/local/bin/pkexec", HELPER, tmp, display, auth],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL) as client:
                warned = False
                while client.poll() is None:
                    tor.waitForReadyRead(250)
                    tor.readAllStandardOutput()
                    app.processEvents()
                    if tor.state() == QProcess.ProcessState.NotRunning:
                        if not warned:
                            warned = True
                            QMessageBox.warning(None, "Tor stopped", "The isolated window has lost its "
                                                "connection. Close it and reopen Falkon over Tor to reconnect.")
                        time.sleep(0.25)
                if client.returncode not in (0, 126):
                    raise ValueError("The isolated window could not start. Check authorization and VNET support.")
        finally:
            progress.close()
            if tor.state() != QProcess.ProcessState.NotRunning:
                tor.terminate()
                if not tor.waitForFinished(5000):
                    tor.kill()
                    tor.waitForFinished(2000)


def main(args):
    if os.getuid() == 0 or subprocess.check_output(
            ["/sbin/sysctl", "-n", "security.jail.jailed"]).strip() != b"0":
        return 1
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog
    app = QApplication(["Adamantium Start"])
    app.setApplicationName("Adamantium Start")
    app.setDesktopFileName("freebsd-browser")
    app.setWindowIcon(QIcon.fromTheme("adamantium"))
    app.setQuitOnLastWindowClosed(False)
    try:
        name = action(args)
        title, command = ACTIONS[name]
        box = QMessageBox()
        box.setWindowTitle("Adamantium Start")
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        box.setText(f"Open {title}?")
        if name == "tor":
            box.setInformativeText(
                "This starts Tor, then requests authorization for a separate private window. "
                "Other windows keep their usual network route.\n\n"
                "Falkon can reveal your fingerprint or identity. For anonymity, use Tor Browser. "
                "Files saved inside the temporary profile disappear when you close the window.")
        box.setStandardButtons(QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if box.exec() != QMessageBox.StandardButton.Open:
            return 0
        if command:
            os.execv(command[0], command)
        progress = QProgressDialog("Connecting to Tor…", "Cancel", 0, 100)
        progress.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        progress.setWindowTitle(title)
        progress.setMinimumWidth(360)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        run_window(app, progress)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        QMessageBox.warning(None, "Adamantium Start", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
