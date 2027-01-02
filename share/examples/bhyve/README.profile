Desktop VM profiles
===================

These examples are for the workstation fork. Start with a stopped,
installed guest and keep the host display and management link available.
Review every PCI address, USB identity, storage path and CPU set before
using a sample. The addresses refer to the example system only.

On the companion manager, run `vm desktop features -T` to inspect the
running kernel and userland. Capabilities describe available interfaces.
For hardware and latency qualification see the source tree's
tools/regression/bsdinstall/VALIDATION.md and
usr.sbin/bsdinstall/desktop/PERFORMANCE.md.

vmprofile.sh runs a prepared UEFI bhyve VM, temporarily binds selected PCI
functions to ppt, optionally resets dedicated PCIe links and returns the
devices to their original FreeBSD drivers when the VM exits.  It can also
start existing jails and take ZFS snapshots before a profile starts.
The desktop VM Center application discovers these profiles, offers
authenticated lifecycle operations, and connects to their managed console
or accelerated guest display.

File-backed disks and profile resource ownership
------------------------------------------------

Regular backing files acquire a nonblocking shared read lock or an exclusive
write lock when opened by bhyve. Manual bhyve launches can set
file_lock=false for administrator-configured
shared writable file storage. Managed profiles reserve writable paths.
Optical media is opened read-only so installation ISOs can be shared.
Writable UEFI variable files are exclusively locked for the VM lifetime.
The profile registry additionally checks canonical paths, inode identities
and network endpoints before publishing ownership. Each running profile keeps
its reservations until VM and device recovery complete.

The companion vm-bhyve manager cooperates with this registry. It records
guest identity and canonical storage/network reservations under
/var/run/bhyve-profile while holding the same lock. Use the current versions
of both projects for concurrent operation. The read-only command
`vmprofile resources expanded-bhyve-config` emits tab-separated access modes
and resource identities from a validated bhyve configuration. The manager
also uses `ppt-recover` under the registry lock when an idle, reserved PCI
function needs dedicated-link recovery. Both managers preserve ownership on
failure and participate in the desktop sleep/restart transaction.

Managed individual USB assignments use a plug-generation journal. The
manager verifies each retained claim with `vmusb verify` before a subsequent
guest launch, preserving the original interface and driver state across
reboots. Separate emulated xHCI PCI functions can carry the tablet and
groups of host USB devices concurrently.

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
siblings and reserves the specified number of physical cores outside the guest
vCPU placement. It avoids single-CPU vCPU pins in existing profile journals.
The selected host CPUs become the default io.cpuset for bhyve's event loop and
device workers. An explicit io.cpuset overrides that selection. The normal
host scheduler may schedule other work on guest CPUs. Omit host_cores to
configure vcpu.N.cpuset manually.

Pinning vCPUs alone can leave guest RAM on a different NUMA node if an
I/O thread touches it first. In Adamantium, Shaun Ollivierre added a
locality preference to the guest RAM object itself. See local_mem_affinity()
in usr.sbin/bhyve/bhyverun.c for the CPU and memory policy checks.

On a multi-domain host, host_cores prefers the domain with the most
estimated memory headroom among those with enough eligible physical cores.
The estimate uses free and inactive pages above the domain's free target.
When a complete placement fits, memory.numa_local=true asks bhyve to
prefer that domain for guest RAM. The kernel may use another domain under
pressure. Explicit domains.* settings or memory.numa_local=false retain
the original CPU order. Missing topology counters and older bhyve versions
also retain that order. Use check to see the proposed CPU assignments.

The sample configuration also requests 4 GiB of host memory headroom and uses
modern VirtIO block with eight request queues.  memory.host_reserve checks
free, inactive and evictable ZFS ARC memory at guest startup, helping reject a
VM allocation that would cause memory pressure.  Cooperating root launches
serialize this check and their memory setup, including wiring for passthrough
guests.  The kernel manages subsequent reclaim and concurrent workloads.
Use fewer I/O queues/threads or sequential=true for rotational storage.
The gaming and development examples also use modern VirtIO networking.
Set batch_size to tune the packet budget for each RX and TX processing pass.
For tap backends, rx_direct=true uses FIONREAD and readv to place incoming
frames directly in guest buffers. Compare this with the default bounce buffer
path under the actual packet sizes and latency requirements.
To test multiple flows, add pci.0.4.0.queues=2 (modern transport, 1 to 16
pairs). Linux can change the active count with ethtool -L eth0 combined 2
and inspect the RSS table with ethtool -x eth0. Substitute the guest's
interface name. With several active RX queues, TAP buffers incoming frames
for steering. Each TX queue has a worker, but TAP shares a descriptor.
Multiqueue VALE and netmap open one descriptor and one receive worker per
pair and require matching RX and TX ring counts. Guest RSS can still direct
several rings to one queue. Compare tail latency and host CPU load before
changing defaults.

These commands check the configuration and launch the guest as root.

    /usr/local/sbin/vmprofile check /etc/bhyve/gaming.profile
    /usr/local/sbin/vmprofile run /etc/bhyve/gaming.profile

A desktop shortcut can invoke the run command for a specific trusted profile.
Shut the guest down using its operating system, or request a stop through the
runner.  The runner takes ownership of the devices for the duration of the
guest, including guest reboots.  It uses bhyve monitor mode to destroy the VM
context when it exits.  Use status to inspect the active profile.  If a
crash or failed hardware operation interrupts restoration, run recover after
the VM has shut down.

    /usr/local/sbin/vmprofile status
    /usr/local/sbin/vmprofile recover
    /usr/local/sbin/vmprofile stop /etc/bhyve/gaming.profile
    /usr/local/sbin/vmprofile stop fedora graceful
    /usr/local/sbin/vmprofile stop gamebox force

