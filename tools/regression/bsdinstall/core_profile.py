#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Install Core offline, exercise bhyve, and trial and revert a signed test package."""

import argparse
from pathlib import Path
import secrets
import shutil
import subprocess

from desktop_profile import machine
from workstation_iso import ROOT, check_console


INSTALL = """export nonInteractive=YES
export ZFSBOOT_DISKS=vtbd0
export ZFSBOOT_VDEV_TYPE=stripe
export ZFSBOOT_CONFIRM_LAYOUT=
export ZFSBOOT_POOL_NAME=zroot
export ZFSBOOT_SWAP_SIZE=2g
DISTRIBUTIONS="base.txz kernel.txz lib32.txz"
export BSDINSTALL_DESKTOP_PROFILE=core
#!/bin/sh
set -eu
sysrc hostname=core-profile-test
sysrc dumpdev=NO
test -x /usr/local/sbin/adamantiumctl
test -x /usr/local/bin/adam
test /usr/local/bin/adam -ef /usr/local/bin/adamantium
test "$(cat /usr/local/etc/adamantium/edition)" = core
test /usr/local/sbin/adamaniumctl -ef /usr/local/sbin/adamantiumctl
test -x /usr/local/sbin/desktopctl
test -x /usr/local/sbin/vm
test ! -e /usr/local/bin/vm-bhyve-plasma
sed -i '' '/^ttyu0[[:space:]]/s/onifconsole/on/' /etc/ttys
touch /root/core-iso-test
"""

# Only run these scripts inside the newly installed, networkless QEMU guest.
GUARD = """set -eu
export PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
test -f /root/core-iso-test
test "$(sysctl -n kern.vm_guest)" = kvm
"""

FIXTURE = GUARD + r"""cd /root
mkdir -p pkgroot/usr/local/share/core-fixture repo /usr/local/etc/adamantium/offline /var/db/adamantium
for version in 1 2; do
    echo "$version" >pkgroot/usr/local/share/core-fixture/version
    cat >manifest <<EOF
name: core-fixture
origin: misc/core-fixture
categories: [ "misc" ]
version: "$version"
comment: "Test payload"
desc: "Disposable boot-environment update"
maintainer: root@example.invalid
www: https://example.invalid
prefix: /usr/local
files: {
    "/usr/local/share/core-fixture/version": "-"
}
EOF
    pkg-static create -M manifest -r pkgroot -o repo
done
pkg-static add repo/core-fixture-1.pkg
mv repo/core-fixture-1.pkg .
openssl genrsa -out key.pem 2048 >/dev/null 2>&1
openssl rsa -in key.pem -pubout -out pub.pem
pkg-static repo /root/repo /root/key.pem
mv repo /var/db/adamantium/apps
install -m 0644 pub.pem /usr/local/etc/adamantium/apps.pub
cat > /usr/local/etc/adamantium/offline/Adamantium-apps.conf <<'EOF'
Adamantium-apps: {
  url: "file:///var/db/adamantium/apps",
  signature_type: "pubkey",
  pubkey: "/usr/local/etc/adamantium/apps.pub",
  enabled: yes
}
EOF
echo '{"core-fixture":"misc/core-fixture"}' > /usr/local/etc/adamantium/applications.json
pkg-static info core-fixture
"""

