# Memory reuse during VM migration

**How much of a guest's changed RAM does the receiver already have at
other offsets?** Measure this offline before extending Adamantium's
incremental ZFS sends and Zstandard compression.
None of the five projects below implements process or VM migration.

## What the projects contribute

| Project | What it stores or transfers | Lesson for Adamantium |
| --- | --- | --- |
| [MemoryTransferLearning](https://github.com/KangsanKim07/MemoryTransferLearning) | Coding agents reuse traces, workflows and summaries across tasks. | Compare results across workloads before recommending a transfer mode. |
| [Mem0](https://github.com/mem0ai/mem0) | Applications retain and retrieve agent context across sessions. | Scope any temporary index to one guest and migration attempt. |
| [memory-dedup](https://github.com/SiluPanda/memory-dedup) | Text normalization, hashes and embeddings identify similar agent entries. | Cheap filters can select candidates. Even a one-bit difference requires preserving the changed bytes. |
| [MemoryJS](https://github.com/danielsimonjr/memoryjs) | A TypeScript knowledge graph connects entities, relations and observations. | Record which snapshot a transfer depends on. A graph export contains no running process state. |
| [Shared-Memory-deduplication](https://github.com/poteng/Shared-Memory-deduplication) | A [C++ simulation](https://github.com/poteng/Shared-Memory-deduplication/blob/master/SharedMemoryDeduplication.cpp#L123-L138) groups page IDs by integer hash in stable and unstable trees. | Reconsider changed pages. The simulation never checks actual page bytes, so a collision can produce a false match. |

## What must survive

Linux [CRIU](https://github.com/checkpoint-restore/criu) checkpoints
[threads](https://raw.githubusercontent.com/checkpoint-restore/criu/criu-dev/images/core.proto),
[memory mappings](https://raw.githubusercontent.com/checkpoint-restore/criu/criu-dev/images/mm.proto),
[file descriptors](https://raw.githubusercontent.com/checkpoint-restore/criu/criu-dev/images/fdinfo.proto)
and supported sockets. Adamantium moves the guest OS with its processes.
[bhyve](../usr.sbin/bhyve/snapshot.c) captures guest RAM, vCPU and device
state while the manager coordinates disk replication and authorizes one
restore. Copying the bhyve process's address space alone would omit
[kernel-held vCPU state](../sys/amd64/vmm/vmm.c).

Linux [KSM](https://docs.kernel.org/admin-guide/mm/ksm.html) saves host
RAM by sharing identical private pages until a write forces a copy.
That requires ongoing scanning and write protection. The experiment below
uses a frozen snapshot and leaves live guest mappings untouched.

## Measure exact page reuse offline

Run [reuse](../tools/regression/vmm/snapshot-precopy/reuse.c) on one
host after a disposable [lab migration](../tools/regression/vmm/snapshot-precopy/README.md).
Set `base` and `final` to immutable copies of the packed `.vm-migration/ram`
files for the same guest and attempt. On the receiver use the last running
snapshot (`ATTEMPT-s1b` if present, otherwise `ATTEMPT-s1`) and the paused
snapshot (`ATTEMPT-s2`). The files must be nonempty, equal in length and
aligned to 4 KiB. The reader checks for metadata changes but cannot verify
snapshot identity. It opens both files read-only.

```sh
cd tools/regression/vmm/snapshot-precopy
python3 -B test_reuse.py
work=$(mktemp -d)
cc -std=c11 -O2 -Wall -Wextra -Werror -o "$work/reuse" reuse.c
"$work/reuse" "$base" "$final"
```

The [tests](../tools/regression/vmm/snapshot-precopy/test_reuse.py) compile
a second binary with `-DREUSE_TEST_COLLISION` to force every page into the
same bucket with the same tag. A match requires all 4,096 bytes to agree,
even under collisions. Each of 65,536 buckets retains the last four
nonzero base offsets it saw. Eviction can hide matches, so the result is a
**lower bound** on exact reuse.

On success stdout contains one space-separated line with unsigned decimal
values. On failure the process exits nonzero without a result.

```text
REUSE v=1 pages=N unchanged=N changed=N zero=N matched=N unmatched=N matched_bytes=N indexed=N evicted=N checks=N collisions=N index_bytes=N buffer_bytes=N cpu_ns=N elapsed_ns=N
```

* `pages = unchanged + changed`. The [copy loop](../usr.sbin/bhyve/snapshot_precopy.c)
  already skips pages identical at the same offset, including zero pages.
* `changed = zero + matched + unmatched`. Count pages that became zero,
  nonzero pages found elsewhere in the base and remaining pages respectively.
  `matched_bytes = matched × 4096` counts each reusable final page once.
* `indexed` counts nonzero base pages including repeats and `evicted` counts
  displaced entries. `checks` counts full comparisons at other offsets and
  `collisions` counts those that failed despite matching tags.
* `index_bytes` and `buffer_bytes` report fixed storage (4 MiB and 520 KiB
  on amd64), excluding runtime overhead and filesystem cache. `cpu_ns` and
  `elapsed_ns` measure process CPU and monotonic elapsed time for both passes.
  The tool reads the base twice and the final image once, plus at most
  four candidate reads per changed nonzero page.

## Interpret the result

One 384 MiB `guestlinux` migration used `-lDMC`, a 128 KiB ZFS record
size, no bandwidth cap and no added delay. Independent readback verified
58 writes. Comparing the receiver's `-s1b` and `-s2` RAM files yielded
the following result.

```text
REUSE v=1 pages=98304 unchanged=98186 changed=118 zero=0 matched=0 unmatched=118 matched_bytes=0 indexed=35026 evicted=10282 checks=0 collisions=0 index_bytes=4194304 buffer_bytes=532480 cpu_ns=635410344 elapsed_ns=636412727
```

Only 118 pages (472 KiB) changed. None became zero or had a candidate
with a matching tag at another retained offset. The scan took 635 ms of
CPU time and 636 ms elapsed **after handoff**. It found no reusable bytes
for this workload. The 10,282 evictions count offsets, including repeated
content. They could hide some matches, so this run cannot establish that
all changed pages were unique. Before adding work to the paused path,
repeat the measurement with larger write bursts and workloads that copy
data between guest addresses.

Four nested trials with the same guest size gave the following results.
The first row is the example above. The two middle rows also used
`-lDMC` on an uncapped link. The last used `-lDMCZ`, a 20 Mbit/s cap
and 40 ms added RTT.

| Verified writes | Changed pages | Exact matches | Matched bytes | Scan time |
| ---: | ---: | ---: | ---: | ---: |
| 58 | 118 | 0 | 0 | 636 ms |
| 68 | 154 | 4 | 16,384 | 1,029 ms |
| 73 | 126 | 0 | 0 | 648 ms |
| 336 | 422 | 11 | 45,056 | 664 ms |

The index identified 60 KiB across 820 changed pages in four runs.
In the limited-link trial the 44 KiB of matches would take about
18 ms at line rate as uncompressed bytes. The offline scan took
664 ms. Keep this analysis outside the pause. A future experiment
could build the base index while the guest is running.

Measure network savings separately. ZFS can transmit larger records and
`-Z` already matches repeated data within each stream. In
[one limited-link comparison](VIRTUALIZATION.md#repetition-and-guest-progress-on-a-limited-link),
adding `-Z` saved 37.4% of traffic on repeated data and added 18,774
bytes on unique data.

A transfer prototype should compare CPU time, memory use, cutover traffic and the
[longest application acknowledgement gap](VIRTUALIZATION.md#linux-service-continuity-on-a-limited-link).
Keep the full paused comparison because host device writes can escape
dirty tracking. Require the exact base snapshot GUID, a byte-identical
reconstruction and independent disk verification before accepting a trial.