The stop command accepts a profile file or a bare VM name and defaults to
graceful.  A graceful stop asks an active runner to stop the guest: the
runner notices the stop request at the next loop boundary and sends SIGTERM
to a running bhyve process.  When a bhyve process exists without a live
runner, the command sends SIGTERM to that process.  A force stop uses
bhyvectl to force power off and destroy a remaining VM context and falls back
to the normal stop for a dead runner.  The command waits briefly when
another operation holds the guest lock and reports that the VM is busy.  If
a recovery journal remains after the guest stops, the command reports that
recovery is required; run recover before starting the guest again.  The
desktop vm-bhyve manager also provides `vm desktop stop <guest>
[graceful|force]`, which uses the guest agent or an ACPI power event for a
graceful stop.

A recovery record under /var/run/bhyve-profile/guests/VM/active identifies
devices, their original drivers, and resources started by the profile.
Each guest has an independent lock and journal. A short registry lock
serializes checks and journal publication. Profiles with disjoint PCI devices
and jails can run simultaneously, including a gaming and communications VM.
Profiles using arbitrary host hooks retain exclusive access to shared
resources. Recovery also recognizes journals from previous versions in
/var/run/bhyve-profile/active.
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
The runner also selects an NVIDIA display adapter's conventional downstream
bridge automatically when every function on its bus belongs to the profile.
NVIDIA bridges prefer Secondary Bus Reset, with link reset as a fallback.
Each attempt requires matching PCI configuration IDs and verified DMA
quiescence. The runner permits up to three attempts per NVIDIA link. The
bridge exposes dev.pcib.N.reset_count, reset_failures, reset_method and
reset_error. PPT exposes dev.ppt.N.needs_bus_reset and reset_error. A failed
IOMMU removal prevents subsequent ownership until the host is recovered.
Whether a particular GPU and its host driver can be detached, reset, and
reattached repeatedly depends on the hardware and driver.  A separate host
display adapter also permits continued use of the desktop during guest gaming.

For a device with a Resizable BAR, bhyve reports the physical allocation and
the currently supported size through a sanitized PCIe extended capability.
Enable Above 4G Decoding and Resizable BAR in the firmware when available.
Check the guest's PCI BAR resources using lspci -vv and the NVIDIA driver's
GPU information. The host allocation determines the aperture size.

The optional profile setting irq_cpu takes a PCI selector and a host CPU
number. For example, irq_cpu=pci0:2:0:0 0 steers the GPU's MSI/MSI-X interrupts
to host CPU 0 during the guest session. The previous PPT interrupt affinity
is recorded and restored. A CPU value of -1 selects automatic interrupt
routing. Binding support depends on the host interrupt controller.

An explicitly selected prefetchable display-device BAR can use write-combining
instead of the default uncached host MMIO mapping. Inspect the actual GPU
BARs and the eligible mask using pciconf -lb and dev.ppt.N.wc_supported.
For example, if BAR1 is the framebuffer aperture and bit 1 is eligible:

    wc_bars=pci0:2:0:0 2

This is a decimal mask of BAR indices 0 to 5. The profile journals the old
mask and restores it on shutdown or recovery. The kernel also exposes
dev.ppt.N.wc_bars (idle-only policy) and dev.ppt.N.wc_active (mapped mask).
The policy requires a complete prefetchable GPU memory BAR and excludes BARs
containing MSI-X tables or pending-bit arrays. The effective cache type also
depends on the guest driver's PAT choice and the VMM's hardware support.
Validate GPU initialization, read/write throughput and repeated guest resets
before enabling it for a daily gaming profile. Zero selects the default.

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

Managed consoles and guest agent
--------------------------------

Profiles may contain console=managed and agent=managed. For the console,
retain one fbuf device in the VM configuration and omit its password. The
runner replaces the RFB endpoint with a UNIX domain socket, selects mode
0660 and defaults the maximum update frequency to 60 Hz. Set the fbuf
fps option to another value from 10 through 120 if needed. The profile
creates /var/run/bhyve-view/<vm>/console.sock and publishes readable state
for administrator-group users. Bhyve monitor mode removes its socket
endpoints by identity when the VM exits or reboots. The profile journal
removes any remaining managed endpoints during recovery.

agent=managed adds a modern virtio-console PCI device in the first unused
slot from 8 through 28 on bus 0. If a virtio-console device already has a
port named org.qemu.guest_agent.0, the runner keeps that port and rewrites
its path to the root-only managed agent.sock. For an explicit fixed slot:

    pci.0.8.0.device=virtio-console
    pci.0.8.0.modern=true
    pci.0.8.0.port.1.name=org.qemu.guest_agent.0
    pci.0.8.0.port.1.path=/var/run/bhyve-view/fedora/agent.sock

Install the qemu-guest-agent package in the guest and start its service.
The desktop guest-agent client synchronizes the serial channel and supports
bounded guest ping, information, shutdown and reboot operations. It uses
a per-guest lock and the guest's own shutdown mechanism. For example:

    sudo desktopctl vm-agent fedora info
    sudo desktopctl vm-agent fedora shutdown

VM Center runs as the desktop user; privileged lifecycle actions use the
typed PolicyKit helper. Its native console handles raw and zlib
rectangles, automatic resizing, keyboard and mouse input, fullscreen mode,
and reconnects after a guest reboot. The viewer supports one connection per
emulated console. Use vmcenter gaming to select the gaming profile, or
vmcenter --start gaming to start it when stopped. For the other profiles,
vmcenter lists configured and active VMs.

Accelerated display for a GPU guest
----------------------------------

The gaming profile can leave out the emulated framebuffer and use the
physical GPU output. For a streamed remote desktop, set:

    agent=managed
    stream_host=192.168.50.10
    stream_app=Desktop

