# SPDX-License-Identifier: BSD-2-Clause
"""Run vmprofile's PCI transaction functions against two simulated functions."""

from pathlib import Path
import subprocess
import tempfile
import unittest


PROFILE = Path(__file__).resolve().parents[3] / "share/examples/bhyve/vmprofile.sh"
FUNCTIONS, MAIN = PROFILE.read_text().split('[ "$(id -u)" -eq 0 ]', 1)
FIXTURE = r'''
active=$PWD
printf 'pci0:8:0:0 ppt aaaa0001\npci0:8:0:1 snd bbbb0002\n' > devices
mock_driver=snd
mock_owner=
mock_available=1
mock_id=aaaa0001
pciconf()
{
    case "$1" in
    -l) printf "ppt7@pci0:8:0:0:\n%s8@pci0:8:0:1:\n" "$mock_driver" ;;
    -r) if [ "$2" = pci0:8:0:0 ]; then printf '%s \n' "$mock_id"; else echo bbbb0002; fi ;;
    -a) return 0 ;;
    *) exit 40 ;;
    esac
}
sysctl()
{
    case "$2" in
    dev.ppt.7.vm) printf '%s' "$mock_owner" ;;
    dev.ppt.8.vm) printf '%s' "$other" ;;
    dev.ppt.7.available|dev.ppt.8.available)
        [ "$mock_available" != missing ] || return 1
        echo "$mock_available" ;;
    *) exit 41 ;;
    esac
}
devctl()
{
    [ "$4" = pci0:8:0:1 ] || exit 42
    mock_driver=$5
    echo "$mock_driver" >> changes
}
'''


class ProfileClaims(unittest.TestCase):
    def run_profile(self, script, success=True, changes=()):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(["sh"], input=FUNCTIONS + FIXTURE + script, cwd=tmp,
                                    text=True, capture_output=True, timeout=10)
            log = Path(tmp, "changes")
            self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
            self.assertEqual(log.read_text().splitlines() if log.exists() else [], list(changes))

    def test_prebound_change_before_claim(self):
        for change in ("mock_id=ffffffff", "mock_id=cccc0003", "mock_id='aaaa0001 deadbeef'",
                       "mock_owner=sibling"):
            with self.subTest(change=change):
                self.run_profile(change + "; claim_devices", False)

    def test_recheck_after_every_reset(self):
        loop = MAIN[MAIN.rindex("while :; do"):]
        self.assertLess(loop.index("reset_links reset"), loop.index("verify_device_claims"))
        self.assertLess(loop.index("verify_device_claims"), loop.index("publish_view running"))
        for change in ("mock_id=ffff0001", "mock_driver=snd", "mock_owner=sibling", "other=sibling",
                       "mock_available=0", "mock_available=missing"):
            with self.subTest(change=change):
                self.run_profile("claim_devices; verify_device_claims; " + change +
                                 "; verify_device_claims", False, ["ppt"])

    def test_idle_device_can_recover_before_launch(self):
        self.run_profile("mock_available=0; claim_devices; mock_available=1; verify_device_claims; "
                         "return_devices", changes=["ppt", "snd"])

    def test_preflight_requires_ready_ppt_or_a_reset_of_its_bus(self):
        for available, reset, success in (("1", "", True), ("0", "", False),
                                          ("missing", "", False), ("0", "pci0:80:0:0", False),
                                          ("0", "pci0:8:0:1", True)):
            with self.subTest(available=available, reset=reset):
                self.run_profile(f"mock_available={available}; resets={reset}\n" + r'''
                    vmmdev=$PWD/vmm
                    vm_name=cachyos
                    devices='pci0:8:0:0=ppt pci0:8:0:1=snd'
                    bhyve() {
                        printf 'name=cachyos\nbootrom=%s/devices\n' "$PWD"
                        for f in 0 1; do
                            key=pci.0.5.$f
                            printf '%s.device=passthru\n%s.bus=8\n%s.slot=0\n%s.func=%s\n' \
                                "$key" "$key" "$key" "$key" "$f"
                        done
                        return 1
                    }
                    configure_view() { :; }
                    plan_cpus() { :; }
                    prepare_usb() { :; }
                    prepare_resources() { :; }
                    is_endpoint() { :; }
                    reset_links() { :; }
                    preflight
                ''', success=success)

    def test_failed_return_keeps_claim_for_recovery(self):
        for change in ("mock_available=0", "mock_available=missing", "other=sibling"):
            with self.subTest(change=change):
                self.run_profile("claim_devices; " + change + "; return_devices && exit 43; "
                                 "test -f claim-pci0:8:0:1 || exit 44; "
                                 "other=; mock_available=1; return_devices", changes=["ppt", "snd"])

    def test_gaming_shutdown_retires_latency_marker_only_after_recovery(self):
        self.run_profile(r'''
            runtime=$PWD/run
            vmmdev=$PWD/vmm
            active=$runtime/guests/cachyos/active
            mkdir -p "$active" || exit 50
            mv devices "$active/" || exit 51
            echo cachyos > "$active/vm"
            touch "$active/jails" "$active/latency-sensitive"
            claim_devices
            mock_available=0
            recover_session && exit 52
            test -e "$active/latency-sensitive" || exit 53
            mock_available=1
            recover_session || exit 54
            test ! -e "$active" && test -z "$(find "$runtime" -name 'completed.*')"
        ''', changes=["ppt", "snd"])

    def test_link_check_requires_complete_pci_inventory(self):
        for fault in ("", "missing", "partial", "extra"):
            with self.subTest(fault=fault):
                self.run_profile("fault=" + fault + r'''
                    records=$(cat devices)
                    devinfo() { echo 'ppt7 pci8 pcib6'; }
                    pciconf() {
                        case "$1" in
                        -l)
                            echo 'ppt7@pci0:8:0:0:'
                            if [ "$fault" != missing ]; then echo 'snd8@pci0:8:0:1:'; fi
                            if [ "$fault" = extra ]; then echo 'xhci0@pci0:8:0:2:'; fi
                            test "$fault" != partial ;;
                        -r)
                            if [ "$2" = pci0:8:0:0 ]; then echo aaaa0001; else echo bbbb0002; fi ;;
                        *) exit 55 ;;
                        esac
                    }
                    reset_link pci0:8:0:0 check
                ''', success=not fault)
