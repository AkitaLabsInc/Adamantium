# SPDX-License-Identifier: BSD-2-Clause
"""Unprivileged LinuxBox diagnostics. Executed by Python inside the target."""

import ctypes as c
import errno
import fcntl
import json
import mmap
import os
from pathlib import Path
import select
import socket
import struct
import sys
import tempfile
import termios


def epoll():
    # The Rocky Linux 9 system Python predates os.eventfd (3.10).
    create = getattr(os, "eventfd", None)
    if create is None:
        create = c.CDLL(None, use_errno=True).eventfd
        create.argtypes = (c.c_uint, c.c_int)
        create.restype = c.c_int
    fd = create(0, os.O_CLOEXEC | os.O_NONBLOCK)
    if fd < 0:
        code = c.get_errno() or errno.EIO
        raise OSError(code, os.strerror(code))
    try:
        with select.epoll() as poll:
            poll.register(fd, select.EPOLLIN)
            counter = struct.pack("=Q", 42)
            return (os.write(fd, counter) == 8 and poll.poll(1) == [(fd, select.EPOLLIN)]
                    and os.read(fd, 8) == counter)
    finally:
        os.close(fd)


def terminal():
    master, slave = os.openpty()
    try:
        # Python added the winsize helpers in 3.11.
        if not getattr(termios, "tcsetwinsize", None):
            size = struct.pack("=4H", 24, 80, 0, 0)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, size)
            return fcntl.ioctl(master, termios.TIOCGWINSZ, bytes(8)) == size
        termios.tcsetwinsize(slave, (24, 80))
        return termios.tcgetwinsize(master) == (24, 80)
    finally:
        os.close(master)
        os.close(slave)


def ipc():
    a, b = socket.socketpair()
    with a, b, tempfile.TemporaryFile(dir="/dev/shm") as source:
        b.settimeout(2)
        source.truncate(4096)
        with mmap.mmap(source.fileno(), 4096) as shared:
            shared[:5] = b"frame"
            socket.send_fds(a, [b"x"], [source.fileno()])
            data, fds, flags, _ = socket.recv_fds(b, 1, 1)
            try:
                if data != b"x" or flags & socket.MSG_CTRUNC or len(fds) != 1:
                    return False
                with mmap.mmap(fds[0], 4096) as peer:
                    if peer[:5] != b"frame":
                        return False
                    peer[0] = 65
                return shared[:5] == b"Arame"
            finally:
                for fd in fds:
                    os.close(fd)


def memfd_pread():
    fd = os.memfd_create("linuxbox-read", os.MFD_CLOEXEC)
    try:
        os.write(fd, b"sample")
        return os.pread(fd, 8, 2) == b"mple" and os.lseek(fd, 0, os.SEEK_CUR) == 6
    finally:
        os.close(fd)


def memfd():
    fd = os.memfd_create("linuxbox-test", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        os.write(fd, b"sample")
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE)
        try:
            os.write(fd, b"x")
        except OSError as e:
            return (e.errno == errno.EPERM and
                    fcntl.fcntl(fd, fcntl.F_GET_SEALS) == fcntl.F_SEAL_WRITE)
        return False
    finally:
        os.close(fd)


def _unshare(flags):
    # Python before 3.12 lacks os.unshare even on a capable kernel.
    unshare = getattr(os, "unshare", None)
    if unshare is None:
        unshare = c.CDLL(None, use_errno=True).unshare
        unshare.argtypes = (c.c_int,)
        unshare.restype = c.c_int
    if unshare(flags) == -1:
        code = c.get_errno() or errno.EIO
        raise OSError(code, os.strerror(code))


def _child_check(check):
    # Any changes to the caller's namespaces end with this child.
    pid = os.fork()
    if pid == 0:
        status = errno.EIO
        try:
            status = 0 if check() else errno.ENOTSUP
        except OSError as e:
            status = e.errno or errno.EIO
        finally:
            os._exit(status)
    rc = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    if rc > 0:
        raise OSError(rc, os.strerror(rc))
    return rc == 0


def user_namespace():
    def probe():
        # A compatibility layer may accept a flag without providing the
        # isolation it promises. Verify the namespace identity changed.
        try:
            original = _namespace_id("user")
        except FileNotFoundError:
            # Still run unshare so an ABI without it can report ENOSYS.
            original = None
        _unshare(getattr(os, "CLONE_NEWUSER", 0x10000000))
        return original is not None and _namespace_id("user") != original

    return _child_check(probe)


def _namespace_id(name):
    info = os.stat("/proc/self/ns/" + name)
    return info.st_dev, info.st_ino


def sandbox_namespaces():
    """Check six namespace identities without mounting or running an app."""
    def probe():
        names = ("user", "mnt", "ipc", "uts", "net", "pid")
        original = {name: _namespace_id(name) for name in names}
        # Linux clone flags from linux/sched.h, also on pre-3.12 Python.
        flags = (getattr(os, "CLONE_NEWUSER", 0x10000000) |
                 getattr(os, "CLONE_NEWNS", 0x00020000) |
                 getattr(os, "CLONE_NEWIPC", 0x08000000) |
                 getattr(os, "CLONE_NEWUTS", 0x04000000) |
                 getattr(os, "CLONE_NEWNET", 0x40000000) |
                 getattr(os, "CLONE_NEWPID", 0x20000000))
        _unshare(flags)

        # CLONE_NEWPID only changes the PID namespace of future children.
        def isolated():
            return os.getpid() == 1 and all(_namespace_id(name) != original[name]
                                            for name in names)

        return _child_check(isolated)

    return _child_check(probe)