Configure the guest and host on a private Ethernet segment. For example, if
tap0 is the guest's management NIC and the subnet is available:

    sudo desktop-net create bridge0 tap0
    sudo ifconfig bridge0 inet 192.168.50.1/24

Assign 192.168.50.10/24 to the guest's VirtIO management interface. Its
Internet path can be supplied by an independent NIC, configured routing/NAT
or the radio gateway described below. Keep the management stream on the
direct private path.

Install Sunshine in the GPU guest with the encoder appropriate to its
NVIDIA or AMD/Intel driver. Use the guest desktop user's Sunshine service
and complete its initial setup. VM Center launches the native Moonlight
client for pairing and streaming; specify the guest address and its exported
application. The stream can request up to 4K, 240 Hz, HDR, 4:4:4 color and
hardware decoding. These settings are negotiated subject to the host and
guest hardware, drivers, display modes and network throughput. Moonlight's
performance overlay reports the actual video path. The physical GPU outputs
and directly assigned USB controller provide the latency reference for gaming
and VR. For simultaneous host desktop access and GPU streaming, the host
needs its own usable display adapter.

Moonlight port: https://www.freshports.org/games/moonlight-qt/
Sunshine setup: https://docs.lizardbyte.dev/projects/sunshine/latest/md_docs_2getting__started.html

VirtIO GPU display and VirGL
--------------------------

For a development or administration VM, the modern VirtIO GPU device
provides a single Linux-compatible 2D scanout with a host-local display.
Choose an unused PCI slot, retaining the fbuf console and its input device:

    pci.0.12.0.device=virtio-gpu
    pci.0.12.0.width=1920
    pci.0.12.0.height=1080
    pci.0.12.0.size=64M
    pci.0.12.0.resource_memory=256M
    pci.0.12.0.fps=120

The size is a power of two between 1M and 512M. Resource memory ranges
from 16M to 1G. The preferred resolution can be up to 3840x2160 if the
two-slot scanout region and resource pool have sufficient capacity. The fps
setting limits publication to 1 through 240 frames per second. A frame is
published only when the scanout or cursor changes. Guest 2D resources and
backing lists share the bounded pool. The region, pool and separate scanout
image are populated before bhyve releases memory admission.

Add these settings to the existing profile:

    console=managed
    shared_view=managed
    shared_source=gpu

The profile enables the GPU viewer and publishes its region length. VM Center
opens /dev/vmm.io/<vm>.gpu read-only with wheel access, follows the first valid
scanout in Auto mode, and retains the local console connection for keyboard
and tablet input, including after a guest resolution change. Auto returns
to the firmware display when the scanout is disabled or reset and follows
the next available GPU frame. Select the
VirtIO GPU output in the guest compositor if it uses another output initially.
The default renderer serves the 2D control and cursor queues. OpenGL
acceleration is available through the optional VirGL renderer. Install the
virglrenderer host package and select an available DRM render node. With the
same scanout settings, add these entries to the VM configuration:

    pci.0.12.0.renderer=virgl
    pci.0.12.0.rendernode=/dev/dri/renderD128

The renderer runs as an unprivileged helper with only the selected render
node, guest memory mappings, bounded command staging and scanout descriptors.
The helper negotiates VirGL capsets and supports explicit context creation,
3D resources, coherent backing transfers and real completion fences. GPU
resources use the configured budget and are allocated on demand. The latest
complete rendered image is published for VM Center. Verify the guest renderer
using glxinfo -B. Hardware acceleration depends on the host DRM/EGL driver.

Experimental Venus Vulkan rendering adds a 64-bit host-visible PCI aperture
and imports shared renderer buffers into the VMM's guest physical address
space. Install a Venus-enabled virglrenderer with its render server and a
compatible host Vulkan driver. The monitor supports directly mappable
DMA-BUF and shared-memory exports, as well as mapping the VM object of a
renderer-owned host-visible Vulkan allocation on kernels with
`hw.vmm.remote_user_mem=1`. Configure the accelerated virtual display as follows.

    pci.0.12.0.renderer=venus
    pci.0.12.0.rendernode=/dev/dri/renderD128
    pci.0.12.0.host_visible=4G
    pci.0.12.0.resource_memory=2G

The sparse aperture consumes address space. The resource budget is included in
memory admission. Each mapping has independent range and descriptor validation,
and the monitor removes mappings before resource release, renderer reset or
BAR relocation. The isolated renderer supports guest blobs and linear blob
scanout, and retires bounded asynchronous submissions on their requested
Venus context fence timelines. Install the
Linux guest's Mesa Venus Vulkan ICD (`vulkan-virtio` on CachyOS) and validate
`vulkaninfo --summary` or `vmaccept guest --os cachyos --gpu venus --output -`.
The Vulkan transfer and shared scanout regression has passed on an RTX 3070
with its native Linux driver. Full Linux guest execution on a FreeBSD host,
opaque external-memory import on its Vulkan driver and efficient GPU-only
scanout remain to be validated. Use the dedicated PCI GPU for competitive
gaming, VR and direct GPU compute.

Venus host requirements: https://docs.mesa3d.org/drivers/venus.html

Specification: https://docs.oasis-open.org/virtio/virtio/v1.3/virtio-v1.3.html

IVSHMEM-compatible shared memory
--------------------------------

An optional ivshmem device exports one private host/guest memory region
without network transport or per-access MMIO emulation on a successfully
mapped BAR. Use an unused PCI slot:

    pci.0.10.0.device=ivshmem
    pci.0.10.0.size=128M

