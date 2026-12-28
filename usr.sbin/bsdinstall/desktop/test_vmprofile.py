# SPDX-License-Identifier: BSD-2-Clause
"""Native bhyve profile runner stop protocol and recovery tests."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
PROFILE = ROOT.parents[2] / "share" / "examples" / "bhyve" / "vmprofile.sh"

FUNCTIONS = (
    "say", "die", "valid_name", "valid_runner_token", "lock_held",
    "runner_current", "runner_alive", "cleanup_runner_files",
    "cleanup_staging", "runner_cleanup", "runner_reset", "runner_begin",
    "runner_stop_requested", "clear_stop_request", "write_stop_request",
    "stop_if_requested", "vmm_pid", "vm_has_journal", "force_vmm_off",
    "stop_outcome", "stop_dead_runner", "stop_orphan_vmm", "stop_vm",
    "on_exit",
)

CONTROLLED_ENV = (
    "BHYVE_PID", "BHYVE_OUT", "BHYVECTL_RC", "PS_OUT", "KILL_RC",
    "KILL_REMOVES_VMM", "KILL_VM", "KEEP_VMM", "REMOVE_ON",
    "RELEASE_RUNNER_AFTER", "RELEASE_GUEST_LOCK_AFTER",
)

LOCKF = f"""#!{sys.executable}
import errno
import fcntl
import sys

fd = int(sys.argv[-1])
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError as error:
    if error.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
        sys.exit(75)
    sys.exit(2)