LINUX = GUARD + r"""cp /mnt/linux.raw /var/vm/core.raw
truncate -s 4m /var/vm/scratch.raw
ifconfig tap0 create
ifconfig tap0 inet 192.0.2.1/24 up
sysctl net.link.tap.up_on_open=1
cat >/etc/bhyve/core.profile <<'EOF'
vm=core
config=/etc/bhyve/core.conf
EOF
cat >/etc/bhyve/core.conf <<'EOF'
name=core
cpus=2
memory.size=768M
memory.host_reserve=1024M
memory.wired=true
io.cpuset=3
vcpu.0.cpuset=1
vcpu.1.cpuset=2
acpi_tables=true
rtc.use_localtime=false
x86.vmexit_on_hlt=true
bootrom=/usr/local/share/edk2-bhyve/BHYVE_UEFI.fd
pci.0.0.0.device=hostbridge
pci.0.1.0.device=lpc
lpc.com1.path=stdio
pci.0.2.0.device=virtio-blk
pci.0.2.0.path=/var/vm/core.raw
pci.0.2.0.modern=true
pci.0.2.0.num_queues=2
pci.0.3.0.device=virtio-blk
pci.0.3.0.path=/var/vm/scratch.raw
pci.0.3.0.modern=true
pci.0.3.0.num_queues=2
pci.0.4.0.device=virtio-net
pci.0.4.0.backend=tap0
pci.0.4.0.modern=true
pci.0.4.0.queues=2
pci.0.4.0.rx_direct=true
EOF
cat >/etc/bhyve/workloads.json <<'EOF'
{"host_mib":1024,"desktop_cpus":[0],"io_cpus":{"foreground":[3]},"domains":{"0":1024},"guests":{"core":{"memory_mib":768,"cpus":[1,2],"io":"foreground","domain":0,"cache_level":3,"pci":[]}},"jails":{}}
EOF
adamantiumctl --json plan --guest core
desktopctl vm-check core
vmprofile run /etc/bhyve/core.profile
test ! -e /dev/vmm/core
test ! -e /var/run/bhyve-profile/guests/core/active
ifconfig tap0 destroy
adamantiumctl plan --guest core
"""

UPDATE_TOOLS = ("adamantium.py", "beupdate.py", "packageguard.py", "platformfiles.py",
                "portsapps.py", "releasecheck.py")
ASSETS = (*UPDATE_TOOLS, "setup.sh", "desktop-packages", "hostbroker.py", "vmpressure.py",
          "networksettings.py", "securedns.py", "vpnsettings.py",
          "install-package-policy.sh", "adamantium-packages.rules",
          "desktopctl.sh", "vmagent.py", "vmsleep.py", "hoststate.py", "monitor.py",
          "desktop-sleep.sh", "desktop-pressure.sh", "wifi-profiles.sh")
SCRIPTS = ("script", "desktop", "auto", "config")


def payload(args, password):
    stage = args.output / "payload"
    stage.mkdir()
    hashed = subprocess.check_output(["openssl", "passwd", "-6", "-stdin"],
                                     input=password + "\n", text=True)
    (stage / "password").write_text(hashed)
    (stage / "install.conf").write_text(INSTALL)
    (stage / "fixture.sh").write_text(FIXTURE)
    if args.linux_image:
        shutil.copyfile(args.linux_image, stage / "linux.raw")
        (stage / "guest.sh").write_text(LINUX)
    if args.source_overlay:
        shutil.copyfile(ROOT / "libexec/rc/rc.d/os-release", stage / "os-release")
        for folder, files in (("scripts", SCRIPTS), ("desktop", ASSETS)):
            for file in files:
                shutil.copyfile(ROOT / "usr.sbin/bsdinstall" / folder / file, stage / file)
        for file in ("vmaccept.py", "acceptance.json"):
            shutil.copyfile(ROOT / "share/examples/bhyve" / file, stage / file)
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R", "-V", "CORE_TEST",
                    "-o", args.output / "payload.iso", stage], check=True)