The size must be a power of two from 1 MiB through 512 MiB (default 64 MiB).
The region is included in host memory admission, populated before other
cooperating launches pass admission, and cleared at each guest boot.
Bhyve presents PCI 1af4:1110 revision 1 with a 256-byte register BAR and
a prefetchable 64-bit memory BAR at BAR2. Guest firmware may relocate or
disable that BAR. The host device is /dev/vmm.io/<vm>.ivshmem, owned by the
VM owner with mode 0600. On Linux, identify the guest PCI function using
lspci -d 1af4:1110 and use its resource2 mapping with appropriate permissions.
An application can mmap the named host device and guest BAR with the
configured length and a shared, synchronized buffer protocol.

The device implements the plain, polling-style IVSHMEM memory interface.
The memory is VM-private device RAM, with a host mapping for an authorized
process. To view the GPU-accelerated Linux desktop through VM Center, select
a region such as 128M and add to the profile:

    shared_view=managed
    shared_source=ivshmem

The default shared_source=auto selects virtio-gpu when configured, otherwise
ivshmem. The runner enables ivshmem.viewer when IVSHMEM is selected and
publishes the actual region length.
The device node is readable by wheel and writable by root. The guest
producer and viewer implement a versioned two-slot BGRA frame protocol with
ordered publication and sequence validation. The viewer skips stale frames
and displays the most recent complete image. GPU DMA into the region,
peer interrupts, cross-VM servers and live checkpoints with external writers
require additional engineering.

Copy vmframe.c, vmframe.h and vmframe-capture.py from this examples directory
into the Linux guest and build the publisher:

    cc -O2 -std=c11 vmframe.c -o vmframe
    lspci -nn -d 1af4:1110

Locate BAR2 at /sys/bus/pci/devices/<guest-BDF>/resource2. Prefer resource2_wc
when the guest exposes the write-combining mapping. Give only the desktop
capture user write access to that specific BAR. Run the producer in the
guest desktop session. On a ScreenCast-capable desktop install Python
GObject, GStreamer, its video/app bindings and PipeWire plugin, and run:

    python3 vmframe-capture.py "$BAR" 128 2560 1440 --fps 120 --publisher ./vmframe

Select the monitor in the portal dialog, then select Shared GPU display in
VM Center. For X11 an alternative capture pipeline is:

    ffmpeg -f x11grab -framerate 60 -video_size 1920x1080 -i "$DISPLAY" \
        -pix_fmt bgra -f rawvideo - | ./vmframe publish "$BAR" 128 1920 1080

This path preserves the guest GPU acceleration and avoids video compression
on the host/guest display connection. Capture readback, CPU copies, and Qt
presentation contribute to its latency. Use direct physical input devices
with the shared viewer. Sunshine/Moonlight provides integrated audio and
remote HID, while a direct GPU display is available for latency comparison.

Specification: https://www.qemu.org/docs/master/specs/ivshmem-spec.html

Independent USB devices
-----------------------

Use the hostusb xHCI backend to assign a selected HID, Bluetooth adapter,
or another suitable USB device without handing over the host controller.
For example, after finding a device with usbconfig:

    pci.0.8.0.device=xhci
    pci.0.8.0.slot.1.device=hostusb
    pci.0.8.0.slot.1.bus=1
    pci.0.8.0.slot.1.address=5
    pci.0.8.0.slot.1.vendor=0x1234
    pci.0.8.0.slot.1.product=0x5678
    #pci.0.8.0.slot.1.serial=actual-device-serial

Substitute the actual device identity. To follow an address change on the
same bus between launches, use .address=auto with an explicit .serial.
The managed profile uses vmusb resolve to find one device matching the
bus, vendor, product and serial before reserving its numeric address.
Missing and ambiguous identities fail preflight. Raw bhyve still needs a
numeric address. Reconnect during a running session requires a restart.

The managed profile reserves the
USB address, records its plug generation and original driver mask using
vmusb, records the original configuration and alternate settings, detaches
the selected device's interface drivers, and exclusively claims it in the
USB core. After shutdown or recovery the journal releases the claim and
restores the native configuration, alternate settings and drivers.
If the device disappears, the journal cannot
reattach a replacement device at the same address. For manual bhyve use,
release its native interface drivers before launch. A manually detached
device without the managed claim uses its fixed active configuration and
alternate setting zero.

The backend queues control, interrupt, bulk and isochronous transfers asynchronously
using native libusb. Guest buffers stay within xHCI ownership, and only
bounded private buffers are held by the physical transfer worker. Endpoint
stop/reset cancels pending physical submissions, and removal updates the
virtual port. Managed devices support SET_CONFIGURATION and SET_INTERFACE,
with endpoint cancellation and interface-local alternate-setting changes.
The USB 3 root ports report SuperSpeed and SuperSpeedPlus Gen2x1, Gen1x2
and Gen2x2 links according to the native device information.

The isochronous path queues up to two batches of 32 packets per endpoint,
publishes packet results in guest TD order, and honors event-ring backpressure.
The guest frame counter uses a monotonic 125 us microframe clock. For explicitly
scheduled frames, the worker submits with a bounded lead time and reports
late packets as missed service. Exact physical-controller clock alignment,
bulk streams, physical reset and identity-safe reenumeration need further
work. Camera, audio, controller and VR compatibility require hardware
testing. The complete PCI USB controller remains the preferred gaming/VR
assignment for all native device-driver features.

ZFS read working set
--------------------

Set cache_profile to a dedicated file next to a VM's ZFS-backed disk or
zvol. Bhyve records frequently read 1 MiB regions in a bounded 256 KiB
working-set table. Only offsets and counts are recorded. A shared mapping
persists the hints across guest shutdowns and the counters age on restart.