def seccomp():
    libc = c.CDLL(None, use_errno=True)
    mode = libc.prctl(21, 0, 0, 0, 0)  # PR_GET_SECCOMP, read-only
    if mode == -1:
        raise OSError(c.get_errno(), os.strerror(c.get_errno()))
    return mode in (0, 1, 2)


def render_node():
    for path in sorted(Path("/dev/dri").glob("renderD*")):
        if path.is_char_device() and os.access(path, os.R_OK | os.W_OK):
            return True
    return False


def vulkan_devices():
    """Enumerate the target's Linux Vulkan loader without a window or Vulkan tools."""
    class CreateInfo(c.Structure):
        _fields_ = [("type", c.c_uint32), ("next", c.c_void_p), ("flags", c.c_uint32),
                    ("app", c.c_void_p), ("layer_count", c.c_uint32), ("layers", c.c_void_p),
                    ("extension_count", c.c_uint32), ("extensions", c.c_void_p)]

    class Properties(c.Structure):
        # The VkPhysicalDeviceProperties prefix has a fixed Vulkan 1.0
        # ABI. Reserve aligned space for the unused UUID, limits and
        # sparse properties. Drivers always write the complete structure.
        _fields_ = [("api", c.c_uint32), ("driver", c.c_uint32), ("vendor", c.c_uint32),
                    ("device", c.c_uint32), ("kind", c.c_uint32), ("name", c.c_char * 256),
                    ("tail", c.c_uint64 * 256)]

    class QueueFamily(c.Structure):
        _fields_ = [("flags", c.c_uint32), ("count", c.c_uint32), ("timestamp", c.c_uint32),
                    ("granularity", c.c_uint32 * 3)]

    vk = c.CDLL("libvulkan.so.1")
    vk.vkDestroyInstance.restype = None
    vk.vkGetPhysicalDeviceProperties.restype = None
    vk.vkGetPhysicalDeviceQueueFamilyProperties.restype = None
    info = CreateInfo(type=1)  # VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO
    instance, count = c.c_void_p(), c.c_uint32()
    status = vk.vkCreateInstance(c.byref(info), None, c.byref(instance))
    if status:
        raise ValueError(f"vkCreateInstance returned {status}")
    try:
        status = vk.vkEnumeratePhysicalDevices(instance, c.byref(count), None)
        if status:
            raise ValueError(f"vkEnumeratePhysicalDevices returned {status}")
        if count.value > 64:
            raise ValueError("Unexpected number of Vulkan devices")
        if not count.value:
            return []
        handles = (c.c_void_p * count.value)()
        status = vk.vkEnumeratePhysicalDevices(instance, c.byref(count), handles)
        if status:
            raise ValueError(f"vkEnumeratePhysicalDevices returned {status}")
        devices = []
        for handle in handles[:count.value]:
            # ctypes converts array elements to Python integers. Preserve
            # the complete dispatchable pointer on 64-bit systems.
            device = c.c_void_p(handle)
            props, size = Properties(), c.c_uint32()
            vk.vkGetPhysicalDeviceProperties(device, c.byref(props))
            queues = vk.vkGetPhysicalDeviceQueueFamilyProperties
            queues(device, c.byref(size), None)
            if size.value > 256:
                raise ValueError("Unexpected number of Vulkan queue families")
            families = (QueueFamily * size.value)()
            queues(device, c.byref(size), families)
            # VK_QUEUE_GRAPHICS_BIT. Compute-only adapters cannot render a game.
            graphics = any(q.count and q.flags & 1 for q in families[:size.value])
            kind = {1: "integrated", 2: "discrete", 3: "virtual", 4: "cpu"}.get(props.kind, "other")
            devices.append({"name": props.name.decode("utf-8", "replace"), "type": kind,
                            "api": f"{(props.api >> 22) & 127}.{(props.api >> 12) & 1023}.{props.api & 4095}",
                            "graphics_queue": graphics})
        return devices
    finally:
        vk.vkDestroyInstance(instance, None)


def vulkan_checks(results):
    try:
        devices = vulkan_devices()
    except (OSError, AttributeError, ValueError) as exc:
        results["vulkan_device"] = f"{type(exc).__name__} {exc}"[:180]
        results["vulkan_gpu"] = "unavailable"
        return []
    # Keep the original enumeration check for callers that accept software
    # Vulkan. A virtual GPU may also be backed by software on its host.
    results["vulkan_device"] = "ok" if devices else "unavailable"
    gpu = any(d["type"] in ("integrated", "discrete", "virtual") and d["graphics_queue"]
              for d in devices)
    results["vulkan_gpu"] = "ok" if gpu else "unavailable"
    return devices


def main():
    if sys.platform != "linux" or os.geteuid() == 0:
        sys.exit("Run diagnostics as a normal Linux application user")
    results = {}
    for name, test in (("epoll_eventfd", epoll), ("pty_ioctl", terminal),
                       ("shm_fd_transfer", ipc), ("memfd_seals", memfd),
                       ("memfd_pread", memfd_pread),
                       ("user_namespace", user_namespace), ("sandbox_namespaces", sandbox_namespaces),
                       ("seccomp_query", seccomp),
                       ("drm_render_node", render_node)):
        try:
            ok = test()
            results[name] = "ok" if ok else "unavailable"
        except (OSError, AttributeError, ValueError, NotImplementedError) as exc:
            results[name] = f"{type(exc).__name__} {exc}"[:180]
    devices = vulkan_checks(results)
    print(json.dumps({"uid": os.geteuid(), "kernel": os.uname().release, "checks": results,
                      "vulkan_devices": devices}))


if __name__ == "__main__":
    main()
