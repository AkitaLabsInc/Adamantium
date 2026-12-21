/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Reserved-memory, polled modern VirtIO block I/O for hibernation.
 */
#ifndef _MACHINE_HIBERNATE_VIRTIO_H_
#define _MACHINE_HIBERNATE_VIRTIO_H_

#include <machine/hibernate_image.h>

struct g_hibernate_disk;
struct hibernate_virtio;

size_t hibernate_virtio_workspace_size(void);
/*
 * The workspace is contiguous, direct-mapped, excluded from the image and
 * below 4 GiB. The normal driver must already have drained and stopped.
 * No other CPUs, interrupts, allocators or normal I/O queues are required.
 */
int hibernate_virtio_prepare(struct hibernate_virtio **, uint64_t, size_t,
    const struct g_hibernate_disk *);
int hibernate_virtio_start(struct hibernate_virtio *);
const struct hibernate_image_io *hibernate_virtio_io(struct hibernate_virtio *);
/* The workspace may be released only after a successful stop. */
int hibernate_virtio_stop(struct hibernate_virtio *);

#endif