Install vmcache.py as /usr/local/sbin/vmcache or use the desktop installer.
With cache_warm=2G in a VM profile, the runner pre-reads the hottest regions
before the first guest boot. The tool checks that the backing store uses ZFS
primarycache=all, coordinates with bhyve's memory admission lock, subtracts
guest memory, any IVSHMEM and VirtIO GPU memory allocation and the host
reserve, and applies both a byte budget and a read
rate limit (512 MiB/s by default). The first run learns the working set.
Use vmcache status to inspect ARC size, hits, misses and estimated reclaimable
memory. A missing or invalid profile is skipped. ZFS remains responsible for
actual data caching, write durability and eviction.

Set latency_sensitive=yes to defer optional warming for other VMs while
this profile starts or runs. The gaming example enables it after its own
warm-up. A warmer already reading stops at its next 64 MiB check. A profile
that exits or loses its lock no longer defers warming.
The vm-bhyve Gaming workspace also defers warming while the manager reports
it active. A running warmer yields when the manager activates the workspace.

Wireless communications VM
--------------------------

radio.conf and radio.profile provide an example Linux gateway with its own
wireless PCI endpoint and modern VirtIO Ethernet. Use a Linux distribution
with the driver and firmware for the actual Wi-Fi 6/6E/7 or HaLow device.
A dedicated USB controller can carry Bluetooth adapters and mesh radios.
Use hardware that is independently assignable, and include all PCI functions
required by that controller. The Linux guest's network and Bluetooth stack
determine its protocol support.

On the FreeBSD host, create a private Ethernet segment for the radio guest
and gaming guest (configure the gaming VM to use tap101).

    sudo desktop-net create bridge100 tap100 tap101
    sudo vmprofile run /etc/bhyve/radio.profile

Inside the Linux radio VM, connect the physical wireless adapter to the
desired network. Select the private VirtIO Ethernet interface using
ip link, then run radio-gateway-setup.sh as root with that interface name.
The script configures a NetworkManager shared IPv4 connection with address
192.168.219.1 and provides DHCP and routing to the private tap network.
The CachyOS guest can use DHCP on tap101 and send its traffic through the
radio guest. The FreeBSD host can also route through 192.168.219.1 when
configured as its gateway. If NetworkManager supports an explicit DHCP range,
the script reserves addresses below .10 and above .200. In that case assign
192.168.219.2/24 to bridge100 when a host address on this link is wanted.
With an automatic DHCP range, use DHCP for the connected clients. Inspect
the current routes and DNS settings before selecting the gateway.
The host's independent wired or native wireless
connection can also be used alongside the private segment.

The host-side bridge is created without external physical interfaces. This
works with normal three-address wireless stations because routing and NAT
occur inside the Linux gateway. Modern wireless standard negotiation can be
inspected there using iw dev and iw phy. HaLow devices such as Morse Micro
chipsets may require the vendor's current driver, firmware and regulatory
configuration. Use Linux Bluetooth tools for BLE pairing and GATT clients
that require BlueZ. The gateway can run concurrently with GPU passthrough
when its PCI and USB hardware is independent of the gaming VM.
NetworkManager shared IPv4 behavior is documented at
https://networkmanager.dev/docs/api/latest/settings-ipv4.html.

CachyOS and performance validation
---------------------------------

Install the NVIDIA driver matching the CachyOS guest kernel. Copy
cachyos-guest-setup.sh and cachyos-game.sh into the same guest directory.
Run sudo sh cachyos-guest-setup.sh there to install Adamantium's guest
launcher, the CachyOS gaming packages, Vulkan and measurement tools, the
guest agent and Sunshine when available. Keep the guest on a complete
distribution upgrade cadence. Use direct GPU output or the accelerated
GPU stream for gaming.

Run adamantium-game check as the guest desktop user to see the available
tools, NTSync device access, package versions and active Vulkan driver.
Use adamantium-game check --require-steam --require-gpu --require-proton
to require a Steam launcher, both Vulkan loaders, a GPU, UMU and Proton
with bundled Wine. Add --require-wine for standalone Wine. Check the
game itself on the intended GPU before relying on those results.

To render at 1080p and present at 4K with a 120 Hz target, put this command
in a Steam game's launch options.

    adamantium-game --fps 120 --render-height 1080 --output-height 2160 -- %command%

Add --performance for the CachyOS performance power profile for that
session when supported. All launch options are per game. For a non-Steam
Windows application, use the game's UMU ID and the installed Proton-CachyOS
SLR runner. --proton can select another installed Proton directory, and
WINEPREFIX can select an existing prefix. The default prefix is private
to the game under $XDG_DATA_HOME/adamantium/games (or ~/.local/share).

    adamantium-game --umu umu-0 -- /path/to/game.exe

Use the game's ID in place of umu-0 when the title is in the UMU database.
For umu-0, the path to the executable determines the default prefix.
For Windows games with anti-cheat, check the publisher's Proton support.

Add --benchmark 30 to capture up to 30 seconds in a private directory
under $XDG_STATE_HOME/adamantium/benchmarks (or ~/.local/state). The
launcher prints the path. Use the raw CSV with vmbench. Use the same tool
on both systems because MangoApp samples the Gamescope compositor and
MangoHud samples the application.

    adamantium-game --benchmark 30 -- /path/to/linux/game

Compare the same game and driver settings on native Linux and bhyve using
MangoHud frame-time logging. Collect the median, 95th, 99th and 99.9th
percentiles and sustained FPS. Use lspci -vv, nvidia-smi, vulkaninfo --summary,
lsusb -t and lscpu to verify actual PCI BAR allocation, graphics driver,
USB controller and CPU topology. Use fio with a dedicated test file and
iperf3 against a known peer for storage and network testing. Measure cold
and repeated game launches with cache warming enabled and disabled. Observe
ZFS ARC pressure, host responsiveness and interrupts on the host with
vmcache status, zpool iostat and vmstat -i.

