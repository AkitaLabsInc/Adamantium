#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""Install an amd64 workstation ISO offline and exercise the installed system.

Requires KVM, QEMU, OVMF and xorriso. Build tools/tools/wtap,
tools/regression/net80211/pmf and tools/regression/bluetooth/att first.
The output directory must be new. It retains the disk and serial logs.
"""

import argparse
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "usr.sbin/bsdinstall/desktop"))
import disks

INSTALL = """PARTITIONS="vtbd0 GPT { auto freebsd-ufs / }"
DISTRIBUTIONS="base.txz kernel.txz"
export BSDINSTALL_DESKTOP_PROFILE=desktop
export BSDINSTALL_SKIP_DESKTOP=yes
#!/bin/sh
set -e
sysrc hostname=workstation-test
sysrc dumpdev=NO
pkg info -e ca_root_nss
pkg info -e pkg
test -r /boot/loader.conf.d/zz-desktop-wireless.conf
touch /root/workstation-iso-test
"""


def payload(args):
    obj, work = args.obj, args.output
    directory = work / "payload"
    directory.mkdir()
    (directory / "install.conf").write_text(INSTALL)
    if args.shm_tests:
        for name in ("posixshm_test", "memfd_test"):
            shutil.copyfile(args.shm_tests / name, directory / name)
    for path in ("tools/tools/wtap/wtap/wtap", "tools/tools/wtap/vis_map/vis_map",
                 "tools/regression/net80211/pmf/pmf_test", "tools/regression/bluetooth/att/att_test"):
        shutil.copyfile(obj / path, directory / Path(path).name)
    for path in ("net80211/assoc/desktop_wifi.sh", "bsdinstall/linuxbox_vnet.sh"):
        shutil.copyfile(ROOT / "tools/regression" / path, directory / Path(path).name)
    disk = disks.Disk("md0", "1", "", "", 64 * disks.MIB, 512, False, scheme="GPT", entries=128)
    disk.parts = [
        disks.Partition("md0p1", 1, 2048, 16383, "efi", "EFI", "", False, ("bootme",)),
        disks.Partition("md0p3", 3, 16384, 65535, "freebsd-ufs", "data", "", False),
    ]
    (directory / "layout.gpt").write_text(disks.restore_input(disk, disks.backup_layout(disk)))
    if args.linux_image:
        shutil.copyfile(args.linux_image, directory / "linux.raw")
        shutil.copyfile(args.bhyve_uefi, directory / "BHYVE_UEFI.fd")
    if args.performance:
        for path in ("tools/regression/vmm/tap/tap_test", "tools/regression/vmm/amdvi/amdvi_test",
                     "usr.sbin/bhyve/tests/virtio_pci_test", "tools/regression/net80211/he/he_test",
                     "tools/regression/net80211/sdio/sdio_test.ko"):
            shutil.copyfile(obj / path, directory / Path(path).name)
        for script in ("amdvi/coverage.sh", "tap/manager.sh"):
            shutil.copyfile(ROOT / "tools/regression/vmm" / script, directory / Path(script).name)
    if args.numa:
        shutil.copyfile(ROOT / "tools/regression/vmm/numa/placement.sh", directory / "placement.sh")
    if args.viewer:
        for test in ("rfb_test", "usb_tablet_test"):
            shutil.copyfile(obj / "usr.sbin/bhyve/tests" / test, directory / test)
        shutil.copyfile(Path(__file__).with_name("tablet_manager.sh"), directory / "tablet_manager.sh")
    if args.balloon:
        shutil.copyfile(ROOT / "tools/regression/vmm/reclaim/pressure.sh", directory / "pressure.sh")
        for path in ("tools/regression/vmm/reclaim/reclaim", "usr.sbin/bhyve/tests/virtio_balloon_test"):
            shutil.copyfile(obj / path, directory / Path(path).name)
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-R",
                    "-V", "WORKSTATION_TEST", "-o",
                    work / "payload.iso", directory], check=True)


class GuestCommandError(RuntimeError):
    """The guest shell returned an unsuccessful command status."""


# Device attach messages on the serial port can split the middle of
# init's prompt. Either complete half identifies the single-user shell.
SINGLE_USER_PROMPT = rb"(?:Enter full pathname of shell|or RETURN for /bin/sh:)"
# Adamantium highlights the seconds remaining. Plain and monochrome
# loaders send the same text without the terminal colour sequences.
AUTOBOOT_PROMPT = rb"Autoboot in (?:\x1b\[[0-9;]*m)*[0-9]+(?:\x1b\[[0-9;]*m)* seconds"
# At 80 columns bsddialog wraps "to begin" onto the next row on
# Adamantium. Older R11 media still have the FreeBSD welcome banner.
INSTALLER_WELCOME = rb"Welcome to (?:Adamantium|FreeBSD)! (?:Install offline|Would you like)"


def check_console(path, *, expected_exits=()):
    """A successful shell command or QEMU exit can hide a kernel diagnostic."""
    failure = re.compile(
        rb"panic: |Fatal trap \d+|lock order reversal:|acquiring duplicate lock of same type:"
        rb"|KVM internal error\. Suberror: \d+"
        rb"|Warning: memory type \S+ leaked memory on destroy"
        rb"|pid \d+ \([^)]+\).*exited on signal \d+"
        rb"|GEOM: .*secondary GPT header is not in the last LBA")
    exits = list(expected_exits)
    with path.open("rb") as log:
        for number, line in enumerate(log, 1):
            match = failure.search(line)
            if match:
                # Only the core-note fixture expects signal exits. Require
                # each exact child diagnostic once, in launch order.
                if exits and line.startswith(b"pid ") and line.rstrip(b"\r\n") == exits[0]:
                    exits.pop(0)
                    continue
                detail = line[match.start():].strip().decode(errors="replace")
                raise RuntimeError(f"{path}:{number}: {detail}")
    if exits:
        raise RuntimeError(f"{path}: missing expected process exit")


class Console:
    def __init__(self, process, selector, log):
        self.process, self.selector, self.log = process, selector, log
        self.buffer = b""
        selector.register(process.stdout, selectors.EVENT_READ)

    def expect(self, pattern, timeout=90):
        end = time.monotonic() + timeout
        while True:
            match = re.search(pattern, self.buffer)
            if match:
                self.buffer = self.buffer[match.end():]
                return match
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            if self.selector.select(min(1, remaining)):
                data = self.process.stdout.read(65536)
                if not data:
                    break
                self.log.write(data)
                self.log.flush()
                self.buffer = self.buffer[-65536:] + data
                if b"KDB: enter: panic" in self.buffer:
                    raise RuntimeError("FreeBSD entered the kernel debugger after a panic")
                if b"KVM internal error. Suberror:" in self.buffer:
                    raise RuntimeError("KVM internal error in outer QEMU, check the serial log "
                                       "and nested CPU settings")
                if b"qemu-system-x86_64: virtio-blk missing headers" in self.buffer:
                    raise RuntimeError("QEMU rejected a FreeBSD VirtIO block descriptor chain")
        raise RuntimeError(f"Expected {pattern!r}. Last serial output {self.buffer[-400:]!r}")

    def send(self, line, loader=False):
        # Pace the simulated serial port, especially the firmware's small FIFO.
        data = (line + ("\r" if loader else "\n")).encode()
        size = 1 if loader else 12
        for start in range(0, len(data), size):
            self.process.stdin.write(data[start:start + size])
            time.sleep(0.065 if loader else 0.035)

    def wait_for_exit(self, timeout):
        # Drain the serial pipe during shutdown. Waiting on QEMU with an
        # unread pipe can block when the guest emits its final console log.
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if self.selector.select(min(1, remaining)):
                data = self.process.stdout.read(65536)
                if not data:
                    break
                self.log.write(data)
                self.log.flush()
            elif self.process.poll() is not None:
                break
        return self.process.wait(timeout=max(0, deadline - time.monotonic()))

    def loader_prompt(self, line):
        # Under CPU load OVMF can echo NUL in place of the final CR. Only
        # complete that input line for an idempotent loader set/show command.
        # Wait for the real prompt first. A dropped character in the
        # middle of a line must not leave a second prompt in the FIFO.
        # A truncated "show boot_single" can become a bare "show".
        # Discard the listing even if an unrelated variable contains YES.
        pager = rb"--more--  <space> page down <enter> line down <q> quit "
        prompt = rb"(?s)\A.*?OK "
        pattern = rb"(?s)\A.*?(?:OK |" + pager + rb")" if line.startswith("show ") else prompt
        try:
            reply = self.expect(pattern, 10)[0]
        except RuntimeError:
            # Firmware can also drop the CR entirely. Complete only the
            # exact command we just sent, never arbitrary partial input.
            if self.process.poll() is not None or self.buffer not in (
                    line.encode(), line.encode() + b"\x00"):
                raise
            self.send("", loader=True)
            reply = self.expect(pattern, 10)[0]
        if reply.endswith(pager):
            self.process.stdin.write(b"q")
            self.expect(prompt, 10)
            return b""
        return reply

    def command(self, line, timeout=90):
        self.send(f'( {line} ); printf "\\n__STATUS__%s\\n" "$?"')
        if self.expect(rb"__STATUS__(\d+)\r?\n", timeout)[1] != b"0":
            raise GuestCommandError(f"FreeBSD command failed: {line}")
        self.expect(rb"# ")

    def configure_loader(self, line):
        for attempt in range(3):
            self.send(line, loader=True)
            echo = self.loader_prompt(line)
            if not line.startswith("set ") or line.encode() in echo:
                return
        raise RuntimeError(f"Loader repeatedly lost input for {line!r}")

    def start_kernel(self):
        """Complete a boot line whose final carriage return was lost."""
        self.send("boot", loader=True)
        try:
            # Leave the line break and following prompt for the caller.
            self.expect(rb"(?=[\r\n])", 5)
        except RuntimeError:
            # Both BIOS and OVMF can echo NUL instead of the final CR.
            # Never submit a truncated command or resend boot to a kernel
            # that has already started.
            if self.buffer not in (b"boot", b"boot\x00") or self.process.poll() is not None:
                raise
            self.send("", loader=True)

    def boot(self, install, loader_settings=()):
        self.expect(AUTOBOOT_PROMPT, 120)
        self.process.stdin.write(b"3")
        self.expect(rb"OK ")
        for line in ("set bsdinstall.multicons_disable=YES", *loader_settings):
            self.configure_loader(line)
        if not install:
            # A lost '-' in boot -s can silently boot to a login prompt.
            # Set the loader variable separately and confirm the round trip.
            for attempt in range(3):
                self.send("set boot_single=YES", loader=True)
                self.loader_prompt("set boot_single=YES")
                self.send("show boot_single", loader=True)
                if b"YES" in self.loader_prompt("show boot_single").splitlines():
                    break
            else:
                raise RuntimeError("Could not confirm single-user mode in the loader")
        # OVMF can drop input under load after "set console=comconsole".
        # Single-user tests only need RB_SERIAL in the kernel. The live
        # installer also needs the primary console switched for userland,
        # so defer that change until all setup commands have been verified.
        self.configure_loader("set console=comconsole" if install else "set boot_serial=YES")
        # A truncated boot command can return to the prompt with no error
        # message. Retry only after seeing the loader prompt on its own line.
        target = rb"Console type \[vt100\]:" if install else SINGLE_USER_PROMPT
        for attempt in range(3):
            self.start_kernel()
            result = self.expect(target + rb"|(?:^|[\r\n])(?P<loader>OK )", 180)
            if result["loader"] is None:
                break
        else:
            raise RuntimeError("Firmware repeatedly rejected the boot command")
        if install:
            self.send("xterm")
            self.expect(INSTALLER_WELCOME)
            self.expect(rb"ive System")
            self.process.stdin.write(b"\t\r")
            self.expect(rb"When finished, type 'exit' to return to the installer.")
        else:
            self.send("")
        self.expect(rb"# ")


def install_system(c):
    c.command("kenv -q desktop.wifi.mode | grep -x modern && test -r /etc/ssl/cert.pem")
    c.command('cd /usr/freebsd-dist && test -s MANIFEST && while read -r file hash rest; do '
              'test "$(sha256 -q "$file")" = "$hash" || exit 1; done < MANIFEST')
    c.command("mount -t cd9660 /dev/iso9660/WORKSTATION_TEST /mnt && "
              "cp /mnt/install.conf /tmp/install.conf && umount /mnt")
    # Match the installer's default runtime selection on full amd64 images.
    c.command("if grep -q '^lib32[.]txz[[:space:]]' /usr/freebsd-dist/MANIFEST; then "
              "sed -i '' 's/kernel.txz\"/kernel.txz lib32.txz\"/' /tmp/install.conf; fi")
    c.command("env BSDINSTALL_LOG=/tmp/installer.log bsdinstall script /tmp/install.conf </dev/null", 900)
    c.command("part=$(gpart show -p vtbd0 | awk '$4==\"freebsd-ufs\" {print $3;exit}'); "
              'mount "/dev/$part" /mnt && mount -t devfs devfs /mnt/dev')
    c.command("if grep -q lib32.txz /tmp/install.conf; then "
              "test -x /mnt/libexec/ld-elf32.so.1 && test -s /mnt/usr/lib32/libc++.so.1; fi")
    c.command(". /usr/libexec/bsdinstall/offline-firmware.subr && "
              "offline_firmware_install /mnt wifi-firmware-iwlwifi-kmod-22000 && "
              "offline_firmware_install /mnt iwmbt-firmware", 120)
    c.command("umount /mnt/dev && umount /mnt")
    print("UEFI install and offline Intel firmware passed", flush=True)


def check_system(c, roam_round_trips, viewer=False, desktop_tools=False, shm_tests=False):
    assets = "/usr/share/bsdinstall/desktop"
    c.command("mount -uw / && test -f /root/workstation-iso-test && uname -a")
    c.command("pkg info -e wifi-firmware-iwlwifi-kmod-22000 && pkg info -e iwmbt-firmware && "
              "test -r /boot/firmware/iwlwifi-QuZ-a0-hr-b0-77.ucode")
    c.command(f"cd {assets} && test -f monitor.py && sh -n linuxbox-net.sh && sh -n desktopctl.sh "
              "&& grep -q restore_input disks.py && tar tf vm-bhyve-source.tar.gz | grep -x lib/vm-native")
    c.command(f"cd {assets} && test -s linuxbox_exchange.py && grep -q linuxbox_exchange.py setup.sh "
              "&& grep -q exchange_profiles vmcenter.py && grep -q copy_verified disks.py")
    if desktop_tools:
        c.command(f"cd {assets} && test -s hostbroker.py && grep -q hostbroker.py setup.sh "
                  "&& sh -n linuxbox-create.sh && grep -q isolated_command linuxbox.py "
                  "&& tar xOf vm-bhyve-source.tar.gz lib/vm-native | grep -q hostbroker.py")
        c.command("grep -q 'vmusb resolve' /usr/share/examples/bhyve/vmprofile.sh && "
                  "vmusb 2>&1 | grep 'vmusb resolve'")
        print("Installed workload broker, manager, USB selector and LinuxBox assets passed", flush=True)
    c.command("mount -t cd9660 /dev/iso9660/WORKSTATION_TEST /mnt && "
              "install -m 0555 /mnt/wtap /mnt/vis_map /mnt/pmf_test /mnt/att_test /tmp/")
    if shm_tests:
        c.command("install -m 0555 /mnt/posixshm_test /mnt/memfd_test /tmp/")
        # An ATF skip also returns zero. Inspect the result file.
        for binary, cases in (("posixshm_test", "largepage_mlock"),
                              ("memfd_test", "basic cloexec disallowed_sealing write_seal mmap_write_seal "
                               "truncate_seals get_seals dup_seals immutable_seals")):
            c.command(f'cd /tmp && for case_name in {cases}; do echo "{binary} $case_name"; '
                      f'./{binary} -r /tmp/shm.result "$case_name" && grep -x passed /tmp/shm.result '
                      '|| { cat /tmp/shm.result; exit 1; }; done', 150)
        print("Large-page locking, partial unlock and native memfd regressions passed", flush=True)
    if viewer:
        c.command("install -m 0555 /mnt/rfb_test /mnt/usb_tablet_test /tmp/ && "
                  "/tmp/rfb_test && /tmp/usb_tablet_test")
        c.command("sh /mnt/tablet_manager.sh")
        print("Firmware console and USB tablet regressions passed", flush=True)
    c.command("kldload -n ng_hci && btgatt 2>&1 | grep controller-add && /tmp/att_test")
    c.command("/tmp/pmf_test && PATH=/tmp:$PATH "
              f"ROAM_ROUND_TRIPS={roam_round_trips} sh /mnt/desktop_wifi.sh",
              660 + (roam_round_trips - 1) * 30)
    print("Installed Bluetooth, PMF, WPA2, SAE H2E, OWE, roaming and enterprise regressions passed",
          flush=True)
    c.command("kldload -n if_bridge && kldload -n if_epair && "
              f"sh /mnt/linuxbox_vnet.sh {assets}")
    c.command('disk=$(mdconfig -a -t swap -s 64m) && gpart restore -l "$disk" < /mnt/layout.gpt && '
              'gpart backup "$disk" | grep bootme && gpart show -l "$disk" | grep data && '
              '! gpart restore -l "$disk" < /mnt/layout.gpt && mdconfig -d -u "${disk#md}"')
    print("VNET restart and GPT restore passed", flush=True)


def check_linux(c, network, balloon, numa, performance=False):
    c.command("kldload -n vmm && cp /mnt/linux.raw /tmp/linux.raw && truncate -s 4m /tmp/scratch.raw")
    if performance:
        c.command("install -m 0555 /mnt/tap_test /mnt/amdvi_test /mnt/virtio_pci_test /mnt/he_test /tmp/ && "
                  "/tmp/amdvi_test && /tmp/virtio_pci_test && /tmp/he_test && kldload /mnt/sdio_test.ko && "
                  "kldunload sdio_test")
        c.command("ifconfig tap10 create && ifconfig tap10 inet 192.0.2.1/24 up && "
                  "/tmp/tap_test && ifconfig tap10 destroy")
        c.command("sh /mnt/coverage.sh && sh /mnt/manager.sh")
        print("AMD-Vi, CPU mappings, TAP prefix, batching, MLO and simulated Morse SDIO passed", flush=True)
    placement = ""
    if numa:
        c.command("sh /mnt/placement.sh")
        print("NUMA profile, vm-bhyve, overrides and live wired allocations passed", flush=True)
        placement = "-p 0:4 -p 1:6 -o memory.numa_local=true -o io.cpuset=0,1 "
    c.command("ifconfig tap0 create && ifconfig tap0 inet 192.0.2.1/24 up && sysctl net.link.tap.up_on_open=1")
    if network == "vale":
        c.command("valectl -h vale0:tap0")
        backend = "vale0:guest,modern=true,queues=2"
        detach = "valectl -d vale0:tap0 && "
    else:
        backend = "tap0,modern=true,queues=2,rx_direct=true"
        detach = ""
    if performance:
        backend += ",adaptive_batch=true"
    device = ""
    markers = [b"BHYVE_LINUX_MQ_PASS"]
    if balloon:
        c.command("install -m 0555 /mnt/virtio_balloon_test /mnt/reclaim /tmp/ && "
                  "/tmp/virtio_balloon_test && /tmp/reclaim")
        device = "-s 5,virtio-balloon,balloon_size=0,page_reporting=true "
        markers.append(b"BHYVE_LINUX_BALLOON_READY")
        c.command("sh /mnt/pressure.sh </dev/null >/tmp/pressure.log 2>&1 & :")
    # bhyve leaves the console nonblocking. Keep teardown in the same
    # shell command so sh can reset its terminal before the next input.
    c.send(f"( bhyve -c 2 -m 768M -AHP {placement}-s 0,hostbridge -s 1,lpc "
           "-s 2,virtio-blk,/tmp/linux.raw,modern=true,num_queues=2 "
           "-s 3,virtio-blk,/tmp/scratch.raw,modern=true,num_queues=2 "
           f"-s 4,virtio-net,{backend} {device}"
           "-l com1,stdio -l bootrom,/mnt/BHYVE_UEFI.fd linux-smoke; rc=$?; "
           f"bhyvectl --vm=linux-smoke --destroy && {detach}ifconfig tap0 destroy || exit 99; "
           'exit "$rc" ); echo __BHYVE_EXIT__$?')
    for marker in markers + [b"BHYVE_LINUX_SMOKE_PASS"]:
        match = c.expect(marker + rb"|BHYVE_LINUX_SMOKE_FAIL|__BHYVE_EXIT__\d+", 180)
        if match[0] != marker:
            raise RuntimeError(f"Linux boot failed before {marker!r}")
    if c.expect(rb"__BHYVE_EXIT__(\d+)\r?\n")[1] != b"1":
        raise RuntimeError("Expected the Linux guest to power off")
    c.expect(rb"# ")
    time.sleep(1)
    if balloon:
        c.command('cat /tmp/pressure.log && grep -q "deflation passed" /tmp/pressure.log')
        print("Guest memory statistics, conditional live targets and deflation passed", flush=True)
    print(f"Nested bhyve Linux boot, memory, storage, {network} queue changes and ICMP passed", flush=True)


def numa_topology(first_mib, second_mib):
    return ["-smp", "8,sockets=2,cores=2,threads=2",
            "-object", f"memory-backend-ram,id=mem0,size={first_mib}M",
            "-object", f"memory-backend-ram,id=mem1,size={second_mib}M",
            "-numa", "node,nodeid=0,memdev=mem0,cpus=0-3",
            "-numa", "node,nodeid=1,memdev=mem1,cpus=4-7"]


def optical_drive(iso, machine, firmware, drive="auto", *, payload=None):
    """Keep all UEFI CDs on one controller, including the regression payload."""
    # QEMU/OVMF can stop servicing CD reads on both PIIX IDE and Q35 SATA.
    # Keep the native paths available for explicit comparisons and BIOS.
    if drive == "auto":
        drive = "virtio-scsi" if firmware == "UEFI" and machine in ("pc", "q35") else "ide"
    args = []
    for name, image in (("iso", iso), ("payload", payload)):
        if image is None:
            continue
        media = f"file={image},format=raw,media=cdrom,readonly=on"
        if drive == "virtio-scsi":
            args += ["-drive", f"if=none,id={name},{media}"]
            if name == "iso":
                args += ["-device", "virtio-scsi-pci,id=scsi"]
            args += ["-device", f"scsi-cd,bus=scsi.0,drive={name}"]
        else:
            args += ["-drive", media]
    return args


def run(args, install):
    work = args.output
    stage = "installer" if install else "installed"
    variables = work / f"{stage}.fd"
    shutil.copyfile(args.vars, variables)
    topology = numa_topology(1536, 2560) if args.numa else ["-smp", "4"]
    command = ["qemu-system-x86_64", "-enable-kvm", "-cpu", args.cpu, *topology, "-m", "4096",
               "-machine", "q35", "-nic", "none", "-nographic", "-monitor", "none", "-serial", "stdio",
               "-drive", f"if=pflash,format=raw,readonly=on,file={args.code}",
               "-drive", f"if=pflash,format=raw,file={variables}",
               "-drive", f"if=virtio,format=qcow2,file={work}/disk.qcow2"]
    payload = work / "payload.iso"
    if install:
        command += optical_drive(args.iso, "q35", "UEFI", payload=payload) + ["-boot", "order=d"]
    else:
        command += optical_drive(payload, "q35", "UEFI")
    with (selectors.DefaultSelector() as selector, (work / f"{stage}.log").open("wb") as log,
          subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, bufsize=0) as process):
        try:
            console = Console(process, selector, log)
            console.boot(install)
            if install:
                install_system(console)
            else:
                check_system(console, args.roam_round_trips, args.viewer, args.desktop_tools, args.shm_tests)
                if args.linux_image:
                    check_linux(console, args.network, args.balloon, args.numa, args.performance)
            console.send("sync; halt -p")
            if console.wait_for_exit(60):
                raise RuntimeError("QEMU exited abnormally")
            check_console(work / f"{stage}.log")
        finally:
            if process.poll() is None:
                try:
                    console.send("sync; halt -p")
                    console.wait_for_exit(20)
                except (OSError, subprocess.TimeoutExpired):
                    process.kill()
                    process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("obj", type=Path, help="amd64.amd64 build directory")
    parser.add_argument("output", type=Path, help="new directory for the disposable installation")
    parser.add_argument("--linux-image", type=Path, help="optional VMM linux-smoke boot image")
    parser.add_argument("--numa", action="store_true",
                        help="exercise wired and pinned guests using two unequal host NUMA nodes")
    parser.add_argument("--roam-round-trips", type=int, default=1,
                        help="number of round trips between simulated access points (1 to 100)")
    parser.add_argument("--balloon", action="store_true",
                        help="verify guest memory reports using a BHYVE_BALLOON=1 Linux image")
    parser.add_argument("--shm-tests", type=Path,
                        help="directory with self-contained FreeBSD memfd_test and posixshm_test programs")
    parser.add_argument("--desktop-tools", action="store_true",
                        help="check installed resource broker, companion, USB and LinuxBox assets")
    parser.add_argument("--viewer", action="store_true",
                        help="run the FreeBSD bhyve RFB and USB tablet regressions")
    parser.add_argument("--performance", action="store_true",
                        help="verify DMA mappings, adaptive batching, TAP steering and radio drivers")
    parser.add_argument("--network", choices=("tap", "vale"), default="tap",
                        help="Linux smoke test network backend")
    parser.add_argument("--bhyve-uefi", type=Path, help="edk2-bhyve firmware for the Linux guest")
    parser.add_argument("--cpu", default="host", help="QEMU CPU and nested virtualization flags")
    parser.add_argument("--code", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_CODE.4m.fd"))
    parser.add_argument("--vars", type=Path, default=Path("/usr/share/OVMF/x64/OVMF_VARS.4m.fd"))
    args = parser.parse_args()
    if bool(args.linux_image) != bool(args.bhyve_uefi):
        parser.error("Use --linux-image and --bhyve-uefi together")
    if args.performance and not args.linux_image:
        parser.error("--performance requires --linux-image")
    if args.network == "vale" and not args.linux_image:
        parser.error("VALE requires --linux-image")
    if args.balloon and not args.linux_image:
        parser.error("--balloon requires --linux-image")
    if args.numa and not args.linux_image:
        parser.error("--numa requires --linux-image")
    if not 1 <= args.roam_round_trips <= 100:
        parser.error("--roam-round-trips must be between 1 and 100")
    for path in (args.iso, args.code, args.vars, args.output):
        if "," in str(path):
            parser.error("QEMU drive paths cannot contain commas")
    args.output.mkdir(mode=0o700)
    payload(args)
    subprocess.run(["qemu-img", "create", "-f", "qcow2", args.output / "disk.qcow2", "16G"], check=True)
    run(args, True)
    run(args, False)


if __name__ == "__main__":
    main()
