Desktop VM profiles
===================

vmprofile.sh runs a prepared UEFI bhyve VM, temporarily binds selected PCI
functions to ppt, optionally resets dedicated PCIe links and returns the
devices to their original FreeBSD drivers when the VM exits.  It can also
start existing jails and take ZFS snapshots before a profile starts.

Hardware setup
--------------

Use an amd64 FreeBSD host with hardware virtualization and an enabled IOMMU
(VT-d or AMD-Vi).  Keep a host display adapter and host keyboard/mouse path
available while the guest owns its GPU and USB controller.  A whole dedicated
USB controller gives the guest its own USB driver and endpoints, including
the device-specific protocols used by VR headsets, force-feedback devices,
and audio equipment.  Choose devices and PCIe links that can be independently
assigned on your motherboard.  Keep host boot/storage and networking devices
outside the profile.

Load vmm(4), for example with vmm_load="YES" in /boot/loader.conf.  Identify the
PCI addresses and existing driver names with pciconf -l.  For an idle ppt
device, sysctl dev.ppt.N.vm reports an empty value; an assigned device reports
its owning VM.  dev.ppt.N.available indicates whether the device is ready for
assignment.  A GPU can have additional audio or USB PCI functions, which
should be included when assigning its entire PCIe link.  Use devinfo -p with
the PCI selector to inspect the upstream bus.  The PCI addresses in the sample
files are examples and must be adapted to your hardware.

Configuration and usage
-----------------------

Install the Linux guest in a bhyve VM that boots using UEFI.  Provide its own
writable copy of the firmware variable file, virtual disk, network backend,
and any ROM required by the GPU firmware.  Adapt gaming.conf and gaming.profile
to that VM.  The guest PCI slot is independent of the host bus/slot/function.
The profile uses explicit host PCI selectors so ppt driver unit renumbering
during a device switch cannot select the wrong hardware.

Store profiles, their bhyve configuration files, and any hook executables in
administrator-controlled locations.  For example, copy vmprofile.sh to
/usr/local/sbin/vmprofile with executable permissions and gaming.profile to
/etc/bhyve/gaming.profile.  The profile format has one key=value entry per
line, with comments beginning with #.  The repeated settings device, reset,
snapshot and jail name individual resources.  A device value specifies a
canonical PCI selector followed by the driver to restore, or ppt for an
already reserved device.  The optional prepare and restore values name
executables that release host device users, switch the monitor, or restore
the desktop.  A restore executable should be safe to retry.

The optional host_cores setting selects whole physical CPU groups using the
host's scheduling topology, maps each guest core's virtual threads to hardware
siblings and leaves the specified number of physical cores outside the guest
vCPU placement.  The normal host scheduler may still schedule other work on
the selected CPUs.  Omit host_cores to configure vcpu.N.cpuset manually.
The sample configuration also requests 4 GiB of host memory headroom and uses
modern VirtIO block with eight request queues.  memory.host_reserve checks
free, inactive and evictable ZFS ARC memory at guest startup, helping reject a
VM allocation that would cause memory pressure.  Cooperating root launches
serialize this check and their memory setup, including wiring for passthrough
guests.  The kernel manages subsequent reclaim and concurrent workloads.
Use fewer I/O queues/threads or sequential=true for rotational storage.

These commands check the configuration and launch the guest as root.

    /usr/local/sbin/vmprofile check /etc/bhyve/gaming.profile
    /usr/local/sbin/vmprofile run /etc/bhyve/gaming.profile

A desktop shortcut can invoke the run command for a specific trusted profile.
Shut the guest down using its operating system.  The runner takes ownership
of the devices for the duration of the guest, including guest reboots.  It
uses bhyve monitor mode to destroy the VM context when it exits.  Use status
to inspect the active profile.  If a crash or failed hardware operation
interrupts restoration, run recover after the VM has shut down.

    /usr/local/sbin/vmprofile status
    /usr/local/sbin/vmprofile recover

A persistent recovery record under /var/run/bhyve-profile identifies devices,
their original drivers, and resources started by the profile.  Profiles
that change shared hardware, start jails, or invoke host hooks retain the
exclusive shared-resource lock.  Other profiles have independent per-VM
locks and journals, so a development VM can run alongside a gaming VM.
Use development.conf and development.profile as a starting point for Fedora
or Debian.  Give each VM its own disk, writable firmware variables, network
endpoint and console port.  A VM with PCI passthrough always uses wired
memory.  Other profiles honor their configuration's memory.wired setting.
Any listed jail that was already running remains running after the profile
ends.  Recover a specific guest journal using its VM name.

    /usr/local/sbin/vmprofile recover fedora

Device reset and input
----------------------

The reset entry names a representative function of a dedicated downstream PCIe
bus.  Before a link reset all functions on that bus must be in the profile
and attached to idle ppt drivers.  The updated ppt driver suspends each
function while keeping DMA isolated during devctl reset.  The runner checks
that the expected devices return, and repeats this on guest reboot and before
restoring host drivers.  This is useful for graphics cards without a reliable
function-level reset.  A reset failure retains the recovery record and the
affected devices stay under PPT control until recovery succeeds.
Whether a particular GPU and its host driver can be detached, reset, and
reattached repeatedly depends on the hardware and driver.  A separate host
display adapter also permits continued use of the desktop during guest gaming.

For a single host-attached standard gamepad, mouse, keyboard or joystick, use
the virtio-input device with the corresponding /dev/input/eventX node.  The
host evdev device is exclusively grabbed while the VM runs.  A modern Linux
virtio-input driver can receive complete input reports and the device's
absolute axis limits, with notification when each report is delivered.
The backend can retain a complete report until the guest provides buffers;
host evdev overruns or reports larger than the guest queue can still lose
input.  Raw USB features, proprietary feedback protocols and headset data
require the guest to own the USB controller (or another raw USB solution).
An unplugged host evdev device can be used again after restarting the
profile with the current device path.  Choose the guest's headset runtime
according to the headset and OS support.

FreeBSD jails share the host kernel.  Use Linux userlands in jails for software
supported by the Linux ABI compatibility layer.  Use a bhyve VM for CachyOS
gaming, Fedora development and workloads requiring the Linux kernel or its
physical GPU drivers.  The GPU remains available to one driver/VM at a time;
the normal display output from that GPU is available directly at the monitor.

Snapshots and hardware verification
-----------------------------------

Each snapshot entry names a dataset to snapshot before the guest and any
profile-owned jails start.  Keep the guest disk and UEFI variables within the
selected datasets.  Snapshots of other running workloads are storage-level
snapshots.  Stopping a profile leaves the snapshots available for deliberate
rollback or cloning.  Use ZFS boot environments separately for host upgrades.

For a gaming configuration, pin vCPUs to appropriate physical core and SMT
siblings based on the host's scheduler topology, reserve resources for the
host desktop, and use wired guest memory for passthrough.  Verify repeated
cold starts, guest reboots, guest shutdowns and VM crash recovery with the
actual GPU and controller.  Compare native and guest GPU frame-time
percentiles, USB report timing, audio, and headset functionality.  Repeat
the checks for the Linux guests and driver versions you plan to use.