Use vmbench.py to keep comparable records of native and VM runs. Both
records use the same workload and settings identifiers, with MangoHud
frame-time CSV, latency_us CSV, fio JSON, iperf3 JSON or a vmframe probe:

    python3 vmbench.py record --target native --workload game-test \
        --settings '1440p 120Hz same driver and game build' \
        --frametimes native.csv --output native.json
    python3 vmbench.py record --target guest --workload game-test \
        --settings '1440p 120Hz same driver and game build' \
        --frametimes guest.csv --output guest.json
    python3 vmbench.py compare native.json guest.json

Capture evdev report intervals on native Linux and in a Linux guest while
continuously moving the same physical controller under the same workload.

    python3 vmbench.py hid /dev/input/event4 --seconds 30 --output hid.json

Attach the corresponding capture to each record using --hid hid.json.
Kernel report time and userspace arrival time are measured independently,
the evdev hardware identity is recorded, and SYN_DROPPED events are counted.
This measures report cadence and scheduling.
For end-to-end input-to-photon latency supply samples from an external
instrument using --latency. For VR, install the OpenVR Python binding inside
the active SteamVR session and start the target VR application. Capture the
compositor counters for a fixed period.

    python3 vmbench.py vr --seconds 30 --output vr.json

Attach the capture with --vr vr.json on both native and guest records. The
capture verifies the active scene PID, records the headset model and serial,
refresh rate, presented, dropped and reprojected frames, and rejects a scene
change or reset during the measurement. The matrix compares the same headset
and refresh rate. External compositor counts remain supported by record and
compare, with the headset and capture provenance required for the matrix.

The same vmframe executable measures scheduled and actual round-trip
latency with a single clock. Stop capture before using the probe region.
For a guest probe, run the guest responder, then the root host requester:

    # Linux guest (same region size as the profile)
    ./vmframe pong "$BAR" 128
    # FreeBSD host
    sudo vmframe ping /dev/vmm.io/cachyos.ivshmem 128 30 1000 > guest-probe.json

For a native reference on the same bare-metal Linux system create a scratch
128 MiB file with truncate, run pong on that file and run ping against the
same file from another process. Pin each process to matching physical cores
when comparing CPU-placement settings. The probe counts missed deadlines
and records p50, p95, p99, p99.9, p99.99 and maximum scheduled and request-to-response
latencies. It measures shared-memory IPC and scheduling, while an external
input-to-photon test measures the complete display and device chain.

Periodic timer wake-up
----------------------

Build vmwake.c in the native OS and again in the guest. Run as a regular
user. It inherits the caller's scheduling policy and affinity. The arguments
are the number of scheduled samples and period in microseconds. For example,
on native Linux pick an allowed CPU and run 100,000 samples at 1 ms.

    cc -O2 -std=c11 vmwake.c -o vmwake
    taskset -c 5 ./vmwake 100000 1000 > native-raw.json
    python3 vmbench.py record --target native --workload periodic-wake \
        --settings '1ms pinned idle' --wakeup native-raw.json --output wake-native.json

In the Linux guest select the vCPU corresponding to the intended physical
core. The example uses vCPU 1. Save the host mapping and the condition of
the SMT sibling alongside the raw results. Record on the system that ran
each measurement so the inventory reflects the correct OS.

    cc -O2 -std=c11 vmwake.c -o vmwake
    taskset -c 1 ./vmwake 100000 1000 > guest-raw.json
    python3 vmbench.py record --target guest --workload periodic-wake \
        --settings '1ms pinned idle' --wakeup guest-raw.json --output wake-guest.json

Copy both records to the analysis machine and compare them.

    python3 vmbench.py compare wake-native.json wake-guest.json

To inspect a raw file without collecting any machine inventory, run
`python3 vmbench.py wakeup guest-raw.json`. The `--serial` option reads a
Linux smoke log produced with `BHYVE_WAKEUP=1`.

On FreeBSD use `cpuset -l 5 ./vmwake 100000 1000` for a host reference.
A delay of at least one whole period counts as a miss. If a wake covers
several deadlines, each elapsed slot records its delay to that same wake.
The raw delays are nanoseconds. The `wakeup_us` summary uses microseconds
and nearest-rank percentiles. `p9999` means p99.99. A 10,000-slot capture
leaves just one observation above that rank. Use longer repeated tests
to estimate tails and inspect the maximum even when the percentiles pass.

Host sleep and workspace recovery
---------------------------------

With the desktop installation, sudo desktopctl sleep --guests verifies
the agents for all running profiles, gracefully shuts them down, waits for
the ownership journals to retire, and guards the registry while the host
is sleeping. After wake the service restarts the recorded profiles.
sleep-status and sleep-recover expose and retry an interrupted transaction.
The durable journal in /var/db/freebsd-desktop survives an unexpected cold
boot. Explicit sleep-recover restores the recorded workspace after checking
the boot identity and existing managed instances. The command wake-report
lists devices still suspended after the kernel resumes. Wake-recover retries
eligible devices from the pre-sleep inventory and pending radio recovery.
The same workflow is used with hibernate when the configured kernel sleep
type is supported. `desktopctl hibernate-storage` reports the experimental
software hibernation partition and its required capacity. The EFI image
restore path, one-shot partition UUID and image digest selection, and the
partition lease are implemented. Full software hibernation still requires
the reserved polled disk writer, coordinated device and DMA quiescence,
kernel arming of the EFI request after capture and physical recovery testing.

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

Guest compatibility and repeated crash testing
----------------------------------------------

Use vmaccept.py inside each prepared guest. Python 3, the appropriate PCI/USB
inventory utilities and GPU tools are required for the checks selected. For
example, after booting CachyOS with the NVIDIA card:

    python3 vmaccept.py guest --os cachyos --environment bhyve --gpu nvidia \
        --gpu-frames 120 --pci 10de:2488 --usb 054c:0ce6 --peer 192.168.50.1 \
        --output guest.json

