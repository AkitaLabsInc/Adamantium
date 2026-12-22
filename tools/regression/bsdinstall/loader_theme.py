#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Exercise the branded EFI loader on a child of a disposable Core test disk."""

import argparse
from pathlib import Path
import secrets
import shutil
import subprocess

from desktop_profile import ConsoleSession, machine, snapshot
from workstation_iso import ROOT, check_console


def sign_in(console, password):
    console.expect(rb"login: ", 180)
    console.send("root")
    console.expect(rb"[Pp]assword:")
    console.send(password)
    console.expect(rb"# ")


def frame(args, name):
    reader = ConsoleSession(args.output / "vnc.sock")
    reader.start()
    try:
        snapshot(reader, args.output / (name + ".png"))
    finally:
        reader.stop()
        reader.join(5)


def prompt(console, command):
    console.send(command, loader=True)
    console.loader_prompt(command)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed_disk", type=Path,
                        help="disk.qcow2 from the disposable Core regression")
    parser.add_argument("output", type=Path)
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    original = args.installed_disk.resolve(strict=True)
    args.output = args.output.absolute()
    if any("," in str(p) for p in (original, args.output, args.code, args.vars)):
        parser.error("QEMU paths must not contain commas")
    # Require an actual completed Core installation and verify its image
    # structure before creating a child. Never write the backing disk.
    installer = original.with_name("installer.log")
    check_console(installer)
    if not any(marker in installer.read_bytes() for marker in
               (b"Adamantium Core installed.", b"Adamanium Core installed.")):
        parser.error("expected the Core installer's log and disposable disk")
    subprocess.run(["qemu-img", "check", "-f", "qcow2", original], check=True)
    args.output.mkdir(mode=0o700)
    disk = args.output / "disk.qcow2"
    subprocess.run(["qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", original, disk],
                   check=True)
    stage = args.output / "payload"
    shutil.copytree(ROOT / "logos/loader", stage)
    password = secrets.token_hex(10)
    (stage / "password").write_text(subprocess.check_output(
        ["openssl", "passwd", "-6", "-stdin"], input=password + "\n", text=True))
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-V", "THEME_TEST",
                    "-o", str(args.output / "payload.iso"), str(stage)], check=True)

    log = args.output / "installed.log"
    mount = ("mount -t cd9660 /dev/iso9660/THEME_TEST /mnt")
    with machine(args, disk) as c:
        c.command('test -f /root/core-iso-test && test "$(sysctl -n kern.vm_guest)" = kvm && '
                  "mount -uw / && zfs mount -a && " + mount)
        c.command("sh /mnt/manage.sh check / && sh /mnt/manage.sh install / && "
                  "pw usermod root -H 0 </mnt/password && umount /mnt")
    log.rename(args.output / "stage.log")

    def branded(c):
        c.expect(rb"Welcome to Adamantium", 120)
        c.expect(rb"Autoboot in ", 30)
        c.process.stdin.write(b" ")
        frame(args, "welcome")
        c.process.stdin.write(b"7")
        c.expect(rb"Back to main menu")
        frame(args, "options")
        c.process.stdin.write(b"\x7f")
        c.expect(rb"Welcome to Adamantium")
        c.process.stdin.write(b"3")
        c.expect(rb"OK ")
        prompt(c, "set console=comconsole")
        prompt(c, "set bsdinstall.multicons_disable=YES")
        prompt(c, "set autoboot_delay=3")
        c.send("menu", loader=True)
        c.expect(rb"Welcome to Adamantium")
        c.expect(rb"Autoboot in ")
        # Leave the native timeout command to start the installed system.
        sign_in(c, password)

    with machine(args, disk, boot_handler=branded) as c:
        c.command("test -f /root/core-iso-test && test -x /usr/local/sbin/adamantiumctl && "
                  "sysrc -f /boot/loader.conf.local adamantium_theme=NO")
    log.rename(args.output / "branded.log")

    def stock(c):
        c.expect(rb"Welcome to FreeBSD", 120)
        c.expect(rb"Autoboot in [0-9]+ seconds", 30)
        c.process.stdin.write(b"3")
        c.expect(rb"OK ")
        prompt(c, "set console=comconsole")
        prompt(c, "set bsdinstall.multicons_disable=YES")
        c.send("boot", loader=True)
        sign_in(c, password)

    with machine(args, disk, boot_handler=stock) as c:
        c.command(mount + " && sh /mnt/manage.sh remove / && umount /mnt && "
                  "test ! -e /boot/lua/adamantium.lua && test ! -e /boot/lua/local.lua && "
                  "sysrc -f /boot/loader.conf.local -x adamantium_theme")
    log.rename(args.output / "disabled.log")

    with machine(args, disk, boot_handler=stock) as c:
        c.command("test -f /root/core-iso-test && test ! -e /boot/lua/adamantium.lua && "
                  "test ! -e /boot/lua/local.lua && /usr/local/sbin/adamantiumctl vm list")
    log.rename(args.output / "removed.log")
    print("EFI theme, video and serial, timeout, disabled and removed boots passed", flush=True)


if __name__ == "__main__":
    main()