"""

PREAMBLE = '''
set -f
umask 077
root=$1
runtime=$root/run
shared_active=$runtime/active
active=$shared_active
vmmdev=$root/dev/vmm
view_root=$root/view
vm_name=web
guest_dir=$runtime/guests/web
runner_token=
journal_ready=0
staging=
LOG=$root/log
KILL_LOG=$root/kill-log
PATH=$root/bin:$PATH
export PATH
mkdir -p "$runtime" "$vmmdev" "$view_root"

sleep() {
    sleep_count=$((${sleep_count:-0} + 1))
    if [ -n "${RELEASE_RUNNER_AFTER:-}" ] &&
        [ "$sleep_count" -ge "$RELEASE_RUNNER_AFTER" ]; then
        release_runner
    fi
    if [ -n "${RELEASE_GUEST_LOCK_AFTER:-}" ] &&
        [ "$sleep_count" -ge "$RELEASE_GUEST_LOCK_AFTER" ]; then
        exec 8>&-
    fi
    return 0
}

release_runner() {
    [ -n "${runner_token:-}" ] || return 0
    released=$runner_token
    exec 7>&-
    runner_token=
    rm -f "$guest_dir/runner.id" "$guest_dir/$released"
}

bhyvectl() {
    printf 'bhyvectl %s\\n' "$*" >> "$LOG"
    action= vm=
    for arg do
        case "$arg" in
        --vm=*) vm=${arg#--vm=} ;;
        --get-vm-pid) action=get-vm-pid ;;
        --force-poweroff) action=force-poweroff ;;
        --destroy) action=destroy ;;
        esac
    done
    case "$action" in
    get-vm-pid)
        if [ -n "${BHYVE_OUT+x}" ]; then
            printf '%b' "$BHYVE_OUT"
            return "${BHYVECTL_RC:-0}"
        fi
        if [ -n "${BHYVE_PID+x}" ]; then
            if [ -n "$BHYVE_PID" ]; then
                printf 'vm pid:\\t%s\\n' "$BHYVE_PID"
            fi
            return "${BHYVECTL_RC:-0}"
        fi
        return "${BHYVECTL_RC:-1}"
        ;;
    force-poweroff)
        if [ "${KEEP_VMM:-0}" != 1 ] &&
            [ "${REMOVE_ON:-force}" = force ]; then
            rm -f "$vmmdev/$vm"
        fi
        ;;
    destroy)
        if [ "${KEEP_VMM:-0}" != 1 ]; then
            rm -f "$vmmdev/$vm"
        fi
        ;;
    esac
    return 0
}

ps() {
    printf '%s\\n' "${PS_OUT:-bhyve: web}"
}

kill() {
    printf 'kill %s\\n' "$*" >> "$KILL_LOG"
    if [ -n "${KILL_REMOVES_VMM:-}" ]; then
        rm -f "$vmmdev/${KILL_VM:-web}"
    fi
    return "${KILL_RC:-0}"
}

recover_session() {
    printf 'recover\\n' >> "$LOG"
    return "${RECOVER_RC:-0}"
}
'''

def function(source, name):
    match = re.search(rf"^{re.escape(name)}\(\)\n\{{.*?\n\}}", source, re.M | re.S)
    if match is None:
        raise AssertionError(f"{name} missing from vmprofile.sh")
    return match.group(0)


class VMProfileStop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = PROFILE.read_text()
        cls.functions = "\n".join(function(source, name) for name in FUNCTIONS)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        bindir = self.root / "bin"
        bindir.mkdir()
        lockf = bindir / "lockf"
        lockf.write_text(LOCKF)
        lockf.chmod(0o755)
        (self.root / "dev/vmm").mkdir(parents=True)

    def run_script(self, body, env=None, args=()):
        for name in ("run", "dev", "view"):
            shutil.rmtree(self.root / name, ignore_errors=True)
        for name in ("log", "kill-log"):
            (self.root / name).unlink(missing_ok=True)
        script = PREAMBLE + self.functions + "\n" + body + "\n"
        control = {
            key: value for key, value in os.environ.items()
            if key not in CONTROLLED_ENV
        }
        control.update(env or {})
        return subprocess.run(
            ["sh", "-c", script, "vmprofile-test", str(self.root), *args],
            env=control, capture_output=True, text=True, check=False)

    def values(self, result):
        values = {}
        for line in result.stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value
        return values

    def log(self):
        path = self.root / "log"
        return path.read_text().splitlines() if path.exists() else []

    def kill_log(self):
        path = self.root / "kill-log"
        return path.read_text().splitlines() if path.exists() else []

    def guest(self, name="web"):
        return self.root / "run/guests" / name

    def vmm(self, name="web"):
        path = self.root / "dev/vmm" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_lock_held(self):
        result = self.run_script('''
            mkdir -p "$guest_dir"
            printf 'x\\n' > "$guest_dir/lock"
            mkdir "$guest_dir/directory"
            ln -s "$guest_dir/lock" "$guest_dir/link"
            lock_held "$guest_dir/missing"; echo "missing=$?"
            lock_held "$guest_dir/directory"; echo "directory=$?"
            lock_held "$guest_dir/link"; echo "symlink=$?"
            lock_held "$guest_dir/lock"; echo "unlocked=$?"
            exec 7>> "$guest_dir/held"
            lockf -s -t 0 7
            lock_held "$guest_dir/held"; echo "held=$?"
            exec 7>&-
            lock_held "$guest_dir/held"; echo "released=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {
            "missing": "1", "directory": "2", "symlink": "2",
            "unlocked": "1", "held": "0", "released": "1",
        })

    def test_preflight_does_not_pass_the_runner_lock_to_bhyve(self):
        source = PROFILE.read_text()
        # Bash accepts 10>&- but FreeBSD sh passes "10" as an argument.
        self.assertNotRegex(source, r"\s\d{2,}[<>]")
        bhyve = self.root / "bin/bhyve"
        bhyve.write_text(f"""#!{sys.executable}
import os
import sys

if sys.argv[-1] != 'web' or 'config.dump=true' not in sys.argv:
    sys.exit(2)
try:
    os.fstat(7)
except OSError:
    pass
else:
    sys.exit(2)
