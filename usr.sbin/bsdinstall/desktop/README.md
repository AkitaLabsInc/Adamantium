# FreeBSD desktop host

This installation profile pairs a native Plasma desktop with FreeBSD jails,
bhyve guests and Linux ABI applications. The host keeps its own desktop and
input hardware while assigned PCI functions are owned by a guest. The
[project checklist](TODO.md) records implementation and hardware-validation
work for this configuration.

## Installation

Build and install this source tree using the usual FreeBSD buildworld,
buildkernel and release procedures. On amd64 and aarch64, interactive
`bsdinstall auto` selects the desktop profile by default. The base profile
remains available in the installation menu. A working package repository and
network connection are required for desktop setup.

On an installed system built from this tree, run the desktop installer as an
administrator.

```
BSDINSTALL_CHROOT=/ bsdinstall desktop
```

The optional argument `nvidia`, `intel`, `amd`, `radeon` or `none` overrides
automatic graphics-vendor detection. For example, a modern NVIDIA desktop
uses `BSDINSTALL_CHROOT=/ bsdinstall desktop nvidia`. The installed driver
packages must match the running FreeBSD kernel ABI. On a custom CURRENT
kernel, build the matching driver port when binary modules are unavailable
or incompatible. The installer already offers firmware installation using
`fwget(8)`.

The profile installs sudo and enables password-authenticated administration
for wheel members. Desktop account creation in the installer suggests the
wheel and video groups. For an existing account, an administrator can add
only the appropriate membership using `pw groupmod`. Plasma, SDDM, the
Breeze Dark default, Xwayland, PipeWire, WirePlumber, the OSS audio backend,
Vulkan tools, Wi-Fi manager, the Rocky Linux userland and the included desktop
utilities are installed through pkg. On aarch64 the profile uses the Plasma
6 LTS packages. The display manager is enabled for the next boot.

## Audio, graphics and updates

The session autostart launches PipeWire with the installed WirePlumber
configuration, enables the PipeWire PulseAudio protocol server, and applies
the dark theme for new Plasma accounts. It serializes audio startup in the
user's private XDG runtime directory, supervises the processes it launches,
and stops those processes when the runtime directory is removed. The desktop
profile uses `pipewire-spa-oss-ng` for new installations and retains an existing
`pipewire-spa-oss` installation when present. The OSS backend is supplied
by Ports. Linux applications that use PulseAudio can connect through the
PulseAudio-compatible server when their environment grants access to its
socket. Bluetooth audio, professional JACK/low-latency audio workloads and
Wayland screen capture need separate end-to-end validation.

Run these commands inside the graphical session.

```
desktopctl audio
desktopctl graphics
desktopctl status
```

Use `desktopctl audio-latency` to inspect the current PipeWire graph settings.
For a low-latency workload, `desktopctl audio-latency 128` temporarily forces
a 128-frame graph quantum. Observe audio timing and underruns with `pw-top`
and restore adaptive quantum selection using `desktopctl audio-latency auto`.
Suitable periods depend on the device and workload.

The installer selects packages from the configured ABI-compatible repositories,
including the native Wine Proton and Linux Steam utilities on amd64. CURRENT
uses the Latest ports branch by default. `sudo desktopctl updates` refreshes
package catalogues and previews ports upgrades. `sudo desktopctl upgrade`
creates a boot environment when supported and runs the normal pkg upgrade
transaction for installed ports packages. The source-built base system can be
updated from this tree using the usual FreeBSD workflow. Restart the desktop
or reboot after graphics kernel-module upgrades as appropriate. Steam's own
Linux/Proton downloads and the software repositories inside Linux guests have
independent update schedules.

## Native and virtual desktops

The prior passthrough runner and examples are installed with bhyve. Adapt
`/usr/share/examples/bhyve/gaming.profile` and `gaming.conf` for the host's
actual PCI selectors, guest firmware variables, storage and network. Install
the prepared profile as `/etc/bhyve/gaming.profile`, using administrator-owned
files. The desktop profile installs the runner at `/usr/local/sbin/vmprofile`
when the examples are present. See `/usr/share/examples/bhyve/README.profile`.

```
sudo vmprofile check /etc/bhyve/gaming.profile
sudo desktopctl vm gaming
```

The Gaming VM application menu item invokes the same command. Additional
named profiles in `/etc/bhyve` can launch Fedora, Debian, Windows or OpenBSD.
The included `development.conf` and `development.profile` show independent
Linux guests with their own local consoles, storage and network interfaces.
Profiles that manage shared hardware, jails or host hooks coordinate through
the shared-resource lock. Other guests can run concurrently with independent
VM locks and recovery journals.
Linux guests use native VirtIO drivers. A dedicated GPU and dedicated USB
controller provide the guest's hardware driver with the physical functions
and endpoints. Device reset and host-driver reattachment are journalled by
vmprofile. For reliable simultaneous host and guest displays, keep a separate
host GPU and host input path. The example uses one virtual socket, four
virtual cores with two virtual threads each, eight modern VirtIO block queues,
and a host memory headroom estimate. Select memory, queue count and CPU
placement for the actual host and backing storage.
Root VM launches with a configured memory reserve serialize admission and
memory setup. The check accounts for wired allocations by earlier guests.