def install(args, disk):
    with machine(args, disk, True) as c:
        c.command("mount -t tmpfs -o size=256m tmpfs /tmp && mount -t cd9660 /dev/iso9660/CORE_TEST /mnt "
                  "&& cp /mnt/install.conf /tmp/install.conf")
        if args.source_overlay:
            for base, dest, files in (("/usr/share/bsdinstall/desktop", "assets", ASSETS),
                                      ("/usr/libexec/bsdinstall", "scripts", SCRIPTS)):
                c.command(f"cp -Rp {base} /tmp/{dest} && for f in {' '.join(files)}; do "
                          f"install -m 555 /mnt/$f /tmp/{dest}/$f || exit 1; done && "
                          f"mount -t nullfs -o ro /tmp/{dest} {base}")
        c.command("umount /mnt")
        c.command("BSDINSTALL_LOG=/tmp/install.log bsdinstall script /tmp/install.conf "
                  "</dev/null >/tmp/profile.log 2>&1 || { tail -100 /tmp/profile.log; exit 1; }", 3600)
        c.command("tail -35 /tmp/profile.log")


def check_core(args, c, password):
    c.command("test -f /root/core-iso-test && test ! -e /root/repo && mount -uw / && zfs mount -a && "
              "mount -t cd9660 /dev/iso9660/CORE_TEST /mnt && pw usermod root -H 0 </mnt/password")
    if args.source_overlay:
        c.command("install -m 555 /mnt/os-release /etc/rc.d/os-release && "
                  "install -m 555 /mnt/vmaccept.py /usr/local/bin/vmaccept && "
                  "install -m 444 /mnt/acceptance.json /usr/share/examples/bhyve/acceptance.json")
        if args.installed_disk:
            # Refresh only the disposable child. Fresh installs must test
            # the tools as shipped by the overlaid installer.
            c.command(f"for f in {' '.join(UPDATE_TOOLS)}; do "
                      "install -m 555 /mnt/$f /usr/local/libexec/freebsd-desktop/$f || exit 1; done")
    c.command("umount /mnt")
    c.send("sync; reboot")
    c.expect(rb"login: ", 300)
    c.send("root")
    c.expect(rb"[Pp]assword:")
    c.send(password)
    c.expect(rb"# ")
    c.command("mount -t cd9660 /dev/iso9660/CORE_TEST /mnt && test -f /root/core-iso-test && "
              'test "$(sysrc -n vm_dir)" = zfs:zroot/vm-bhyve && test "$(sysrc -n vm_enable)" = YES && '
              'test -z "$(find /var/tmp -name desktop-ports.\\*)" && visudo -c && kldstat -q -n vmm.ko')
    c.command("grep -x 'VARIANT_ID=core' /etc/os-release && adam version | grep '^Adamantium Core ' && "
              'test "$(adam version)" = "$(adamantium version)" && '
              'test -z "$(adam apps list)" && adam apps update && adam apps status && '
              'desktopctl help | grep -F "Adamantium Workstation and Core"')
    c.command("pkg query '%n' >/tmp/packages && cat /tmp/packages && "
              "! grep -E '^(qt6-|plasma|sddm|xorg)' /tmp/packages && vm init && adamantiumctl --json vm list")
    c.command("test /usr/local/sbin/adamaniumctl -ef /usr/local/sbin/adamantiumctl && "
              "adamaniumctl --json vm list && adamantiumctl --json inventory && "
              "adamantiumctl plan --cores 2 --memory-mib 768")
    c.command("! vmaccept workstation --interface wlan0 --peer 192.0.2.1 --output /tmp/workstation.json && "
              "grep '\"host_environment\": \"kvm\"' /tmp/workstation.json && "
              "! adamantiumctl qualify --manifest /usr/share/examples/bhyve/acceptance.json >/tmp/report && "
              "grep 'Wi-Fi and host  pending' /tmp/report")
    if args.linux_image:
        c.command("sh /mnt/guest.sh", 300)
    # No managed apps, then an unreachable catalog. Neither may publish a clone.
    c.command("! adamantiumctl update stage failed >/tmp/failed.log 2>&1 && "
              "grep 'no eligible applications' /tmp/failed.log && ! zfs list zroot/ROOT/failed && "
              "sh /mnt/fixture.sh && mv /var/db/adamantium/apps /root/hidden && "
              "! adamantiumctl update stage failed >/tmp/failed.log 2>&1 && "
              "! adamantiumctl update trial failed && ! zfs list zroot/ROOT/failed && "
              "mv /root/hidden /var/db/adamantium/apps")
    c.command("adamantiumctl update stage candidate && "
              "test \"$(cat /usr/local/share/core-fixture/version)\" = 1 && "
              "! adamantiumctl update confirm candidate && adamantiumctl update trial candidate", 240)
    c.command("adamantiumctl update rollback candidate && adamantiumctl --json update status "
              "| grep '\"trial\": null' && adamantiumctl update trial candidate")
    # Exercise the read-compatible property on a disposable signed update.
    # Both tool versions understand the property written for the predecessor.
    c.command('test "$(zfs get -H -o value org.adamantium:update zroot/ROOT/candidate)" = '
              '"$(zfs get -H -o value org.adamanium:update zroot/ROOT/candidate)" && '
              "adamantiumctl update rollback candidate && "
              "zfs inherit org.adamantium:update zroot/ROOT/candidate && "
              "adamaniumctl update trial candidate")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-overlay", action="store_true",
                        help="test source changes over older media, excludes release qualification")
    parser.add_argument("--installed-disk", type=Path,
                        help="resume after installation on a disposable copy of a fresh Core test disk")
    parser.add_argument("--linux-image", type=Path, help="optional linux-smoke EFI image")
    parser.add_argument("--cpu", default="host")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    args.output = args.output.absolute()
    if any("," in str(p) for p in (args.output, args.iso, args.code, args.vars)):
        parser.error("QEMU paths must not contain commas")
    args.output.mkdir(mode=0o700)
    password = secrets.token_hex(10)
    payload(args, password)
    disk = args.output / "disk.qcow2"
    if args.installed_disk:
        original = args.installed_disk.resolve(strict=True)
        log = original.with_name("installer.log")
        check_console(log)
        markers = (b"Adamantium Core installed.", b"Adamanium Core installed.")
        if not original.is_file() or not any(marker in log.read_bytes() for marker in markers):
            parser.error("expected a completed Core test installation and its installer.log")
        subprocess.run(["qemu-img", "check", "-f", "qcow2", original], check=True)
        subprocess.run(["qemu-img", "create", "-f", "qcow2", "-F", "qcow2",
                        "-b", original, disk], check=True)
        print("Resuming Core checks on an overlay of", original, flush=True)
    else:
        subprocess.run(["qemu-img", "create", "-f", "qcow2", disk, "48G"], check=True)
        print("Installing Core", "with source overlay" if args.source_overlay else "from media", flush=True)
        install(args, disk)
    with machine(args, disk) as c:
        check_core(args, c, password)
    log = args.output / "installed.log"
    if args.linux_image:
        data = log.read_bytes()
        if b"BHYVE_LINUX_MQ_PASS" not in data or b"BHYVE_LINUX_SMOKE_PASS" not in data:
            raise RuntimeError("Missing nested Linux network or boot success")
    log.rename(args.output / "core.log")
    # Deliberately leave the first trial unconfirmed to exercise the automatic fallback.
    for phase, version, action in (("trial", 2, "status"), ("fallback", 1, "trial candidate"),
                                   ("confirm", 2, "confirm candidate"), ("rollback", 2, "rollback candidate"),
                                   ("restored", 1, "status")):
        with machine(args, disk) as c:
            c.command("mount -uw / && zfs mount -a && /etc/rc.d/ldconfig start && "
                      f'test "$(cat /usr/local/share/core-fixture/version)" = {version} && '
                      f"pkg info -e core-fixture-{version} && /usr/local/sbin/vm list && "
                      f"/usr/local/bin/adam apps {action}")
        log.rename(args.output / (phase + ".log"))
        print(f"Core {phase} verified with fixture {version}", flush=True)


if __name__ == "__main__":
    main()