print("name=web")
print("bootrom=" + sys.argv[0])
sys.exit(1)
""")
        bhyve.chmod(0o755)
        result = self.run_script(function(source, "preflight") + '''
            configure_view() { :; }
            plan_cpus() { :; }
            prepare_usb() { :; }
            prepare_resources() { :; }
            auto_nvidia_links() { :; }
            reset_links() { :; }
            config="$root/web.conf"
            devices= snapshots= wire=
            mkdir -p "$guest_dir"
            preflight
            runner_begin
            preflight
            runner_alive "$runner_token" || exit 1
            runner_cleanup
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_runner_lifecycle(self):
        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            token=$runner_token
            case "$token" in
            runner.*) echo "prefix=ok" ;;
            *) echo "prefix=bad" ;;
            esac
            printf 'current=%s\\n' "$(runner_current)"
            [ "$(runner_current)" = "$token" ]; echo "match=$?"
            runner_alive "$token"; echo "alive=$?"
            lock_held "$guest_dir/$token"; echo "token-locked=$?"
            runner_alive runner.bad; echo "invalid=$?"
            runner_alive runner.id; echo "pointer-id=$?"
            mkdir "$guest_dir/symlink-target"
            ln -s "$guest_dir/symlink-target" "$guest_dir/runner.symlink"
            runner_alive runner.symlink; echo "symlink-token=$?"
            rm "$guest_dir/runner.symlink"
            runner_cleanup
            runner_current; echo "current-gone=$?"
            runner_alive "$token"; echo "after-cleanup=$?"
            [ -e "$guest_dir/runner.id" ]; echo "pointer-gone=$?"
            runner_begin
            token2=$runner_token
            runner_reset
            [ -e "$guest_dir/$token2" ]; echo "reset-token-gone=$?"
            runner_current; echo "reset-current=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        values = self.values(result)
        self.assertEqual(values["prefix"], "ok")
        self.assertRegex(values["current"], r"^runner\.[a-zA-Z0-9_-]+$")
        self.assertEqual(values["match"], "0")
        self.assertEqual(values["alive"], "0")
        self.assertEqual(values["token-locked"], "0")
        self.assertEqual(values["invalid"], "1")
        self.assertEqual(values["pointer-id"], "1")
        self.assertEqual(values["symlink-token"], "1")
        self.assertEqual(values["current-gone"], "1")
        self.assertEqual(values["after-cleanup"], "1")
        self.assertEqual(values["pointer-gone"], "1")
        self.assertEqual(values["reset-token-gone"], "1")
        self.assertEqual(values["reset-current"], "1")

    def test_stop_request_protocol(self):
        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            token=$runner_token
            write_stop_request "$token" graceful; echo "write=$?"
            printf 'content=%s\\n' "$(tr '\\n' ' ' < "$guest_dir/stop.request")"
            ls -l "$guest_dir/stop.request" | awk '{print "mode=" $1}'
            runner_stop_requested; echo "requested=$?"
            printf 'id=runner.wrong\\nmode=graceful\\n' > "$guest_dir/stop.request"
            runner_stop_requested; echo "wrong=$?"
            clear_stop_request "$token"; echo "clear-wrong=$?"
            [ -e "$guest_dir/stop.request" ]; echo "still=$?"
            printf 'id=%s\\nmode=graceful\\n' "$token" > "$guest_dir/stop.request"
            clear_stop_request "$token"; echo "clear-right=$?"
            [ -e "$guest_dir/stop.request" ]; echo "gone=$?"
            clear_stop_request ""; echo "empty=$?"
            write_stop_request "$token" auto; echo "badmode=$?"
            write_stop_request "" graceful; echo "badtoken=$?"
            write_stop_request "$token" force; echo "force=$?"
            printf 'force-content=%s\\n' "$(tr '\\n' ' ' < "$guest_dir/stop.request")"
            rm -f "$guest_dir/stop.request"
            ( stop_if_requested; echo "after=$?" ); echo "none=$?"
            write_stop_request "$token" graceful
            ( stop_if_requested; echo "after=$?" ); echo "stop=$?"
            runner_reset
            runner_stop_requested; echo "reset=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        values = self.values(result)
        self.assertEqual(values["write"], "0")
        self.assertRegex(values["content"], r"^id=runner\.[a-zA-Z0-9_.-]+ mode=graceful $")
        self.assertEqual(values["mode"], "-rw-------")
        self.assertEqual(values["requested"], "0")
        self.assertEqual(values["wrong"], "1")
        self.assertEqual(values["clear-wrong"], "0")
        self.assertEqual(values["still"], "0")
        self.assertEqual(values["clear-right"], "0")
        self.assertEqual(values["gone"], "1")
        self.assertEqual(values["empty"], "1")
        self.assertEqual(values["badmode"], "1")
        self.assertEqual(values["badtoken"], "1")
        self.assertEqual(values["force"], "0")
        self.assertRegex(values["force-content"], r"^id=runner\.[a-zA-Z0-9_.-]+ mode=force $")
        self.assertEqual(values["none"], "0")
        self.assertEqual(values["stop"], "0")
        self.assertIn("Stop requested for VM web", result.stderr)
        self.assertEqual(values["reset"], "1")

    def test_vmm_pid(self):
        cases = [
            ({"BHYVE_PID": "4242", "PS_OUT": "bhyve: web"}, 0, "4242\n"),
            ({"BHYVE_PID": "4242", "PS_OUT": "bhyve: web -k config"}, 0, "4242\n"),
            ({"BHYVE_PID": "4242", "PS_OUT": "bhyve: webinar"}, 1, ""),
            ({"BHYVE_PID": "4242", "PS_OUT": "/usr/sbin/bhyve -m 1G"}, 1, ""),
            ({"BHYVE_PID": "1", "PS_OUT": "bhyve: web"}, 1, ""),
            ({"BHYVE_PID": "0", "PS_OUT": "bhyve: web"}, 1, ""),
            ({"BHYVE_PID": "abc", "PS_OUT": "bhyve: web"}, 1, ""),
            ({"BHYVE_PID": "", "PS_OUT": "bhyve: web"}, 1, ""),
            ({"BHYVE_OUT": "vm pid:\\t4242\\n", "PS_OUT": "bhyve: web"}, 0, "4242\n"),
            ({"BHYVE_OUT": "vm pid:\\tabc\\n", "PS_OUT": "bhyve: web"}, 1, ""),
            ({"BHYVE_OUT": "pid=4242\\n", "PS_OUT": "bhyve: web"}, 1, ""),
            ({}, 1, ""),
        ]
        for env, rc, output in cases:
            with self.subTest(env=env):
                result = self.run_script('vmm_pid web', env=env)
                self.assertEqual(result.returncode, rc, result.stderr)
                self.assertEqual(result.stdout, output)

    def test_journal_detection(self):
        result = self.run_script('''
            mkdir -p "$guest_dir"
            vm_has_journal web; echo "none=$?"
            mkdir -p "$shared_active"
            printf 'db\\n' > "$shared_active/vm"
            vm_has_journal web; echo "other=$?"
            vm_has_journal db; echo "shared=$?"
            rm "$shared_active/vm"
            ln -s "$guest_dir" "$shared_active/vm"
            vm_has_journal db; echo "shared-symlink=$?"
            rm "$shared_active/vm"
            printf 'web\\n' > "$shared_active/vm"
            mkdir -p "$guest_dir/active"
            rm -rf "$shared_active"
            vm_has_journal web; echo "guest=$?"
            rmdir "$guest_dir/active"
            ln -s "$shared_active" "$guest_dir/active"
            vm_has_journal web; echo "guest-symlink=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {
            "none": "1", "other": "1", "shared": "0",
            "shared-symlink": "1", "guest": "0", "guest-symlink": "1",
        })

    def test_force_vmm_off(self):
        body = '''
            if [ "${CREATE_VMM:-0}" = 1 ]; then : > "$vmmdev/web"; fi
            force_vmm_off web; echo "rc=$?"
            if [ -e "$vmmdev/web" ]; then echo "vmm=present"; else echo "vmm=gone"; fi
        '''
        cases = [
            ({}, "0", "gone", ["bhyvectl --force-poweroff --vm=web"]),
            ({"CREATE_VMM": "1"}, "0", "gone",
             ["bhyvectl --force-poweroff --vm=web"]),
            ({"CREATE_VMM": "1", "REMOVE_ON": "destroy"}, "0", "gone",
             ["bhyvectl --force-poweroff --vm=web", "bhyvectl --destroy --vm=web"]),
            ({"CREATE_VMM": "1", "KEEP_VMM": "1"}, "1", "present",
             ["bhyvectl --force-poweroff --vm=web", "bhyvectl --destroy --vm=web"]),
        ]
        for env, rc, state, calls in cases:
            with self.subTest(env=env):
                result = self.run_script(body, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                values = self.values(result)
                self.assertEqual(values, {"rc": rc, "vmm": state})
                self.assertEqual(self.log(), calls)

    def test_stop_outcome(self):
        cases = [
            ("clean", '', 0, "VM web stopped\n"),
            ("journal", 'mkdir -p "$guest_dir/active"', 1,
             "VM web stopped; recovery is required\n"),
            ("present", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"; '
             'printf "id=runner.aaaaaa\\nmode=graceful\\n" > "$guest_dir/stop.request"',
             1, "VM web is still present\n"),
            ("invalid-lock", 'mkdir -p "$guest_dir"; ln -s "$guest_dir/none" "$guest_dir/lock"',
             1, "Cannot inspect VM web state; check the service manually\n"),
        ]
        for name, setup, rc, expected in cases:
            with self.subTest(name=name):
                result = self.run_script(setup + f'''
                    stop_outcome ${{TOKEN:-}}
                    echo "rc=$?"
                ''', env={"TOKEN": "runner.aaaaaa"})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.values(result), {"rc": str(rc)})
                self.assertEqual(result.stderr, expected)
                if name == "present":
                    self.assertFalse((self.guest() / "stop.request").exists())

        result = self.run_script('''
            mkdir -p "$guest_dir"
            exec 7>> "$guest_dir/runner.bbbbbb"
            lockf -s -t 0 7
            printf 'runner.bbbbbb\\n' > "$guest_dir/runner.id"
            printf 'id=runner.aaaaaa\\nmode=graceful\\n' > "$guest_dir/stop.request"
            stop_outcome runner.aaaaaa
            echo "rc=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "1"})
        self.assertEqual(result.stderr, "VM web changed state; try again\n")
        self.assertFalse((self.guest() / "stop.request").exists())

        result = self.run_script('''
            mkdir -p "$guest_dir"
            RELEASE_RUNNER_AFTER=2
            runner_begin
            token=$runner_token
            stop_outcome "$token"
            echo "rc=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "0"})
        self.assertEqual(result.stderr, "VM web stopped\n")

        result = self.run_script('''
            mkdir -p "$guest_dir"
            exec 8>> "$guest_dir/lock"
            lockf -s -t 0 8
            RELEASE_GUEST_LOCK_AFTER=2
            stop_outcome ""
            echo "rc=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "0"})
        self.assertEqual(result.stderr, "VM web stopped\n")

    def test_stop_dead_runner(self):
        cases = [
            ("clean", 'mkdir -p "$guest_dir"', "graceful", {}, 0,
             "VM web stopped\n"),
            ("force-orphan", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"; '
             'printf "id=runner.aaaaaa\\nmode=graceful\\n" > "$guest_dir/stop.request"',
             "force", {}, 0, "VM web stopped\n"),
            ("force-journal", 'mkdir -p "$guest_dir/active"; : > "$vmmdev/web"',
             "force", {}, 1, "VM web stopped; recovery is required\n"),
            ("graceful", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "PS_OUT": "bhyve: web"}, 0,
             "Shutdown requested for VM web\n"),
            ("graceful-no-pid", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {}, 1,
             "Cannot locate the running bhyve process for VM web; use Force stop\n"),
            ("graceful-wrong-pid", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "PS_OUT": "bhyve: other"}, 1,
             "Cannot locate the running bhyve process for VM web; use Force stop\n"),
            ("graceful-kill-fails", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "KILL_RC": "1"}, 1,
             "Cannot signal bhyve process 4242 for VM web\n"),
            ("graceful-kill-fails-gone", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "KILL_RC": "1",
                          "KILL_REMOVES_VMM": "1"}, 0, "VM web stopped\n"),
            ("graceful-kill-fails-journal",
             'mkdir -p "$guest_dir/active"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "KILL_RC": "1",
                          "KILL_REMOVES_VMM": "1"}, 1,
             "VM web stopped; recovery is required\n"),
            ("force-fails", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"; '
             'printf "id=runner.aaaaaa\\nmode=force\\n" > "$guest_dir/stop.request"',
             "force", {"KEEP_VMM": "1"}, 1, "VM web did not stop\n"),
        ]
        for name, setup, mode, env, rc, expected in cases:
            with self.subTest(name=name):
                result = self.run_script(setup + f'''
                    vm_name=web
                    guest_dir="$runtime/guests/web"
                    stop_dead_runner runner.aaaaaa {mode}
                    echo "rc=$?"
                ''', env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.values(result), {"rc": str(rc)})
                self.assertEqual(result.stderr, expected)
                if name == "force-orphan":
                    self.assertEqual(self.log(),
                                     ["bhyvectl --force-poweroff --vm=web"])
                    self.assertEqual(self.kill_log(), [])
                    self.assertFalse((self.guest() / "stop.request").exists())
                elif name == "graceful":
                    self.assertEqual(self.log(),
                                     ["bhyvectl --get-vm-pid --vm=web"])
                    self.assertEqual(self.kill_log(), ["kill -TERM 4242"])
                elif name in ("graceful-no-pid", "graceful-wrong-pid"):
                    self.assertEqual(self.kill_log(), [])

    def test_stop_vm_arguments_and_state(self):
        for args, message in [
                (("web", "auto"), "vmprofile: invalid stop mode: auto\n"),
                (("-bad", "graceful"), "vmprofile: invalid VM name\n"),
                (("..", "force"), "vmprofile: invalid VM name\n"),
                (("a/b", "force"), "vmprofile: invalid VM name\n"),
                (("", "graceful"), "vmprofile: invalid VM name\n"),
                (("web", "graceful"), "VM web is not running\n")]:
            with self.subTest(args=args):
                result = self.run_script('stop_vm "$2" "$3"', args=args)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, message)

        profile = self.root / "web.profile"
        profile.write_text("# test profile\nconfig=/tmp/web.conf\nvm=myweb\n")
        result = self.run_script('stop_vm "$2" "$3"',
                                 args=(str(profile), "graceful"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "VM myweb is not running\n")

        profile.write_text("config=/tmp/web.conf\n")
        result = self.run_script('stop_vm "$2" "$3"',
                                 args=(str(profile), "force"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "vmprofile: invalid VM name\n")

        result = self.run_script('''
            cd "$root"
            printf 'config=/tmp/web.conf\\n' > web
            stop_vm "$2" "$3"
        ''', args=("web", "force"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "VM web is not running\n")

        profile.write_text("vm=../bad\n")
        result = self.run_script('stop_vm "$2" "$3"',
                                 args=(str(profile), "force"))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "vmprofile: invalid VM name\n")

        result = self.run_script('''
            mkdir -p "$guest_dir/active"
            stop_vm web force
        ''')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr,
            "VM web requires recovery; run vmprofile.sh recover web\n")

        result = self.run_script('''
            mkdir -p "$shared_active"
            printf 'web\\n' > "$shared_active/vm"
            stop_vm web graceful
        ''')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr,
            "VM web requires recovery; run vmprofile.sh recover web\n")

        result = self.run_script('''
            mkdir -p "$guest_dir"
            ln -s "$guest_dir/none" "$guest_dir/lock"
            stop_vm web graceful
        ''')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            result.stderr,
            "Cannot inspect VM web state; check the service manually\n")

        result = self.run_script('''
            mkdir -p "$guest_dir"
            exec 8>> "$guest_dir/lock"
            lockf -s -t 0 8
            stop_vm web graceful
        ''')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "VM web is busy; try again\n")

    def test_stop_vm_orphan_vmm(self):
        cases = [
            ("force-no-pid", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "force", {}, 0, "VM web stopped\n", "force-poweroff"),
            ("force-locked", 'mkdir -p "$guest_dir"; exec 8>> "$guest_dir/lock"; '
             'lockf -s -t 0 8; : > "$vmmdev/web"', "force", {}, 0,
             "VM web stopped\n", "force-poweroff"),
            ("force-fails", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "force", {"KEEP_VMM": "1"}, 1, "VM web did not stop\n", "destroy"),
            ("force-journal", 'mkdir -p "$guest_dir/active"; : > "$vmmdev/web"',
             "force", {}, 1, "VM web stopped; recovery is required\n",
             "force-poweroff"),
            ("graceful", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "PS_OUT": "bhyve: web"}, 0,
             "Shutdown requested for VM web\n", "get-vm-pid"),
            ("graceful-no-pid", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {}, 1,
             "Cannot locate the running bhyve process for VM web; use Force stop\n",
             None),
            ("graceful-kill-fails", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "KILL_RC": "1"}, 1,
             "Cannot signal bhyve process 4242 for VM web\n", "get-vm-pid"),
            ("graceful-gone", 'mkdir -p "$guest_dir"; : > "$vmmdev/web"',
             "graceful", {"BHYVE_PID": "4242", "KILL_RC": "1",
                          "KILL_REMOVES_VMM": "1"}, 0, "VM web stopped\n",
             "get-vm-pid"),
        ]
        for name, setup, mode, env, rc, expected, call_kind in cases:
            with self.subTest(name=name):
                result = self.run_script(setup + f'\nstop_vm web {mode}\n', env=env)
                self.assertEqual(result.returncode, rc, result.stderr)
                self.assertEqual(result.stderr, expected)
                calls = self.log()
                if call_kind is None:
                    self.assertEqual(self.kill_log(), [])
                elif call_kind == "force-poweroff":
                    self.assertEqual(calls,
                                     ["bhyvectl --force-poweroff --vm=web"])
                    self.assertEqual(self.kill_log(), [])
                elif call_kind == "destroy":
                    self.assertEqual(calls, [
                        "bhyvectl --force-poweroff --vm=web",
                        "bhyvectl --destroy --vm=web",
                    ])
                    self.assertEqual(self.kill_log(), [])
                elif call_kind == "get-vm-pid":
                    self.assertEqual(calls,
                                     ["bhyvectl --get-vm-pid --vm=web"])
                if name == "graceful":
                    self.assertEqual(self.kill_log(), ["kill -TERM 4242"])
                if name == "force-no-pid":
                    self.assertNotIn("bhyvectl --get-vm-pid --vm=web", calls)

    def test_stop_vm_live_runner(self):
        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            printf 'token=%s\\n' "$runner_token"
            : > "$vmmdev/web"
            stop_vm web graceful
        ''', env={"BHYVE_PID": "4242", "PS_OUT": "bhyve: web"})
        self.assertEqual(result.returncode, 0, result.stderr)
        values = self.values(result)
        self.assertEqual(result.stderr, "Shutdown requested for VM web\n")
        self.assertEqual(values["token"], self._request_token("graceful"))
        self.assertEqual(self.log(), ["bhyvectl --get-vm-pid --vm=web"])
        self.assertEqual(self.kill_log(), ["kill -TERM 4242"])

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            printf 'token=%s\\n' "$runner_token"
            stop_vm web graceful
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        values = self.values(result)
        self.assertEqual(result.stderr, "Stop requested for VM web\n")
        self.assertEqual(values["token"], self._request_token("graceful"))
        self.assertEqual(self.log(), [])
        self.assertEqual(self.kill_log(), [])

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            : > "$vmmdev/web"
            stop_vm web graceful
            echo "rc=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "1"})
        self.assertEqual(
            result.stderr,
            "Could not locate the running VM process for VM web; use Force stop\n")
        self.assertFalse((self.guest() / "stop.request").exists())
        calls = self.log()
        self.assertTrue(calls)
        self.assertTrue(all(call == "bhyvectl --get-vm-pid --vm=web"
                            for call in calls))
        self.assertEqual(self.kill_log(), [])

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            : > "$vmmdev/web"
            stop_vm web graceful
            echo "rc=$?"
        ''', env={"BHYVE_PID": "4242", "PS_OUT": "bhyve: web", "KILL_RC": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "1"})
        self.assertEqual(result.stderr,
                         "Cannot signal bhyve process 4242 for VM web\n")
        self.assertFalse((self.guest() / "stop.request").exists())
        self.assertEqual(self.kill_log(), ["kill -TERM 4242"])

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            : > "$vmmdev/web"
            stop_vm web graceful
            echo "rc=$?"
        ''', env={"BHYVE_PID": "4242", "PS_OUT": "bhyve: web",
                  "KILL_RC": "1", "KILL_REMOVES_VMM": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "0"})
        self.assertEqual(result.stderr, "Stop requested for VM web\n")
        self.assertEqual(self.kill_log(), ["kill -TERM 4242"])

        result = self.run_script('''
            mkdir -p "$guest_dir"
            RELEASE_RUNNER_AFTER=1
            runner_begin
            stop_vm web graceful
            echo "rc=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "0"})
        self.assertEqual(result.stderr, "VM web stopped\n")
        self.assertFalse((self.guest() / "stop.request").exists())

        result = self.run_script('''
            mkdir -p "$guest_dir"
            RELEASE_RUNNER_AFTER=1
            runner_begin
            : > "$vmmdev/web"
            stop_vm web force
            echo "rc=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "0"})
        self.assertEqual(result.stderr, "VM web stopped\n")
        self.assertEqual(self.log(), ["bhyvectl --force-poweroff --vm=web"])
        self.assertEqual(self.kill_log(), [])
        self.assertFalse((self.guest() / "stop.request").exists())

        result = self.run_script('''
            mkdir -p "$guest_dir"
            RELEASE_RUNNER_AFTER=2
            runner_begin
            stop_vm web force
            echo "rc=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "0"})
        self.assertEqual(result.stderr, "VM web stopped\n")
        self.assertFalse((self.guest() / "stop.request").exists())

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            printf 'token=%s\\n' "$runner_token"
            : > "$vmmdev/web"
            stop_vm web force
            echo "rc=$?"
        ''', env={"BHYVE_PID": "4242"})
        self.assertEqual(result.returncode, 0, result.stderr)
        values = self.values(result)
        self.assertEqual(values["rc"], "0")
        self.assertEqual(result.stderr,
                         "Stop requested for VM web; cleanup is still finishing\n")
        self.assertEqual(self.log(), ["bhyvectl --force-poweroff --vm=web"])
        self.assertEqual(self.kill_log(), [])
        self.assertEqual(self._request_token("force"), values["token"])
        self.assertTrue((self.guest() / "stop.request").exists())

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            : > "$vmmdev/web"
            stop_vm web force
            echo "rc=$?"
        ''', env={"KEEP_VMM": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"rc": "1"})
        self.assertEqual(result.stderr, "VM web did not stop\n")
        self.assertEqual(self.log(), [
            "bhyvectl --force-poweroff --vm=web",
            "bhyvectl --destroy --vm=web",
        ])
        self.assertEqual(self.kill_log(), [])
        self.assertFalse((self.guest() / "stop.request").exists())

    def _request_token(self, mode):
        content = (self.guest() / "stop.request").read_text()
        lines = content.splitlines()
        self.assertEqual(lines[1], f"mode={mode}")
        self.assertTrue(lines[0].startswith("id="))
        return lines[0][3:]


    def test_on_exit_cleanup(self):
        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            staging="$runtime/session.abc"
            mkdir -p "$staging"
            : > "$staging/file"
            journal_ready=0
            trap on_exit EXIT
            exit 7
        ''')
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.log(), [])
        guest = self.guest()
        self.assertEqual(list(guest.glob("runner.*")), [])
        self.assertEqual(list(guest.glob("pointer.*")), [])
        self.assertFalse((guest / "runner.id").exists())
        self.assertFalse((self.root / "run/session.abc").exists())

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            staging="$runtime/session.def"
            mkdir -p "$staging"
            : > "$staging/file"
            journal_ready=1
            trap on_exit EXIT
            exit 3
        ''')
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(self.log(), ["recover"])
        self.assertFalse((self.root / "run/session.def").exists())
        self.assertEqual(list(self.guest().glob("runner.*")), [])

        result = self.run_script('''
            mkdir -p "$guest_dir"
            runner_begin
            staging="$runtime/session.ghi"
            mkdir -p "$staging"
            : > "$staging/file"
            journal_ready=1
            trap on_exit EXIT
            exit 0
        ''', env={"RECOVER_RC": "1"})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr,
                         "Recovery incomplete. Run vmprofile.sh recover web\n")
        self.assertEqual(self.log(), ["recover"])
        self.assertFalse((self.root / "run/session.ghi").exists())
        self.assertEqual(list(self.guest().glob("runner.*")), [])

    def test_staging_cleanup_is_bounded(self):
        result = self.run_script('''
            mkdir -p "$runtime/outside" "$runtime/session.valid"
            : > "$runtime/outside/keep"
            : > "$runtime/session.valid/a"
            : > "$runtime/session.valid/.hidden"
            staging="$runtime/../outside"
            cleanup_staging
            [ -e "$runtime/outside/keep" ]; echo "outside=$?"
            staging="$runtime/session.valid"
            cleanup_staging
            [ -e "$runtime/session.valid" ]; echo "valid=$?"
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result), {"outside": "0", "valid": "1"})


if __name__ == "__main__":
    unittest.main()