For NVMe/ZFS storage, use a dedicated dataset or zvol per guest and keep guest
UEFI variables with that guest. Keep ZFS sync semantics and guest flushes
intact. Compare `primarycache=metadata` against the default for a guest disk
with a large effective filesystem cache.
Use `nocache` when direct I/O is appropriate for the backing file. The new
block backend can dispatch adjacent operations in parallel on SSD storage and
serializes complete flush barriers across request queues. Profile snapshots are
made before the guest starts and no running device state is captured by that
operation.

## LinuxBox

LinuxBox offers a common application launch and package installation command
for the Linux ABI, Linux jails and Linux guests accessible over SSH. Each
profile stores an isolated guest user and package manager. The host never
shares an entire home directory or all of `/dev` with a guest automatically.

Create a Debian Linux jail using Linuxulator and debootstrap.

```
linuxbox create debian --suite stable
linuxbox install debian htop
linuxbox run debian htop
```

The generated jail resides under `/var/db/linuxbox/jails`, uses the
administrator-controlled configuration in `/etc/jail.conf.d`, restricted devfs,
Linux proc/sys filesystems, and inherited IPv4 host networking. Applications
inside it share the FreeBSD kernel. Applications run with the Linux userland's
account and supplementary groups. For guests needing their own network stack,
create a VNET jail or a bhyve VM. The creator leaves interrupted bootstrap
staging directories available for inspection. The registered profile can retry
starting the jail after a failed initial launch.

Register an existing jail or a prepared Linux VM. In the VM case, configure
OpenSSH access to the guest using its normal account and host key checking.
Enable X11 forwarding in the guest SSH server and install xauth there for
applications that support X11.

```
linuxbox add fedora vm fedora-dev --user developer --manager dnf --display x11
linuxbox add cachyos vm cachyos-dev --user gamer --manager pacman --start-profile cachyos
linuxbox install fedora /absolute/path/to/application.rpm
linuxbox run fedora application --some-option
linuxbox export fedora editor 'Linux Editor' application
```

`linuxbox install` accepts repository package names or local .deb, .rpm,
and Pacman package archives appropriate to the guest package manager. Local
archives are copied to a private temporary guest directory, installed with the
guest package manager and cleaned up. A jail is started on demand if it is
configured. SSH profiles can connect to running guests. An optional
`--start-profile` launches a prepared bhyve profile on demand and waits up to
120 seconds for the configured key-authenticated SSH endpoint. Classic Linux X11
applications can be exported into the application menu. For GUI applications
in a jail, an administrator can configure the required X11 socket mount and
per-user Xauthority cookie and register the profile with `--display x11
--xauthority /path/in/guest`. X11 access permits the application to interact
with that display as authorized by the cookie. For a full Wayland, GPU,
USB or Linux-kernel-dependent session, choose a VM profile and use its desktop.

The built-in native profile launches Linux ELF executables enabled by
`linux(4)`, using the host Linux libraries under `/compat/linux` when present.
It can install FreeBSD ports packages supplying additional Linux libraries.

```
linuxbox run native /path/to/linux/executable
linuxbox install native linux-steam-utils
linuxbox list
```

## Power, networking and disks

`sudo desktopctl sleep` requests the configured FreeBSD suspend mode via
`zzz(8)`. A passthrough ownership check protects an active profile. The kernel
continues to enforce device suspend/resume constraints. Before and after
suspend, `desktop_sleep` records hardware, network and kernel information in
root-accessible `/var/log/freebsd-desktop-sleep/{before,after}.log`. On resume
it asks a previously connected wireless interface to reassociate if WPA is
still disconnected. The desktop uses the existing Wi-Fi Manager application
and the native `bluetooth-config` pairing utility. The Bluetooth Devices
menu item opens the pairing utility in a terminal.

`sudo desktopctl hibernate` uses the supported firmware hibernate state
(S4BIOS) when present. Software suspend-to-disk (S4OS) requires a kernel and
loader implementation as described in TODO.md.

Disk Manager reads GEOM's XML topology without requiring administrator access.
It shows partition sizes, types and free extents. It supports creating an empty
GPT table, adding aligned partitions, growing an existing partition into
adjacent free space, deleting partitions and removing an empty table. It can
format compatible partitions as UFS or FAT32 and expand an existing UFS
filesystem using native FreeBSD tools. Changes
require a password-authenticated sudo operation and explicit confirmation of
the selected disk. The privileged process revalidates the disk identity and
layout after authentication. Active providers, corrupt tables and pending
GEOM edits are excluded from modification. Other filesystem formats, shrinking
and partition movement remain in the project checklist.

## References

- [FreeBSD Handbook, desktop environments](https://docs.freebsd.org/en/books/handbook/desktop/)
- [Graphics drivers and firmware](https://docs.freebsd.org/en/books/handbook/x11/)
- [Linux binary compatibility](https://docs.freebsd.org/en/books/handbook/linuxemu/)
- [Linux jails](https://docs.freebsd.org/en/books/handbook/jails/#linux-jails)
- [Ports and packages](https://docs.freebsd.org/en/books/handbook/ports/)
- [PipeWire OSS plugin](https://cgit.freebsd.org/ports/tree/audio/pipewire-spa-oss-ng/Makefile)
- [PipeWire runtime settings](https://docs.pipewire.org/page_man_pipewire_1.html)
- [Linux Steam utilities](https://cgit.freebsd.org/ports/tree/games/linux-steam-utils/Makefile)
