/*-
 * SPDX-License-Identifier: BSD-2-Clause
 *
 * A single-producer, latest-frame display protocol over plain IVSHMEM.
 * All fields are little-endian; the current implementation requires
 * coherent, naturally aligned, lock-free 64-bit loads/stores.
 */
#ifndef VMFRAME_H
#define VMFRAME_H

#include <stddef.h>
#include <stdint.h>

#define VMFRAME_MAX_WIDTH	3840
#define VMFRAME_MAX_HEIGHT	2160
#define VMFRAME_MIN_SIZE	(1024 * 1024)
#define VMFRAME_MAX_SIZE	(512 * 1024 * 1024)

struct vmframe_reader;

/* Only one writer may use a region at a time. */
struct vmframe_writer {
	void *mapping;
	size_t size;
	uint64_t sequence;
};

int vmframe_writer_init(struct vmframe_writer *, void *, size_t, uint64_t);
size_t vmframe_capacity(size_t, uint32_t, uint32_t);
void *vmframe_writer_begin(struct vmframe_writer *, uint32_t, uint32_t,
    uint64_t);
void vmframe_writer_end(struct vmframe_writer *);
void vmframe_writer_clear(struct vmframe_writer *);

struct vmframe_info {
	uint64_t epoch;
	uint64_t sequence;
	uint64_t capture_ns;
	uint32_t width;
	uint32_t height;
};

struct vmframe_reader *vmframe_open(const char *, size_t);
void vmframe_close(struct vmframe_reader *);
int vmframe_alive(struct vmframe_reader *);

/*
 * 1: a complete frame was copied; 0: no new complete frame;
 * 2: supply width * height * 4 bytes of destination storage.
 * 3: a previously available producer or scanout has become unavailable.
 * -1: incompatible protocol or invalid metadata (errno is set).
 * A probe with no destination does not consume the frame.
 */
int vmframe_read(struct vmframe_reader *, struct vmframe_info *, void *, size_t);

#endif