Use the actual hardware IDs and reachable peer from the test environment.
The checker verifies OS identity, guest disk read/write integrity, optional
device presence, GPU driver/renderer and peer connectivity. It records the
CPU, disk, PCI, USB, Vulkan, hypervisor and network inventory available in that
guest. The optional Vulkan frame test selects the matching NVIDIA, AMD or Venus
device and runs vkcube in the graphical session. The native Linux baseline
can use --environment bare-metal with the same device and peer requirements.
Select fedora, debian, windows or openbsd for the other guests. The Windows
check targets Windows 11 and uses PowerShell PCI/USB inventory. Optional
VirGL checks require glxinfo in the guest desktop session.

Qualifying a passed-through GPU
------------------------------

Start with a disposable guest, a working recovery console and a single
display controller to test. Record the FreeBSD build, motherboard firmware,
GPU model and PCI IDs, guest build and driver version. On the host, inspect
the display function using pciconf -lv and its interrupt capabilities with
pciconf -lc. Use the display ID in --pci, even if you also pass the audio
function. A vendor and device ID identifies a model. It cannot distinguish
two cards of the same model.

Run these examples in the logged-in guest desktop with Python, vulkaninfo
and vkcube on PATH. NVIDIA also requires nvidia-smi. Change the PCI IDs and
peer to match your lab. For Windows 11 with NVIDIA, use PowerShell.

    python .\vmaccept.py guest --os windows --environment bhyve `
        --gpu nvidia --pci 10de:2488 --gpu-frames 120 `
        --peer 192.168.50.1 --output windows-nvidia.json

For AMD on Windows, substitute --gpu amd --pci 1002:73bf and a new output
filename. For AMD on Linux, install lspci and test the amdgpu driver.

    python3 vmaccept.py guest --os fedora --environment bhyve --gpu amd \
        --pci 1002:73bf --gpu-frames 120 --peer 192.168.50.1 \
        --output fedora-amd.json

When a check fails, read checks and inventory in the guest JSON.

* A missing pci_ check points to enumeration or an incorrect device ID.
* On Windows, inspect inventory.display for the matching PNPDeviceID,
  AdapterCompatibility, DriverVersion, Status and ConfigManagerErrorCode.
  Record any nonzero code (including 43) and compare against Device Manager
  before and after a guest restart. An error code alone cannot establish
  an interrupt routing problem. On Linux, check that lspci -nnk lists
  amdgpu as the kernel driver in use for the display function.
* A failed gpu_selection check means the tool could not select exactly
  one physical Vulkan adapter. Compare vendorID and deviceID under each
  GPU in vulkaninfo --summary with the expected PCI ID. Software renderers
  and Venus are excluded from physical GPU tests. Check the graphical
  session and inventory.gpu_workload if vkcube fails.

To include this test in a recovery matrix, set gpu, pci and gpu_frames in
the relevant Windows or Linux manifest entry and repeat those arguments
in its guest_command. Keep --output - in that command. Each boot must
report a gpu_pci matching a host display function. Recapture older GPU
reports that lack this field. The Workstation CachyOS case still requires
NVIDIA. A successful run qualifies the tested configuration only.

For a separate amd64 INTx trial, use matching bhyve, libvmmapi and vmm.ko
builds. First run the default MSI/MSI-X configuration. Repeat with
intx=on appended to the display function's passthrough options, for
example -s 6,passthru,1/0/0,intx=on. The function must have a usable
PCIe interrupt pin and the guest must use a level-triggered I/O APIC.
Substitute the display function's PPT unit and record the following
host counters before launch, during rendering and after each restart.

    sysctl dev.ppt.0.intx_interrupts dev.ppt.0.intx_rearms

The counters accumulate since PPT attach. Check for repeated assertions
and rearms under load. A driver may switch to MSI or MSI-X, at which
point the counters should stop advancing. Record the guest interrupt
mode. Neither a visible INTA pin nor a passing frame test establishes
INTx delivery. Leave the option off for normal use pending hardware tests.

Profile recovery cycles
-----------------------

On the installed FreeBSD host, run the profile through repeated recovery
cycles with a managed QEMU guest-agent port:

    sudo vmaccept cycles --profile gaming --os cachyos --count 100 \
        --mode vmm-crash --allow-crash --output /var/tmp/cachyos-crash-100

Use a disposable test guest or clone for crash-injection tests. The runner
starts its own managed instance, verifies the guest OS, identifies the
monitor's VM worker, kills that worker, and waits for profile recovery.
It verifies PCI identity and original driver restoration before the next
cycle. Modes shutdown and poweroff exercise graceful shutdown and abrupt
guest poweroff, respectively. The JSON report and individual logs record
every completed cycle, device state, readiness and recovery duration.
The acceptance runner also supports a trusted guest SSH target and a
--guest-command that runs vmaccept.py guest --output - in the guest. Use
--shutdown-command with SSH for graceful shutdown. This permits guest-specific
tests on OpenBSD and full device checks after each boot on Linux or Windows.

Windows GPU recovery evidence
-----------------------------

Use a physical FreeBSD host with an independent console and an already
configured disposable Windows 11 profile. Keep the host's active display
assigned to the host. Install the same vmaccept.py on both systems. Verify
the guest SSH key in advance, allow the test account to shut Windows down
and ensure the command runs in a logged-in graphical session. If SSH runs
in a separate session, use a guest wrapper that runs the check on that
desktop and returns its fresh JSON and exit status to the SSH caller.

