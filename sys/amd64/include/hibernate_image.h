/*-
 * SPDX-License-Identifier: BSD-2-Clause
 * Storage and validation for the amd64 software hibernation ELF image.
 */
#ifndef _MACHINE_HIBERNATE_IMAGE_H_
#define _MACHINE_HIBERNATE_IMAGE_H_

#include <machine/hibernate.h>

#define HIBERNATE_IMAGE_OFFSET	65536ULL
#define HIBERNATE_IMAGE_VERSION	1
#define HIBERNATE_IMAGE_TRANSACTION_VERSION 2
#define HIBERNATE_IMAGE_SEGMENTS 256
#define HIBERNATE_IMAGE_PAGE_SIZE 4096
#define HIBERNATE_IMAGE_MAGIC "FBSDHIB1"
#define HIBERNATE_RESUME_VARIABLE "HibernateResume"
#define HIBERNATE_RESUME_VERSION 1
#define HIBERNATE_RESUME_TRANSACTION_VERSION 2
#define HIBERNATE_RESUME_TOPOLOGY_VERSION 3

/*
 * A one-shot EFI variable in the FreeBSD vendor namespace. Version 1
 * binds a manually armed image digest. Version 2 is prepared before
 * freezing the machine and binds a unique transaction token to the
 * subsequently committed image. Version 3 includes the PCI endpoint
 * fingerprint in that token. The UUID uses GPT's on-disk byte order.
 */
struct hibernate_resume_request {
	uint32_t version;
	uint32_t reserved;
	uint8_t partition_id[16];
	union {
		uint8_t digest[32];
		uint8_t transaction[32];
	};
};

/* Written only after the complete ELF payload has been flushed. */
struct hibernate_image_commit {
	char magic[8];
	uint32_t version;
	uint32_t block_size;
	uint64_t image_length;
	uint64_t hardware_signature;
	uint8_t digest[32];
	uint8_t transaction[32];	/* Version 2 only, included in the digest. */
};

struct hibernate_image_segment {
	uint64_t paddr;
	uint64_t length;
	uint64_t offset;
};

struct hibernate_image {
	uint64_t hardware_signature;
	uint64_t image_length;
	uint8_t digest[32];	/* Set by successful image verification. */
	uint8_t transaction[32];	/* Zero for a version 1 image. */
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

/*
 * Load each span into load_addr before ExitBootServices. The trampoline
 * copies spans with different load and target addresses after firmware
 * boot-services memory is no longer in use.
 */
struct hibernate_restore_span {
	uint64_t target;
	uint64_t load_addr;
	uint64_t length;
	uint64_t offset;	/* Relative to the start of the ELF image. */
};

/* Check complete target coverage and determine how many trampoline pages are needed. */
int hibernate_image_check_memory(const struct hibernate_image *,
    const struct hibernate_memory_range *, size_t, uint64_t *);
/* Workspace must fit in one reserved low-memory chunk. */
int hibernate_image_restore_plan(const struct hibernate_image *,
    const struct hibernate_memory_range *, size_t, size_t, uint64_t *,
    struct hibernate_restore_span *, size_t *);
typedef int hibernate_memory_write_t(void *, uint64_t, const void *, size_t);
int hibernate_image_load(const struct hibernate_image_io *,
    const struct hibernate_image *, const struct hibernate_restore_span *, size_t,
    hibernate_memory_write_t *, void *, void *, size_t);
/* Durably erase a verified image's commit block before handing off to it. */
int hibernate_image_consume(const struct hibernate_image_io *,
    const struct hibernate_image *, void *, size_t);

#ifdef _KERNEL
struct susppcb;
int hibernate_image_reserve(struct hibernate_image *, size_t, uint64_t);
void hibernate_image_release(struct hibernate_image *);
int hibernate_image_capture(const struct hibernate_image_io *, struct hibernate_image *,
    void *, size_t);
/* Capture the continuation previously saved by the ACPI CPU suspend path. */
int hibernate_image_capture_saved(const struct hibernate_image_io *,
    struct hibernate_image *, struct susppcb *, void *, size_t, void *, size_t);
/*
 * Enter with processes, I/O, DMA and other CPUs quiesced. The image, I/O
 * descriptor, scratch and stack are in spare pages; the CPU/FPU save area
 * and original stack are in the captured RAM. EJUSTRETURN denotes resume.
 * Spare page contents are undefined after resume.
 */
int hibernate_image_capture_context(const struct hibernate_image_io *,
    struct hibernate_image *, struct susppcb *, void *, size_t, void *, size_t);
#endif

#endif
