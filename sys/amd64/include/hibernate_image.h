/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Storage and validation for the amd64 software hibernation ELF image.
 */
#ifndef _MACHINE_HIBERNATE_IMAGE_H_
#define _MACHINE_HIBERNATE_IMAGE_H_

#include <machine/hibernate.h>

#define HIBERNATE_IMAGE_OFFSET	65536ULL
#define HIBERNATE_IMAGE_VERSION	1
#define HIBERNATE_IMAGE_SEGMENTS 256
#define HIBERNATE_IMAGE_PAGE_SIZE 4096
#define HIBERNATE_IMAGE_MAGIC "FBSDHIB1"

/* Written only after the complete ELF payload has been flushed. */
struct hibernate_image_commit {
	char magic[8];
	uint32_t version;
	uint32_t block_size;
	uint64_t image_length;
	uint64_t hardware_signature;
	uint8_t digest[32];
};

struct hibernate_image_segment {
	uint64_t paddr;
	uint64_t length;
	uint64_t offset;
};

struct hibernate_image {
	uint64_t hardware_signature;
	uint64_t image_length;
	struct hibernate_pcb pcb;
	uint32_t nsegments;
	uint32_t nchunks;
	struct hibernate_image_segment segments[HIBERNATE_IMAGE_SEGMENTS];
	struct hibernate_chunk_desc chunks[HCB_MAX_CHUNKS];
};

/* All operations must transfer the complete range or return an errno. */
struct hibernate_image_io {
	void *arg;
	uint64_t size;
	uint32_t block_size;
	int (*read)(void *, uint64_t, void *, size_t);
	int (*write)(void *, uint64_t, const void *, size_t);
	int (*flush)(void *);
};

typedef int hibernate_memory_read_t(void *, uint64_t, void *, size_t);

/* Caller supplies exclusive storage, stable physical RAM, and wired scratch. */
int hibernate_image_write(const struct hibernate_image_io *, struct hibernate_image *,
    hibernate_memory_read_t *, void *, void *, size_t);
int hibernate_image_verify(const struct hibernate_image_io *, struct hibernate_image *,
    void *, size_t);
/* Structural inspection of an upstream ELF payload, including uncommitted images. */
int hibernate_image_inspect(const struct hibernate_image_io *, uint64_t, uint64_t,
    struct hibernate_image *);

enum hibernate_memory_kind {
	HIBERNATE_MEMORY_FREE,
	HIBERNATE_MEMORY_STAGING,
	HIBERNATE_MEMORY_RESERVED
};

struct hibernate_memory_range {
	uint64_t paddr;
	uint64_t length;
	enum hibernate_memory_kind kind;
};

/* Check complete target coverage and determine how many trampoline pages are needed. */
int hibernate_image_check_memory(const struct hibernate_image *,
    const struct hibernate_memory_range *, size_t, uint64_t *);

#ifdef _KERNEL
int hibernate_image_reserve(struct hibernate_image *, size_t, uint64_t);
void hibernate_image_release(struct hibernate_image *);
int hibernate_image_capture(const struct hibernate_image_io *, struct hibernate_image *,
    void *, size_t);
#endif

#endif
