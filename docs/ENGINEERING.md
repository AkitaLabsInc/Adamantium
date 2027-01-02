# Engineering decisions in Adamantium

**Shaun Ollivierre**, CEO of Akita Labs Inc., leads engineering for
[Adamantium](../README.md), a FreeBSD-based operating system. His work
on [Workstation and Core](../ADAMANTIUM.md#installation-profiles) spans
the bhyve hypervisor, guest resource management and recovery with OpenZFS.
The linked commits list Ollivierre as `sh4un` in the project's Git history.

## Test device recovery after a guest crash

When a CachyOS guest takes control of a GPU and USB controller, the
FreeBSD host needs its own display and input devices. It also needs a
way to reclaim the hardware if the guest crashes. Ollivierre
[made recovery a condition of hardware qualification](https://github.com/AkitaLabsInc/Adamantium/commit/4a80abf63a46f026048fe5db30645599ae5b21e7).
Before starting another cycle, the [test runner](../share/examples/bhyve/vmaccept.py)
checks each device's PCI identity and verifies that the original driver
has taken it back.

The [CachyOS test plan](../share/examples/bhyve/acceptance.json) requires
at least 100 cycles on physical hardware, covering 34 clean shutdowns,
33 abrupt poweroffs and 33 virtual machine monitor crashes.
[R26 completed ten consecutive handoffs](../tools/regression/bsdinstall/VALIDATION.md#installed-applications-and-pci-ownership)
with an emulated USB controller. The physical GPU and USB controller
still need the full 100-cycle test.

## Let a running guest change its network queues

Ollivierre [added multiple VirtIO network queue pairs and receive-side scaling](https://github.com/AkitaLabsInc/Adamantium/commit/6342ca7e9e7407189c2c64997189f01807f67221)
to Adamantium's bhyve. The host can offer up to 16 pairs. The guest can
change how many it uses and steer incoming traffic between them. A
single pair remains the default.

In the [nested Linux tests](../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#nested-linux-guest-results),
Debian and Fedora each switched from two pairs to one and back to two.
Both exchanged traffic after each switch and read back a 128-entry
steering table. The test establishes that live reconfiguration works.
Throughput on a physical network is a separate measurement.

## Give memory back when a guest needs it

A host can need more free memory just as a guest starts a large job.
Ollivierre's [memory controller](https://github.com/AkitaLabsInc/Adamantium/commit/558dbb8c5414620afb77503e94dd73d2d60ead3a)
uses pressure reports from each eligible guest to decide when to return
RAM. Administrators set a separate memory floor for each guest.

In a [two-guest test](../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#concurrent-guest-memory-pressure),
an oversized host reserve triggered reclamation of 128 MiB from each VM.
When Debian and Fedora came under pressure, each got its memory back in
two steps. Both completed 25 disk write, flush and readback cycles.

## Keep the default when a result reverses

Should virtual CPUs and I/O workers run on separate cores? Ollivierre
[added a timer probe](https://github.com/AkitaLabsInc/Adamantium/commit/cb6cf63e84a19656a1d650874de4bc5827dd7c0e)
that records missed deadlines as well as wake-up delays. The table shows
the 99th percentile (p99) delay for each run. Lower is better.

| Nested test | Default placement, p99 | Separate cores, p99 |
| --- | ---: | ---: |
| First pair | 17.2 ms | 2.0 ms |
| Repeat | 1.2 ms | 2.1 ms |

The first comparison favored separate cores. The repeat favored the
default. Ollivierre [published all four runs](../usr.sbin/bsdinstall/desktop/PERFORMANCE.md#periodic-timer-placement-trial)
and recommended keeping the default pending tests on physical hardware.

## Reproduce a serial console CPU spike

A console client could reconnect while the guest's receive buffer was
full. The bhyve event thread then consumed 1.50 CPU seconds during a
1.5-second wait. Ollivierre [added a regression test](https://github.com/AkitaLabsInc/Adamantium/commit/84291f5304e7cde865f005ba390103ec1e0a7870)
for the [upstream FreeBSD fix](https://github.com/freebsd/freebsd-src/commit/99e7931714653110b975b6ed70a0e3e52b616f8f).
The test fills a one-byte buffer, queues a second byte and checks that
the event loop waits until the guest makes room.

In [three nested retests](../tools/regression/bsdinstall/VALIDATION.md#post-r41-backports),
the guest received the queued data in order. The event thread used no
measurable CPU time during the wait at 0.01-second resolution.

## Make an unsuccessful update recoverable on reboot

Ollivierre [separated staging, trial and confirmation](https://github.com/AkitaLabsInc/Adamantium/commit/37ab2a8195d324a99e8feb8831129d4251417ed6)
for eligible app updates on ZFS. A trial gets one boot. If the new
desktop cannot reach a usable login, restarting returns the machine to
the previous default.

The [five-boot Core test](../tools/regression/bsdinstall/VALIDATION.md#core-and-adamantium-control-on-december-22)
followed a test package through an unconfirmed trial, automatic fallback,
a confirmed trial and an explicit rollback. The test used a disposable
virtual disk. The [qualification plan](../ADAMANTIUM.md#implementation-and-validation)
lists the remaining checks on physical machines.
