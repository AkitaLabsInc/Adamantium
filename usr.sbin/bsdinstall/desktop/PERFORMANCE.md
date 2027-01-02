# Adamantium Workstation performance guide

In R38, check **Workstation Settings → Network & Bluetooth** for the
selected link’s average rate and **Sound** for the PipeWire override.
**System Monitor** shows longer trends. Use a sustained transfer to a
known peer and record both ends, the interface, MTU and any retransmits.
Report measured throughput separately from negotiated link speed.
Keep the same workload, guest disk, cache state and queue count when
comparing bhyve results. For ZFS, record pool health and ARC occupancy.

The target is a responsive FreeBSD host with CachyOS gaming, Fedora
development, Debian services, Windows and OpenBSD guests. The guest owns its
GPU drivers and gaming runtime. Measure the complete path from the physical
input device through the guest, GPU, display and audio output.

## Reading the results

- The [release checks](../../../tools/regression/bsdinstall/VALIDATION.md)
  cover the installer and specific virtual devices. The GENERIC test
  kernel enables WITNESS. Record the kernel configuration for comparisons.
- [Nested Linux results](#nested-linux-guest-results) include scheduling
  by both KVM and bhyve. Use them to compare options within the same test.
- [Vulkan measurements](#vulkan-readback-and-presentation) distinguish
  host renderer tests from guest presentation. Measure games with the
  physical display, input path and GPU assigned to the Linux guest.
- Use the [measurement protocol](#measurement-protocol) and
  [guest acceptance criteria](#guest-acceptance) to qualify a machine.

## Proposed Adamantium targets

These are proposed goals for the [three profiles](../../../ADAMANTIUM.md).
They are unqualified until the workload runs on the intended hardware.
Keep the platform, firmware, guest software, CPU count and test inputs
fixed. Report each device path and load condition separately.

| Workload | Goal | Comparison |
| --- | ---: | --- |
| CPU throughput | ≥95% of native | Completed work per second on the same cores |
| Memory bandwidth | ≥90% of native | Same STREAM operation, working set and NUMA placement |
| Direct NVMe throughput | ≥95% of native | Same device, fio job, queue depth, flush and cache settings |
| Direct network throughput | ≥95% of native | Same NIC or VF, peer, packet size and stream count |
| Dedicated vCPU wake-up | p99 <50 µs and p99.99 <100 µs | Periodic guest timer, corroborated by host scheduling traces |
| Workstation display at 120 Hz | ≤8.33 ms per frame | Measure presentation intervals and count frames over budget |
| Core idle memory | <1 GB | Report host use, ARC and guest memory separately |
| Core boot | <15 seconds | End of firmware to working management service |
| Template deployment | <10 seconds | Local clone request to VM launch, with guest readiness timed separately |

### Strict memory admission

For workloads that should start only when enough pages are already free,
add `"strict_memory": true` at the top level of the root-owned
[`/etc/bhyve/workloads.json` policy](README.md#shared-workload-admission).
Keep the existing `host_mib`, workload budgets and CPU assignments. Omit
the field or set it to `false` to use the default estimate, which includes
inactive pages and eligible ZFS ARC memory.

With strict admission, the broker subtracts the page daemon's free target
from the free page count and rounds down to whole MiB. Pending starts and
`host_mib` must fit together. A 4096 MiB guest with a 2048 MiB host reserve
needs at least 6144 MiB above the target if no other starts are pending.
Configured NUMA domains use the same rule with their own free targets,
reserves and pending workloads. Running workloads still count toward the
physical capacity limit.

Use `sudo desktopctl workloads` to inspect `strict_memory`, `available_mib`
and `pending_mib`. Preview a named guest with
`sudo adamantiumctl plan --guest cachyos` before starting it through a
broker-managed launcher. This check runs at admission. It does not allocate
a pool, pin pages, change ARC limits or govern direct bhyve launches.

The [optional balloon service](README.md#automatic-guest-memory-management)
can use the same estimate independently. Set `"strict_memory": true` in
`/etc/bhyve/balloon.json`, keep `reserve_mib` consistent with the workload
policy and run `sudo desktopctl vm-pressure preview`. Restart the service
if it is already running. Guest pressure protections and the limits on
each balloon adjustment still apply.

### Periodic wake-up delay

The [vmwake collector](../../../share/examples/bhyve/vmwake.c) sleeps
until absolute monotonic deadlines. It measures when a userspace thread
runs again. This includes timer delivery and OS scheduling. Correlate with
host tracing to attribute time to the VMM. Use the separate shared-memory
and input probes for IPC and physical device delays.

Run the [capture procedure](../../../share/examples/bhyve/README.profile)
on native Linux and the installed Linux guest. Record the vCPU pinning,
host physical core and SMT siblings, timer settings, scheduler policy,
background activity and IRQ placement. Repeat at idle and under controlled
load. Preserve the raw JSON and keep individual runs separate. Each missed
period remains in the distribution. The worst delay can span many periods.

The Workstation [acceptance manifest](../../../share/examples/bhyve/acceptance.json)
requires the strict wake-up targets, at least 100,000 samples at one
millisecond and zero missed periods. The following entry illustrates the
same schedule for a separate workload.

```json
{
  "name": "dedicated-wakeup",
  "native": "performance/wake-native.json",
  "guest": "performance/wake-guest.json",
  "required": ["wakeup_us"],
  "limits": {
    "wakeup_us.samples": {"min": 100000},
    "wakeup_us.period_us": {"min": 1000, "max": 1000},
    "wakeup_us.p99": {"max_exclusive": 50},
    "wakeup_us.p9999": {"max_exclusive": 100},
    "wakeup_us.missed": {"max": 0}
  }
}
```

The matrix checks the schedule and the reported virtualization identity.
Retain the outer host's hardware and kernel records independently. A
nested Linux guest can identify bhyve while its FreeBSD host runs on KVM.

## Lessons from the reviewed projects

| Project and technique | Application to this fork |
| --- | --- |
| [SRS](https://github.com/ossrs/srs) supports real-time media transports, including WebRTC and SRT. | Keep interactive display queues bounded and use frame-aware dropping when the consumer falls behind. The shared viewer reads the latest complete frame, with skip and age reporting. Maintain separate management and game/stream paths. |
| [OvenMediaEngine](https://github.com/OvenMediaLabs/OvenMediaEngine) supports adaptive bitrate and low-delay WebRTC. | Reduce encode and decode stages where a local display permits it. Use Sunshine/Moonlight with measured codec, bitrate and decoder choices. Future remote display work can adapt bitrate to measured packet loss, queue delay and receiver capacity. |
| [NetCoreServer](https://github.com/chronoxor/NetCoreServer) uses asynchronous socket communication across transports. | Keep a worker responsible for each I/O path and use bounded requests and cancellation. The physical USB worker, guest-agent socket and native console follow this pattern. Keep control messages on efficient local endpoints. |
| [OpenHD](https://openhdfpv.org/general/features/) uses wireless packet telemetry and forward error correction to maintain real-time video. | For remote streaming or radio links, measure packet loss, signal strength and link capacity, and leave bandwidth headroom. FEC and adaptive bitrate belong in the stream transport. These techniques complement the Wi-Fi driver's native protocol and hardware capabilities. |
| [PipeWire Guide](https://github.com/mikeroyal/PipeWire-Guide) connects professional real-time audio and capture workflows. | Expose per-device OSS period geometry, keep audio I/O cancellable and measure the active graph using [pw-top](https://pipewire.pages.freedesktop.org/pipewire/page_man_pw-top_1.html). Use [PipeWire node latency and quantum properties](https://pipewire.pages.freedesktop.org/pipewire/page_man_pipewire-props_7.html) to tune workloads while observing underruns. Use the desktop ScreenCast portal for guest capture. |
| [Awesome Low Latency](https://github.com/penberg/awesome-low-latency) collects latency measurement and locality patterns. | Preserve core/SMT placement and cache locality, reduce shared locks and copies, and measure latency distributions at a fixed request schedule. The shared-memory probe records scheduled delay, actual round trip and missed deadlines, avoiding a misleading closed-loop benchmark. |
| [cachegrand](https://github.com/danielealbano/cachegrand) explores high-throughput memory-oriented service and asynchronous I/O on modern hardware. | Keep VM I/O and cache accounting local to their workers where possible. Learn frequent reads and warm the ZFS ARC within admission and bandwidth budgets. Measure cache misses, ARC reclaim, storage latency and contention before increasing worker counts or introducing new caching mechanisms. |
| [PC-Optimization-Hub](https://github.com/BoringBoredom/PC-Optimization-Hub) collects frame-time, input, audio and Windows scheduling measurement tools. | Use matching native and guest driver, display, polling and game settings. Capture frame-time tails, HID report timing, audio underruns and input-to-photon latency. Apply Windows-specific tuning inside a Windows guest when testing it. |
| [FastBinaryEncoding](https://github.com/chronoxor/FastBinaryEncoding) defines binary layouts for efficient interprocess communication. | Use a fixed, versioned, little-endian frame header and naturally aligned counters. Validate sizes and sequence numbers in the native reader. This keeps high-rate display data in the shared region without JSON serialization. |
| [Backhaul](https://github.com/Musixal/Backhaul) exposes reverse-tunnel transports, connection parameters and buffering controls. | Use direct host-to-guest TAP or physical NIC paths for latency-sensitive traffic. Remote access can use optional tunneling with bounded buffers, timeouts and measured RTT. Test queue buildup and head-of-line delay. |
| [USBridge-Remote](https://github.com/USBridge-Technologies/USBridge-Remote) combines guest streaming and USB device forwarding. | Expose a single physical USB device through xHCI and its guest-native driver, with exclusive ownership and recovery across configuration changes. Pipeline isochronous transfers with two bounded lanes per endpoint and publish completions in guest order. Test the whole PCI controller for the highest-end VR and bulk-stream requirements. |
| [ScaleCube Services](https://github.com/scalecube/scalecube-services) uses asynchronous service communication and reactive backpressure. | Bound outstanding work and recover each VM independently. The profile registry, guest-agent handoff and sleep journal preserve exclusive resources and restart intent even during failures. |
| [Open-Local](https://github.com/alibaba/open-local) integrates local volumes, scheduling, snapshots, capacity and metrics. | Reserve storage and memory across concurrent guests, keep game data on local ZFS pools, and combine per-volume read working sets with ARC metrics. Benchmark raw zvol and file-backed storage under the same workload, including flush and discard behaviour. |

## Highest-impact implementation paths

- Direct physical GPU, USB controller and NIC assignment, with a separate
  management link. Keep the GPU's allocated BARs, IOMMU mappings and interrupt
  routing correct through repeated guest shutdowns and crash recovery.
  Measure the opt-in cache policy for a complete prefetchable GPU aperture
  with the guest driver's PAT setting. [Intel system programming reference](https://www.intel.com/content/dam/support/us/en/documents/processors/pentium4/sb/253669.pdf).
- Native xHCI single-device assignment with managed physical configuration,
  alternate settings and asynchronous transfers. The USB backend copies
  between bounded host buffers and guest DMA under controller ownership.
  The isochronous path schedules bounded packet batches with a monotonic
  microframe clock, reports missed service and preserves guest event order.
  Measure actual packet timing, jitter, underruns and the remaining physical
  frame-phase differences. [xHCI specification](https://cdrdv2-public.intel.com/625472/625472_xHCI_Rev1_2b.pdf).
- Modern VirtIO GPU 2D with bounded resource storage, protocol fences,
  flush-driven scanout updates and a native cursor. Optional isolated VirGL
  uses directly mapped guest resources and real host renderer fences, with
  explicit context creation and event-driven fence completion when supported.
  Venus implements host-visible resource mappings and queue fences.
  Validate the complete guest path, opaque allocation lifetime, BAR
  relocation and GPU-only presentation on a physical FreeBSD render node.
  [VirtIO GPU specification](https://docs.oasis-open.org/virtio/virtio/v1.3/virtio-v1.3.html),
  [QEMU GPU rendering backends](https://www.qemu.org/docs/master/system/devices/virtio-gpu.html).
- Local shared GPU display with the latest-frame IVSHMEM protocol, native Qt
  presentation and no video encode/decode stage. Measure CPU readback and
  copies at 1080p, 1440p and 4K. Physical display output and the accelerated
  Sunshine/Moonlight stream remain available for comparison.
- Guest CPU placement on physical cores with host reservations, wired memory
  for DMA, bounded network batching and parallel VirtIO block I/O. Use the
  existing ZFS ARC for coherent read caching, write ordering and eviction.
  The per-VM hint table can learn hot regions while the host remains under
  memory admission control.
- Background workspace recovery after S3/suspend-to-idle, including bounded
  PCI configuration readiness, suspended-device retry and previously active
  Wi-Fi and Bluetooth controllers. The persistent guest restart journal also
  supports explicit recovery after a cold boot. Hibernation image saving
  and EFI restoration are active upstream work. The managed sleep transaction
  quiesces guest devices before a supported host transition.
  [FreeBSD hibernation status](https://freebsdfoundation.github.io/proj-laptop/quarterly-updates/2026-Q3/).

## Measurement protocol

Use the supplied [vmbench and vmframe workflow](../../../share/examples/bhyve/README.profile)
to keep the native Linux and bhyve results comparable. Record guest OS and
kernel, bhyve/base revision, GPU/firmware and driver versions, CPU topology and
pinning, memory configuration, storage dataset and cache state, display mode
and resolution, input device and polling mode, and active host workloads.

| Workload | Measures |
| --- | --- |
| CachyOS game on direct GPU, shared display and Moonlight | Frame time p50/p95/p99/p99.9 and maximum, sustained FPS, skipped/presented frames, capture/encode/decode timing |
| HID and VR | Native versus guest report intervals, missed/late reports, isochronous packet status and jitter, external input-to-photon timing, headset compositor missed frames |
| Shared memory | Fixed-rate request deadlines, miss rate, scheduled latency, actual round trip and frame copy bandwidth |
| Periodic timer | Matched interval and sample count, wake-up delay p50/p95/p99/p99.9/p99.99, maximum and missed periods |
| Audio | Actual OSS buffer geometry, PipeWire graph period/rate and ERR counters, recording dropouts, audio loopback RTT |
| Guest NIC and wireless gateway | TCP throughput, UDP throughput/jitter/loss, RTT tails under simultaneous game and disk traffic, actual Wi-Fi bands and channels, BLE PHY/data-length capabilities and negotiated connection parameters |
| ZFS and VM disk | fio per-job completion latency tails, IOPS, throughput, cold/warm launches, ARC hits, reclaim, host memory headroom, and concurrent guest effects |
| Power and PCI/USB recovery | At least 100 controlled sleep/wake and guest power cycles, kernel counters, device inventories, agent readiness, recovery journal completion and restored driver identity |

For native and guest comparisons, record identical workload settings. Report
deadline misses alongside completed-sample percentiles, and preserve raw
measurements. Do not combine per-job percentiles by averaging them. Compare
native direct output with the virtual guest's direct output, then separately
measure each viewer path. Input-to-photon, VR stability and hardware wake
require measurements on the target physical machine.

## Nested Linux guest results

The local test ran FreeBSD amd64 in a four-vCPU Q35 KVM guest with outer
APICv disabled. FreeBSD ran bhyve with two vCPUs, 1536 MiB RAM and UEFI.
The installed [Debian 13](https://cloud.debian.org/images/cloud/trixie/latest/)
and [Fedora 45](https://fedoraproject.org/cloud/download/index.html)
cloud images identified bhyve, passed a 1 MiB file write, fsync and
readback, and initialized the VirtIO GPU framebuffer and xHCI HID tablet.
Each guest switched its modern VirtIO network device from two queue pairs
to one and back to two, exchanged ICMP with the TAP peer after each change,
read a 40-byte RSS key and rewrote and read back a 128-entry indirection
table. The separate CachyOS 7.3.9 kernel fixture exercised two to one to
two pairs twice on TAP and on a two-ring VALE port.

With a 16 MiB IVSHMEM region, run `vmframe pong` on the Linux PCI
`resource2` BAR and `vmframe ping /dev/vmm.io/NAME.ivshmem 16 3 1000`
on FreeBSD, replacing NAME with the guest name. Each run schedules 3,000
requests in three seconds. The deadline is 1 ms from the scheduled send.

| Guest kernel | Completed | Missed | Round trip p50 / p99 (µs) | Scheduled p50 / p99 (µs) |
| --- | ---: | ---: | ---: | ---: |
| Debian 6.12.122+deb13-amd64 | 2,962 | 38 | 26.431 / 674.733 | 47.895 / 721.452 |
| Fedora 7.2.11-300.fc45.x86_64 | 2,930 | 70 | 35.952 / 379.445 | 71.757 / 405.958 |
| Debian, workstation ISO retest | 2,994 | 6 | 22.076 / 91.317 | 56.448 / 140.277 |
| Fedora, workstation ISO retest | 2,940 | 60 | 428.090 / 710.122 | 441.455 / 744.569 |

The retest used the installed bhyve binary and the same guest kernels.
Other installer tests were running on the outer host. Both cloud guests
completed the disk, network and shared-memory checks. Debian logged a
missing AF_VSOCK endpoint during SSH setup. Fedora logged read-only unit
preset errors during early boot. Neither guest was tested as a full desktop.

Percentiles cover completed probes only. Scheduled latency includes
sender scheduling delay. An earlier Debian run missed 2,152 deadlines
out of 3,000, showing considerable run-to-run variation. The probe uses
shared memory and bypasses the virtual NIC. These results cannot establish
an RSS speedup, physical input latency or frame delivery performance.
Repeat on a physical host under matched CPU placement and workload.

### Periodic timer placement trial

On December 22, 2026 the [wake-up probe](#periodic-wake-up-delay)
ran on a Core i7-11700F workstation under ordinary scheduling. A native
CachyOS 7.3.9 run on logical CPU 5 recorded 100,000 one-millisecond
slots. Its p99 was 694.947 µs, p99.99 was 1,847.085 µs and maximum was
3,431.809 µs. It missed 513 periods. Background load and activity on
the SMT sibling were uncontrolled. This run alone exceeded the proposed
latency budgets.

For the functional test, four fresh R11 FreeBSD live systems ran under
QEMU/KVM with four vCPUs and 8 GiB. The initial default Intel VMX
configuration hit a KVM emulation failure before Linux started. All four
completed runs used the [nested VMX overrides](../../../tools/regression/vmm/linux-smoke/README.md#nested-vmx).
Each bhyve guest used two vCPUs, 768 MiB, multiqueue VirtIO block and TAP
and a minimal CachyOS 7.3.9 initramfs. The Linux worker ran on guest vCPU
1 for 10,000 slots at 1 ms. The split configuration set `-p 0:2 -p 1:3
-o io.cpuset=0,1` inside the FreeBSD VM. The outer QEMU threads remained
unpinned.

| Run in order | bhyve placement | p99 (µs) | p99.9 (µs) | p99.99 (µs) | Maximum (µs) | Missed periods |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Default | 17,239 | 28,045 | 32,897 | 33,045 | 6,504 |
| 2 | Split | 2,014 | 3,082 | 4,873 | 5,873 | 598 |
| 3 | Split | 2,124 | 4,189 | 7,189 | 7,410 | 1,768 |
| 4 | Default | 1,160 | 2,250 | 3,130 | 4,096 | 527 |

Shaun Ollivierre's [placement trial](https://github.com/AkitaLabsInc/Adamantium/commit/cb6cf63e84a19656a1d650874de4bc5827dd7c0e)
repeated the comparison in reverse order. Splitting vCPUs and I/O workers
gave the lower p99 in the first pair. Default placement gave the lower
p99 in the second. The short runs also leave just one sample above p99.99.
Keep the defaults unchanged. These data cannot quantify bhyve overhead.
Repeat on bare-metal FreeBSD using matched schedules and trace timer
delivery and runnable delays.

### Local memory for pinned guests

The [installer regression](../../../tools/regression/bsdinstall/README.md)
with `--numa` exposed two FreeBSD memory domains under QEMU/KVM. Each
domain had two SMT pairs. A 1280 MiB wired guest reduced the larger
domain's free count by 327,680 pages. A separate 512 MiB wired guest
reduced the other domain's free count by 131,066 pages. Both tests placed
the I/O workers on the opposite domain. The counters include changes from
other processes and the kernel.

With the same CPU masks, vm-bhyve recommended the 2560 MiB domain before
the first guest started, the 1536 MiB domain while the guest was wired,
and the larger domain again after release. These checks measure placement
and planner behavior. Measure memory latency, frame pacing and throughput
on a physical multi-domain host before drawing performance conclusions.

### Concurrent guest memory pressure

The [two-guest regression](../../../tools/regression/bsdinstall/README.md#concurrent-guest-memory-pressure)
ran Debian 13 and Fedora 45 cloud images together on an installed FreeBSD
system in a 6 GiB, six-vCPU Q35 VM. Each inner guest had two vCPUs and
1536 MiB of unwired RAM. A deliberately oversized 10000 MiB host reserve
exercised the controller without exhausting FreeBSD memory. It increased
each balloon to 128 MiB, one 64 MiB change per interval across both VMs.

| Guest | Temporary allocation | Available after allocation | Final balloon |
| --- | ---: | ---: | ---: |
| Debian 13 | 697 MiB | 404 MiB | 0 MiB |
| Fedora 45 | 522 MiB | 424 MiB | 0 MiB |

Each guest fell below its 640 MiB floor. The controller returned the
requested memory in two steps while the guests continued running. Both
passed 25 cycles of 1 MiB write, fsync and readback, then powered off.
The samples showed no swap-out, allocation stalls or OOM kills. Those
counter responses have unit tests. Real host exhaustion, passthrough
workloads and physical desktop responsiveness need separate measurements.

### Storage recovery and console

The [guest regressions](../../../tools/regression/bsdinstall/README.md#guest-disks-and-console)
ran inside an installed four-vCPU FreeBSD VM on KVM. Debian 13 used
two 192 MiB ext4 test disks. On each disk two concurrent fio jobs wrote
8 MiB each at queue depth 8 with direct 64 KiB random writes and CRC32C
verification. After unmounting and rebinding each block driver, the guest
reported one legacy queue and two modern queues. All four file digests
matched. FreeBSD then forced bhyve to power off during separate direct
writes. Both journals replayed, read-only filesystem checks passed and all
four durable files matched after reboot. This test covers guest failure
while the host and its storage remain powered.

The installed console client received 1024×768 frames in raw and compressed
modes and reconnected after a partial client greeting. Both guest boots
passed socket access checks. The client obtained the operating system and
two vCPUs, requested a reboot and verified shutdown on the next boot.
Fedora 45 used its packaged guest agent 11.1.2. Debian 13 used a supplied
11.1.4 agent. These are functional checks. They do not measure display or
input latency.

### Installed CachyOS Wayland guest

The [desktop regression](../../../tools/regression/bsdinstall/README.md#installed-cachyos-wayland-guest)
ran on a CachyOS workstation with a four-vCPU, 4 GiB FreeBSD host under
QEMU/KVM. In bhyve, two vCPUs and 2 GiB ran linux-cachyos 7.3.9-1, Weston
15.0.1 with the DRM backend and Pixman, and qemu-guest-agent 11.1.4.
The client selected the VirtIO GPU connector, then the test restarted
Weston to switch from 800×600 to 1280×720. Both resolutions passed key,
absolute cursor and button checks. The tablet endpoint reported 1 ms.
After agent reboot, the disk digest matched, the private link worked again
and the test repeated the 1280×720 checks before shutdown.

Each sample starts just before the FreeBSD console worker queues a key
press and release. A fullscreen Wayland client paints a different color on
each release. The timer stops when the shared display worker returns the
matching pixels at three points. The next sample waits for that response.

| Nested software path, 1280×720 | Samples | p50 | p95 | p99 | Maximum |
| --- | ---: | ---: | ---: | ---: | ---: |
| First complete development run | 128 | 33.412 ms | 115.203 ms | 233.118 ms | 264.263 ms |

The high tail latency warrants further testing. This closed-loop measurement
includes both schedulers, software painting, scanout and viewer polling.
It excludes physical input, Qt presentation and monitor refresh. Vulkan
discovery reported llvmpipe. GPU passthrough, Venus, game frame times and
physical input-to-display latency still need separate measurements.

### TAP round trips

A Debian 13 cloud guest used two vCPUs and 1536 MiB under a four-vCPU
FreeBSD VM. The host and guest shared a private TAP. The Python client
rotated through eight UDP source ports, checked every 128-byte echo and
timed one outstanding request at a time. Each row has 512 measured replies
after 64 warmups. The paced runs slept 2 ms **before** starting each timer.
Times in microseconds include the guest, host, scheduling and test programs.

| Run | Direct TAP | Traffic | p50 | p95 | p99 |
| --- | --- | --- | ---: | ---: | ---: |
| A | 1 queue, fixed | Continuous | 616 | 1150 | 1586 |
| A | 2 queues, adaptive | Continuous | 795 | 1459 | 1598 |
| A | 1 queue, fixed | Paced | 1121 | 1354 | 1492 |
| A | 2 queues, adaptive | Paced | 811 | 1412 | 1794 |
| B | 2 queues, fixed | Continuous | 1059 | 1732 | 2150 |
| B | 2 queues, adaptive | Continuous | 827 | 1496 | 1909 |
| B | 2 queues, fixed | Paced | 1065 | 1596 | 1721 |
| B | 2 queues, adaptive | Paced | 839 | 1420 | 1649 |

The fixed configuration ran first in each pair. Background work varied.
With two queues held constant, adaptive batching had lower p99 in both
samples. Single-queue fixed had the lowest paced p99 in run A. Leave fixed
batching as the default. Repeat with randomized order, saturation and
hardware CPU accounting before recommending any profile for gaming.
The outer hypervisor disabled APICv. Hardware post counts were zero and
both vCPUs recorded fallback IPI requests on all three installed Linux guests.
These counters measure requests. They cannot establish interrupt latency.

### ZFS guest storage

Two 192 MiB virtual disks used a temporary file-backed ZFS pool with
compression disabled, 16 KiB records or volume blocks and two VirtIO
queues. Each Debian guest read pass used the same 8 MiB file and 16 KiB
random reads. The following p99 completion times are in microseconds.

| Backend | Direct QD1 | Direct QD8 | Buffered | Buffered repeat |
| --- | ---: | ---: | ---: | ---: |
| Image | 651 | 5603 | 635 | 610 |
| zvol | 659 | 9634 | 553 | 774 |

Both advertised 16 MiB maximum discard requests and passed TRIM, driver
rebind, interrupted guest writes, journal recovery and checksum checks.
The host remained powered. ARC statistics cover the whole pool, workloads
share the same VM and the working set fits in memory. Retain the current
storage defaults for this single-guest case.

### Two Linux guests on one ZFS pool

Four fresh FreeBSD snapshots ran two Debian 13 bhyve VMs at once. Each
guest had its own root overlay, 192 MiB ZFS image and 192 MiB zvol. All
four scratch devices used two VirtIO queues. The pool used a file-backed
vdev, 16 KiB blocks, no compression and no atime. Both guests ran both
backends concurrently. Each read pass used an 8 MiB working set and
16 KiB random reads. The buffered passes retained the guest page cache.

The ARC settings in run order were 128 MiB, automatic, automatic, 128 MiB.
Each cell shows the **median of four individual guest p99 completion
latencies** in microseconds, across two runs and two guests per setting.

| ARC | Backend | Direct QD1 | Direct QD8 | Buffered | Buffered repeat |
| --- | --- | ---: | ---: | ---: | ---: |
| Automatic | Image | 651 | 6,193 | 531 | 554 |
| Automatic | zvol | 676 | 10,813 | 542 | 631 |
| 128 MiB | Image | 639 | 5,866 | 598 | 537 |
| 128 MiB | zvol | 659 | 17,203 | 582 | 548 |

By recovery the automatic runs had 0 and 0 ARC misses. The capped runs
had 9,872 and 13,576. Host loopback ping p99 during the workload was
0.147 and 0.170 ms on automatic, 0.176 and 0.166 ms when capped. These
times measure a host scheduling and network response proxy. They cannot
establish desktop input latency. All disks passed discard, VirtIO rebind,
guest power interruption during concurrent writes, filesystem recovery
and verification of previously synchronized files. The host stayed on.

Keep automatic ARC sizing. Start latency-sensitive tests with a file
image and shallow queues. At automatic sizing the image median increased
from 1,456 to 1,600 IOPS at depth eight while its p99 rose roughly
ninefold. Retain zvol as an option, preserve sync and flush behavior and
measure again on physical storage before changing host-wide policy.
The guest working sets fit in memory and these small nested runs cannot
predict sustained NVMe throughput.

### Two tiled displays

The R17 viewer and bhyve were first tested on a disposable R16 ZFS
installation in QEMU/KVM with eight vCPUs, 16 GiB and outer APICv disabled.
Plasma X11 ran at 1920×1080. Two CachyOS guests each used two vCPUs,
2 GiB, a separate disk overlay, two VirtIO block and TAP queues, an
xHCI tablet, UEFI and VirtIO GPU 2D. Weston used its software renderer.
Both 945×792 window frames fit between the panels. Each switched from the
firmware console to 800×600 and then displayed 1280×720 after a Weston
restart. Only the addressed guest changed color on each key or click.

The probe sent a pair of key presses, waited for both matching frame
numbers in the Qt canvases and repeated this 64 times. The initial run
coincided with host storage contention. Times are milliseconds from the
start of each pair to the observed pixels, using nearest-rank percentiles.

| Guest | p50 | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Atlas | 39.7 | 61.7 | 150.8 |
| Boreal | 51.5 | 138.6 | 190.9 |

These timings include scheduling, input delivery and rendering. Physical
keyboard delay, the final screen refresh and hardware GPU latency are
outside the measurement. The test also checks a final response from the
remaining guest after its neighbor closes. Both shut down via their agents.
See the [repeat procedure](../../../tools/regression/bsdinstall/README.md#two-tiled-displays).

#### Tracing slow key responses on December 26

The extended test ran two CachyOS guests on a disposable R19 Plasma
desktop at 1920 × 1080. The guests used separate 1280 × 720 scanouts.
Each sample began just before sending both key presses. It ended for
each guest when three points in its Qt image matched the color counter
for that key release. Each row contains 320 responses in milliseconds.
The outer QEMU process could run on CPUs 0–7. A separate Debian boot
test was running and the background load varied between runs.

| Viewer and FreeBSD kernel | Guest | p50 | p95 | p99 | Maximum |
| --- | --- | ---: | ---: | ---: | ---: |
| Previous reader, GENERIC | Atlas | 33.41 | 51.67 | 98.60 | 135.89 |
| Previous reader, GENERIC | Boreal | 29.43 | 50.91 | 108.64 | 204.40 |
| Reused buffers, GENERIC | Atlas | 29.87 | 52.43 | 149.09 | 178.66 |
| Reused buffers, GENERIC | Boreal | 33.08 | 52.44 | 115.70 | 163.52 |
| Reused buffers, GENERIC-NODEBUG | Atlas | 32.97 | 50.73 | 142.81 | 205.46 |
| Reused buffers, GENERIC-NODEBUG | Boreal | 32.72 | 46.22 | 82.02 | 122.94 |
| Reused buffers, GENERIC, omitted bhyve `-P` | Atlas | 27.00 | 45.27 | 160.31 | 205.60 |
| Reused buffers, GENERIC, omitted bhyve `-P` | Boreal | 32.68 | 45.38 | 96.66 | 195.58 |

With GENERIC and reuse, the slowest Atlas response spent 176.075 ms
before bhyve began copying the scanout, 1.412 ms until the viewer had
read it and 1.175 ms until the matching Qt image was observed. The
corresponding Boreal intervals were 162.089, 0.550 and 0.882 ms. All
320 responses in each window had ordered timestamps. The first interval
includes input dispatch, both schedulers, guest rendering and the virtual
GPU. It cannot isolate any of them. The test excludes physical presentation.

The largest observed response across both guests decreased in one
comparison while Atlas p99 increased. Neither removing kernel checks nor
allowing the guest to handle PAUSE eliminated spikes. Both experiments
used private overlays. A separate 128-pair run during compilation and concurrent
boot tests reached **379.34 ms** on Atlas and 274.51 ms on Boreal.
The earlier [230.45 ms result](../../../tools/regression/bsdinstall/VALIDATION.md#two-guest-windows)
remains relevant. No upper bound on latency has been established.

The local copy test on Linux alternated the two readers, copied a complete
image and retained one Qt image until its replacement. Each 720p run
needed two backing allocations with reuse and 520 with the previous
reader, including eight warmups. Median copy and image construction
times were 188–192 µs with reuse and 410–458 µs previously. At 1080p
the counts were 2 versus 264, and at 4K they were 2 versus 136.
The pool holds up to two idle buffers per display and allocates on
demand when consumers keep older images. The reduction in allocation
work has a much smaller scale than the observed end-to-end spikes.

### Linux application startup

For a cached AppImage selected in an open Quick Launch window, the picker
reads the current shortcut again, verifies the local image and executable
paths and replaces itself with the app. Cold launches, missing shortcuts
and VM apps go through LinuxBox. Reopening the top item in Continue
Working skips an unchanged history write. The image and extraction are
shared by content hash within one user account. This requires neither
pool-wide ZFS deduplication nor shared memory between guests.

The following measurements use the same small x86-64 Type 2 test image
with a statically linked command that checks its environment, prints one
line and exits. Each row covers 32 warm invocations in a VM. Timings in
milliseconds include starting the command and waiting for it to exit.

| Environment and entry point | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Adamantium, extracted Linux executable | 1.22 | 1.79 | 7.85 |
| Adamantium, new `linuxbox launch` process | 86.18 | 99.27 | 99.43 |
| Adamantium, cached path from a loaded picker | 4.79 | 5.54 | 6.12 |
| Debian 13, extracted executable | 0.25 | 0.34 | 0.96 |
| Debian 13, standard AppImage runtime and FUSE | 11.25 | 12.53 | 14.15 |

The first launch after import took 132.6 ms in Adamantium including
extraction. The first Debian runtime invocation took 13.3 ms. The picker
test forked a loaded Python process for each sample and called the real
cached launch method. It excludes opening Quick Launch, GUI startup and
rendering. The CLI and dock shortcuts start a fresh interpreter. The VMs,
load and operating systems differed. These numbers identify launcher
overhead and cannot establish which OS runs an application faster.
An independent repeat with the [reusable test](../../../tools/regression/bsdinstall/appimage_latency.py)
recorded 133.1 ms on first launch and medians of 100.0 ms from the CLI
and 9.62 ms for the loaded picker with other VMs active.

#### Post-R25 AppImage comparison

Two runs per build used disposable overlays of the same R25 Workstation
installation under KVM. The [guest probe](../../../tools/regression/bsdinstall/appimage_guest.py)
ran a small static Linux command to completion, with 16 warm samples per
path per run. Numbers in each pair are separate runs in milliseconds.

| Entry point | R25 | Candidate |
| --- | ---: | ---: |
| First launch including extraction | 83.26 / 87.50 | 64.70 / 70.37 |
| Warm CLI median | 71.73 / 74.73 | 48.70 / 47.10 |
| Warm CLI p95 | 78.53 / 80.75 | 56.06 / 53.71 |
| Loaded picker median | 5.77 / 6.65 | 6.81 / 5.71 |

The shortcut path now loads only the modules it needs and avoids building
the full argument parser. The loaded picker already bypassed that work.
Its timings overlap. With 16 samples the nearest-rank p95 is the maximum.
These measurements cover the probe through process exit. They exclude
GUI frame latency and Linux VM startup.

### R25 paired guest input

The [R25 tests](../../../tools/regression/bsdinstall/VALIDATION.md#r25-private-workstation-preview)
measured elapsed milliseconds from an injected key to the matching
pixels in the Qt canvas. Each guest supplied 320 samples per host
resolution. Each guest used a 1280 × 720 scanout. Atlas enabled damage
tracking and Boreal used full frames. The measurements include both
virtualization layers and exclude physical input and monitor latency.

| Host desktop | VM | Median | p95 | p99 | Maximum |
| --- | --- | ---: | ---: | ---: | ---: |
| 1080p | Atlas | 32.2 | 39.7 | 127.4 | 163.8 |
| 1080p | Boreal | 28.2 | 46.2 | 124.7 | 160.4 |
| 4K | Atlas | 65.0 | 101.3 | 133.5 | 240.3 |
| 4K | Boreal | 68.0 | 110.3 | 143.3 | 165.7 |

For the slowest 4K Atlas response, input dispatch took 0.508 ms. Another
237.705 ms elapsed before scanout, followed by 1.065 ms to the reader
and 1.063 ms to the canvas. The guest measured 212.035 ms in the
matching paint call, which allocates and fills a new Wayland buffer.
The guest clock is independent. Its measurement overlaps host time
and must not be added to it. Repeat with host scheduling traces and
see the separate buffer comparison below.

### Post-R25 input under load

Each row measures a 1280 × 720 CachyOS guest on an R25 Plasma desktop
under nested virtualization. Times are in milliseconds from the injected
key to matching pixels in the Qt canvas. The last column is the guest's
own duration for the paint call matching the slowest key. The clocks are
independent and the durations overlap. Each guest fills a new Wayland
buffer on every timed key. Atlas uses damage tracking.

| Host and workload | VM | Keys | Median | p95 | p99 | Maximum | Matching paint |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1080p, installed R25 | Atlas | 320 | 34.9 | 63.7 | 112.8 | 208.7 | 192.0 |
| 1080p, installed R25 | Boreal | 320 | 36.0 | 63.5 | 110.4 | 182.2 | 164.2 |
| 1080p, patched bhyve, concurrent VMs | Atlas | 512 | 79.1 | 133.7 | 279.8 | 383.8 | 332.9 |
| 1080p, patched bhyve, concurrent VMs | Boreal | 512 | 78.8 | 125.6 | 174.5 | 253.4 | 201.0 |
| 4K, both patches, first run | Atlas | 320 | 58.0 | 97.4 | 153.6 | 194.3 | 167.0 |
| 4K, both patches, first run | Boreal | 320 | 54.7 | 105.3 | 170.3 | 201.0 | 175.9 |
| 4K, both patches, repeat | Atlas | 320 | 99.6 | 169.5 | 215.9 | 275.8 | 54.7 |
| 4K, both patches, repeat | Boreal | 320 | 97.1 | 174.3 | 215.3 | 398.7 | 321.0 |

The [kernel and bhyve patches](../../../tools/regression/bsdinstall/VALIDATION.md#post-r25-stability-checks)
address reset and lock ordering. Background tests and host load varied,
so these runs cannot establish a speedup. At the slowest 4K response,
395.659 ms elapsed before scanout, 2.426 ms to read the image and
0.622 ms to reach the canvas. The guest paint duration includes any time
its vCPU was descheduled. The repeat Atlas sample also shows that paint
alone cannot explain all stalls. Collect host scheduling traces and
physical input-to-display measurements before changing CPU policy.

#### Reusing guest drawing buffers

For a separate 4K run, the test application kept up to two Wayland
buffers and waited for the compositor to release a buffer before reusing
it. It still filled and damaged the entire surface on each key. Both VMs
reported more than 320 reuses including the untimed setup paints.

| VM | Keys | Median | p95 | p99 | Maximum | Matching paint |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Atlas | 320 | 43.8 | 73.7 | 86.3 | 104.6 | 10.1 |
| Boreal | 320 | 44.7 | 68.4 | 82.8 | 138.4 | 9.1 |

Median paint time was 4.0 ms in both guests, compared with 14.2–19.8 ms
in the two 4K allocation trials. The worst input still took 138.4 ms.
The guest workload changed and other host activity varied. This result
helps separate drawing from other delays. It cannot predict a speedup
for arbitrary VM applications. Keep both workloads in the test plan.

#### 1080p with the updated launcher and workspace

Two more runs used the post-R25 kernel and bhyve, the candidate desktop
tools and two CachyOS windows. Each run opened the Linux AppImage probe
twice before starting the VMs. Each guest then processed 256 measured
keys at 1280 × 720. Only the guest test program changed its drawing
strategy. Times are in milliseconds from injected key to Qt canvas.

| Guest drawing | VM | Median | p95 | p99 | Maximum | Over 100 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Allocate per frame | Atlas | 38.4 | 81.1 | 131.4 | 216.1 | 6 |
| Allocate per frame | Boreal | 38.9 | 61.2 | 195.1 | 225.6 | 6 |
| Reuse buffers | Atlas | 46.0 | 72.3 | 86.7 | 90.8 | 0 |
| Reuse buffers | Boreal | 47.3 | 76.7 | 88.4 | 107.3 | 2 |

The slowest Boreal key in the allocation run took 0.411 ms to dispatch,
223.934 ms from dispatch to scanout and about 1.25 ms from scanout to
canvas. The matching guest paint took 211.857 ms. In the reuse run,
the slowest Boreal key still spent 102.260 ms between dispatch and
scanout while its matching paint took 2.057 ms. The reuse run had fewer
long delays and higher medians. Host load varied. These results leave
the source of the remaining stalls open. No guest CPU or graphics defaults
were changed on the basis of these two runs.

### Compressed console updates in R24

The RFB worker checks for input and cancellation between 512 KiB
chunks of a large compressed rectangle. Full-width updates expand
directly into the framebuffer. The worker keeps the connection's
compression dictionary and one deadline for the entire payload.

The December 27 synthetic test expanded a 3840 × 2160 image filled
with a repeating 256-byte pattern using a level 1, sync-flushed zlib
stream. A key press and release were queued as the last compressed bytes
arrived. Each version ran twice to warm up, then 12 times in alternating
order on the same logical CPU. Peak Python allocations were measured in
a separate run after allocating the framebuffer.

| Reader | Median decode | Median wait to send input | Peak additional allocation |
| --- | ---: | ---: | ---: |
| Before R24 | 20.65 ms | 20.37 ms | 63.69 MiB |
| R24 | 5.67 ms | 0.35 ms | 2.29 MiB |

This isolates a highly compressible full-screen update in memory. It
excludes transport, guest scheduling, rendering and display latency.
The [two-guest checks](../../../tools/regression/bsdinstall/VALIDATION.md#r24-private-workstation-preview)
use the separate VirtIO GPU shared display path.

### Sparse console updates after R19

The Qt viewer retains up to 24 disjoint changes while it is busy. A later
write to the same rectangle replaces the earlier one. Overlapping changes
are applied in wire order. Larger batches collapse to one bounding box or
a complete image. First frames, resizes and display resumes require a full
base. Full-frame consumers keep their existing interface.

In the [offscreen test](../../../tools/regression/bsdinstall/README.md),
three 64 × 64 RAW changes reached the reader before each canvas update.
Two touched the same corner and one touched the opposite corner of a
3840 × 2160 display. Values below cover 128 batches.

| Viewer | Bytes delivered per batch | Median ms | p99 ms | Maximum ms |
| --- | ---: | ---: | ---: | ---: |
| R19 | 33,177,600 | 7.933 | 11.562 | 14.663 |
| Bounded changes | 32,768 | 0.109 | 0.226 | 0.263 |

The repeat on the packaged code delivered the same byte counts, with
medians of 6.314 and 0.114 ms and p99 times of 11.341 and 0.217 ms.

These are pixel payloads delivered to Qt. The test includes decoding
and updating the canvas image. It excludes network traffic, guest work,
painting, the compositor and the monitor. The VirtIO GPU shared display
uses a separate path. See the [two-guest runs](../../../tools/regression/bsdinstall/VALIDATION.md#workstation-changes-after-r19)
for input response.

### R19 viewer experiments

The windowed console accepts a bounded rectangle when less than half the
image changed and the previous update was consumed. First frames, resizes,
resumes and queued updates retain a complete image. Shared displays can
reuse a superseded buffer only while it is still owned by the worker.
The separate experimental bhyve option `virtio-gpu,damage=true` tracks
the changed area for each alternating 2D slot, including the last cursor
footprint. Readers still receive a complete frame. Full copies remain
the default for bhyve.

Run `ADAMANTIUM_VIEWER_TRACE=1 vmcenter --view NAME` as the first display
process in the session. Standard error reports the interval from an input
event to acceptance of the next image and from acceptance to the Qt paint
call. No key or pointer contents are logged. An unrelated update may
arrive first. Use the numbered guest-pixel test for paired input response.
Neither test measures physical scanout.

### R18 viewer response

A ready frame now wakes the Qt window directly. The viewer coalesces
unconsumed frames and ignores notifications from disconnected readers.
It still checks for a dead transport or a restarted producer while idle.
The [handoff probe](../../../tools/regression/bsdinstall/README.md#viewer-handoff)
measured 256 synthetic 1280×720 frames per transport with Qt offscreen on
the same Linux workstation. Values are milliseconds from the worker
publishing a prepared image to its acceptance by the canvas.

| Transport | R17 p99 | R18 p99 | R17 max | R18 max |
| --- | ---: | ---: | ---: | ---: |
| Firmware console | 14.23 | 0.27 | 14.46 | 0.53 |
| Shared display | 4.14 | 0.30 | 4.22 | 0.31 |

Separate live runs used two bhyve guests, Plasma X11, software rendering
and 64 simultaneous key pairs per run. The desktop resolution changes
window scaling. Each guest still renders 1280×720. R18 used a disposable
R17 installation with the rebuilt kernel, modules and viewer. Each row
shows p50 / p95 / maximum in milliseconds to the numbered guest pixels.

| Desktop and run | Atlas | Boreal |
| --- | ---: | ---: |
| 1080p R17 | 37.7 / 119.4 / 191.3 | 37.8 / 115.1 / 158.0 |
| 1080p R18 | 33.5 / 126.8 / 170.8 | 35.7 / 114.3 / 216.3 |
| 4K R17 | 57.4 / 160.1 / 204.2 | 61.9 / 122.8 / 177.5 |
| 4K R18 with concurrent Debian testing | 68.3 / 139.4 / 281.0 | 73.1 / 157.0 / 270.6 |
| 4K R18 separate run | 52.9 / 102.9 / 194.9 | 55.8 / 128.9 / 255.5 |

The viewer handoff improved consistently. Guest response still varies
with scheduling and rendering load. Boreal's maximum increased at both
resolutions. These runs cannot establish an upper bound on latency.
Both guests passed isolated pointer and keyboard input at both sizes,
firmware handoff and agent shutdown.

### Server measurement

For a separate server measurement, a 1920×1080 raw framebuffer changed
one pixel in each 32×32 cell across its first 128 rows. Five alternating
runs of 300 updates per build used SSE4.2 and a null sink in FreeBSD.
The first delta was captured separately. R16 sent 240 rectangles and
985,924 bytes. R17 sent four and 983,092 bytes. The median of the run
means changed from 1.982 to 1.898 ms per update. The run times overlap.
The reliable improvement is fewer headers and writes for contiguous
changes. This test does not measure client throughput or network latency.

### Installed guest retests

CachyOS passed the two-boot Wayland and agent sequence with multiqueue TAP.
Fedora and Debian each passed three unbind/rebind cycles of the secondary
virtual xHCI controller per boot with the primary input device present.
One earlier Debian boot faulted in the guest kernel allocator during
initramfs startup. A two-controller run without the new network options
and a repeat of the combined configuration both passed. The cause remains
unresolved. Keep Debian under repeated boot testing.

The R17 bhyve executable completed four more Debian 13 reboot and shutdown
pairs on fresh overlays of the R16 installation. Each boot passed the
secondary xHCI rebind test, raw and compressed console reconnection, and
agent lifecycle checks with adaptive two-queue TAP. The four-vCPU KVM host
exposed no APICv. The guest had two unpinned vCPUs and 1536 MiB. This
extends coverage without explaining the previous double fault or the
separate out-of-memory kill with pinned vCPUs.

## Vulkan readback and presentation

The `vulkan_frames` test clears a 640×360 optimal image, copies it to a
mapped buffer, waits for the fence and verifies all pixels. One warm-up
precedes 32 measured submissions. The timer covers queue submission through
fence completion. It excludes verification, display presentation and input.
With 32 samples the nearest-rank p99 is the largest observation.

| System | Device | p50 µs | p95 µs | p99 µs |
| --- | --- | ---: | ---: | ---: |
| Native Linux | RTX 3070 | 245.4 | 292.8 | 302.9 |
| FreeBSD 16 CURRENT under KVM | llvmpipe, LLVM 19.1.7 | 95.6 | 160.5 | 172.9 |
| CachyOS 7.3.9-1 under bhyve, first boot | llvmpipe, LLVM 23.1.5 | 1768.2 | 3134.9 | 3420.9 |
| Same guest after reboot | llvmpipe, LLVM 23.1.5 | 1820.3 | 6087.8 | 6376.1 |

These use different drivers, devices and host loads. They cannot establish a
virtualization overhead or gaming latency. In the CachyOS run the viewer
observed 19 and 24 distinct textured samples from 48-frame Wayland cube runs.
Sampling verifies visible changes. It does not measure dropped frames.
A separate multilib image used Steam 1.0.0.87-3, Proton Experimental
11.0 (20261209), Wine 11.0 and Mesa 26.3.1. On both boots it loaded the
Steam executable with the 32-bit guest interpreter and ran the same probe
as a Windows PE through Proton. The shared viewer received 33 and 17
different Wayland samples in the Linux portion. The PE used a private X
server for offscreen readback. Its p95 varied from 5.36 to 23.98 ms
under nested load. That variation is large enough to obscure small changes.

Compare only controlled repeats on the same device and workload using
`guest_graphics_summary.py`. Gate hardware runs separately and confirm the
actual PCI assignment, Vulkan ICD and renderer before accepting a result.

## Guest acceptance

Run the matching workload and device inventory in CachyOS, Fedora, Debian
and Windows 11 with their current supported drivers, and verify OpenBSD's
supported virtual devices. Exercise UEFI boot, clean shutdown, reboot,
network, disk, audio, guest-agent readiness, GPU driver startup and recovery,
USB cancellation and hot removal, and concurrent guest operation. Maintain
the hardware acceptance entries in [TODO.md](TODO.md).

The `vmaccept` runner verifies the selected guest's OS through its agent or a
guest acceptance command over SSH, records PCI ownership before termination,
and checks device identity and driver restoration after each cycle. Use 100
cycles for NVIDIA and USB controller recovery on the intended workstation.
The `vmbench hid` capture records kernel report timing and host/guest
userspace arrival cadence. Pair matching runs with external input-to-photon
samples and VR compositor frame counts using the native-versus-guest workflow.