For the default interrupt configuration, replace the profile, SSH alias,
peer, guest path, display PCI ID and host address with the lab values.

    check='python C:\Users\vmtest\vmaccept.py guest --os windows --environment bhyve --gpu nvidia --pci 10de:2488 --gpu-frames 120 --peer 192.168.50.1 --output -'
    sudo vmaccept cycles --profile windows-test --os windows --count 2 \
        --mode shutdown --ssh windows-test --guest-command "$check" \
        --shutdown-command 'shutdown.exe /s /t 0' --output /var/tmp/win-gpu
    sudo vmaccept windows-gpu --profile windows-test --device pci0:2:0:0 \
        --report /var/tmp/win-gpu/results.json

The last command only reads evidence and prints JSON. It requires two
distinct Windows desktop boots, exclusive PPT ownership, clean profile
exits and device recovery after every boot. It rechecks the Plug and Play
instance, display driver status, selected Vulkan device and successful
vkcube execution for the requested frame count (at least 120 by default).
For NVIDIA, the PCI model must match the NVIDIA-SMI device ID as well.
For AMD use --gpu amd and the actual AMD display ID in the guest command.

The verifier compares the display's PCI subsystem IDs from pciconf -l
with the Windows Plug and Play hardware ID. For example, a FreeBSD
subvendor of 0x1028 and subdevice of 0xc903 appear as SUBSYS_C9031028
in Windows. This distinguishes board variants with the same GPU model.
Identical boards can share these IDs. Recapture older host reports that
lack the subsystem field.

Boot times must advance. Use the same Windows build, Plug and Play
instance and display driver throughout the run. For NVIDIA, keep the
same NVIDIA-SMI GPU name, guest PCI address and driver version. The
FreeBSD PPT unit and Vulkan device number can change between boots.
Start a new run after an OS or driver upgrade.

For the separate experimental intx=on trial, repeat the cycles command
with --intx-device pci0:2:0:0 and a new output directory. Review the new
report with windows-gpu --require-intx and the same profile and device.
The sampling flag never changes interrupt routing. Each successful SSH
check must see at least two new assertions and two rearms on the same PPT
unit. Earlier boot activity and failed SSH attempts do not count. These
deltas cover the entire check and cannot attribute an interrupt to a
particular frame. Record the driver's chosen interrupt mode separately.
Pending or failed evidence returns a nonzero exit status. Keep the original
reports and logs with the lab record. The verifier checks consistency of
supplied reports and cannot authenticate their origin.

Release acceptance matrix
-------------------------

Copy /usr/share/examples/bhyve/acceptance.json into a working directory,
adjust the five profile names, trusted SSH aliases, device IDs, guest paths,
peer addresses and performance limits to the test hardware. The sample assumes
disposable test profiles and distributes 100 gaming-profile recovery cycles
across three termination modes. Install vmaccept.py in each guest, arrange an
SSH account with the specified shutdown permission, and ensure the graphical
GPU check executes in the running guest desktop session.

On the physical FreeBSD host, connect to a secured network. Pick a unicast
IPv4 peer reached via the wireless interface. Substitute its actual address
and the active wlan interface. Save the file beside the manifest.

    sudo vmaccept workstation --interface wlan0 --peer 192.168.50.1 \
        --output workstation.json

The probe checks the selected route, access point and negotiated security
before and after ten pings. It requires all ten replies, a stable AP and
CCMP or GCMP ciphers. For 6 GHz SAE, use a fresh association that reports
hash-to-element and mandatory management frame protection. Cached sessions
can omit the SAE details. The probe records frequency, key management
and ciphers without saving SSIDs, addresses or credentials. Keep hardware
IDs, firmware, band, throughput, roaming and reconnect results in the lab
record too. The packet test alone cannot establish radio or protocol support.

The Workstation manifest and the CLI's strict mode require one installation
and kernel build across the wireless report and all recovery cases. A digest
of the installation UUID and kernel version connects the reports. It does
not authenticate them. Keep the raw evidence with the test machine.
After changing kernels, repeat the captures in a new directory. For
CachyOS the baseline must include the guest's NVIDIA display controller and
an xHCI controller. Specify the guest USB ID as well. Complete at least 34
shutdown, 33 poweroff and 33 VMM crash cycles.

Evaluate available evidence on any supported system.

    vmaccept matrix --manifest acceptance.json --output matrix.json

The installed CLI and the Plasma evidence picker only evaluate existing
files. They always request the Workstation checks, including 100,000
one-millisecond wake-up deadlines, guest p99 below 50 microseconds,
p99.99 below 100 microseconds and no missed periods.

    adamantiumctl qualify --manifest acceptance.json
    adamantiumctl --json qualify --manifest acceptance.json > matrix.json

On the installed FreeBSD host, execute the missing configured cycles using
the managed profiles. The explicit crash flag authorizes abrupt poweroff and
worker termination in the selected disposable guests.

    sudo vmaccept matrix --manifest acceptance.json --output matrix.json \
        --run --allow-crash

The runner reuses completed reports. It verifies full device checks after
every configured GPU/PCI/USB recovery and requires physical-host provenance
for recovery acceptance. An absent report or measurements from a nested host
remain pending. Each failure and missing result is recorded in the matrix.
Use vmbench record to create the native and guest performance reports with
matching workload names and settings, GPU identity, probe rate and duration,
evdev identity and headset identity. The example limits are editable numeric
acceptance targets. On a multi-GPU system specify the measured NVIDIA device
with `vmbench record --gpu-uuid` using its UUID from `nvidia-smi -L`.
The matrix exits successfully when all required OS checks,
recovery cycles and native-to-guest performance limits pass.

The source-tree `tools/regression/vmm/linux-smoke` test also constructs a
minimal EFI image from an installed Linux kernel and exercises SMP, memory,
VirtIO block and network operation and guest shutdown. Use it for a quick
kernel-level regression before the full installed-guest acceptance run.
